"""Validate corrections through the same ingestion path, then commit once with history."""
import json
from contextlib import closing
from dataclasses import dataclass

from .config import AS_OF, SLA_PENALTY_RATES, STALLED_EXPOSURE_CENTS
from .database import connect
from .ingestion import TABLES, accept_record, money_cents, parse_date, resolve_orphans
from .workflow import operator_name, utc_now

KEY = ("source", "record_id", "reason", "payload_hash")
MATCH = "source=? AND record_id=? AND reason=? AND payload_hash=?"
MAX_LENGTH = 16384


@dataclass(frozen=True)
class Result:
    outcome: str
    detail: str


def identity(record):
    return tuple(record[field] for field in KEY)


def attempts(record, db_path=None):
    with closing(connect(db_path)) as con:
        return [dict(r) for r in con.execute(
            f"SELECT * FROM replay_log WHERE {MATCH} ORDER BY attempt_id DESC", identity(record)
        )]


def _unique_fields(pairs):
    obj = {}
    for name, value in pairs:
        if name in obj:
            raise ValueError("Duplicate JSON field names are not allowed.")
        obj[name] = value
    return obj


def _reject_constant(token):
    raise ValueError("Non-finite JSON numbers are not allowed.")


def _check_totals(con):
    # One amount can fit SQLite while a pandas int64 sum wraps. Bound all gross
    # charges in Python integers, including invoices waiting for an ERP match.
    charges = sum(r[0] for r in con.execute("SELECT amount_cents FROM invoices"))
    charges += sum(money_cents(json.loads(r[0])["amount"]) for r in con.execute(
        "SELECT raw_payload FROM orphan_evidence WHERE source='invoices'"
    ))
    count, max_contract = con.execute(
        "SELECT count(*), coalesce(max(contracted_rate_cents), 0) FROM orders"
    ).fetchone()
    upper = charges + count * (max(SLA_PENALTY_RATES.values()) + STALLED_EXPOSURE_CENTS)
    if upper > 2**63 - 1:
        raise ValueError("The combined amounts exceed the dashboard's integer range.")
    # The dashboard formats dollars using binary64. At 2**46 dollars the spacing
    # between adjacent values exceeds one cent.
    if max(upper, max_contract) >= 2**46 * 100:
        raise ValueError("The dashboard cannot display these amounts to the nearest cent.")


def _apply(con, original, text):
    source = original["source"]
    if source not in TABLES:
        raise ValueError("Unsupported source. Review this record manually.")
    try:
        row = json.loads(text, object_pairs_hook=_unique_fields, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON at line {exc.lineno}, column {exc.colno}.") from exc
    if not isinstance(row, dict):
        raise ValueError("Enter a single JSON object.")
    try:
        old = json.loads(original["raw_payload"])
    except ValueError:
        old = None
    # Missing IDs can be supplied. Existing identities cannot be changed to bypass deduplication.
    if isinstance(old, dict):
        for key in {TABLES[source][1], "order_id"}:
            previous = old.get(key)
            if isinstance(previous, str) and previous.strip() and (
                not isinstance(row.get(key), str) or previous.strip() != row[key].strip()
            ):
                raise ValueError(f"Keep the original {key}.")
    if accept_record(con, source, row) == "duplicate":
        raise ValueError("This record has already been accepted. No duplicate was added.")
    if source == "orders":
        resolve_orphans(con)
    if source in ("orders", "invoices"):
        _check_totals(con)
    if source != "orders":
        date_key = "timestamp" if source == "tracking" else "invoice_date"
        if parse_date(row[date_key]) > str(AS_OF):
            raise ValueError("The record is later than the reporting cutoff.")
        if not con.execute("SELECT 1 FROM orders WHERE order_id=?", (row["order_id"].strip(),)).fetchone():
            return "Valid record. It will remain unmatched until the ERP order arrives."
    return "Valid record with an ERP match."


def correct(record, text, operator, *, commit=False, db_path=None):
    """Preview via a rolled-back insert. Recheck on commit in the same lock as the audit write."""
    name = operator_name(operator)
    if not isinstance(text, str) or len(text) > MAX_LENGTH:
        raise ValueError(f"Enter one record of at most {MAX_LENGTH} characters.")
    key = identity(record)
    with closing(connect(db_path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        original = con.execute(f"SELECT * FROM quarantine WHERE {MATCH}", key).fetchone()
        if not original:
            raise ValueError("The original rejection was not found. Refresh the page.")
        if con.execute(f"SELECT 1 FROM replay_log WHERE {MATCH} AND outcome='Replayed'", key).fetchone():
            return Result("Already replayed", "The earlier correction is already in the pipeline.")
        con.execute("SAVEPOINT correction")
        try:
            detail = _apply(con, original, text)
            outcome = "Replayed" if commit else "Validated"
        except (ValueError, RecursionError) as exc:
            outcome, detail = "Invalid", str(exc)
        if outcome != "Replayed":
            con.execute("ROLLBACK TO correction")
        con.execute("RELEASE correction")
        con.execute(
            """INSERT INTO replay_log(source,record_id,reason,payload_hash,operator,
               occurred_at,correction,outcome,detail) VALUES (?,?,?,?,?,?,?,?,?)""",
            (*key, name, utc_now(), text, outcome, detail),
        )
        return Result(outcome, detail)
