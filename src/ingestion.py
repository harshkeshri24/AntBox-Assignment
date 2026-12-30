"""Validate and atomically import the three SwiftShip feeds."""
import csv
import json
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path

from .config import CURRENCY, SLA_PENALTY_RATES, TRACKING_STATUSES
from .database import connect, quarantine

DATA = Path(__file__).resolve().parents[1] / "data"
FILES = {"orders": "orders.csv", "tracking": "tracking_events.json", "invoices": "invoices.csv"}
# SQL identifiers are fixed here. Feed values are always bound parameters.
TABLES = {
    "orders": ("orders", "order_id"),
    "tracking": ("tracking_events", "event_id"),
    "invoices": ("invoices", "invoice_id"),
}
USD_AMOUNT = re.compile(r"\$?(?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?")
EXTRA = "__extra_csv_values__"


@dataclass(frozen=True)
class UnreadableInput:
    text: str
    reason: str


def raw_payload(row):
    value = row.text if isinstance(row, UnreadableInput) else row
    return json.dumps(value, sort_keys=True)


def parse_date(value):
    text = str(value).strip()
    zone = "%z" if re.search(r"(?:Z|[+-][0-9]{2}:?[0-9]{2})$", text) else ""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%m-%d-%Y %H:%M:%S"):
        try:
            parsed = datetime.strptime(text, fmt + zone)
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(UTC).replace(tzinfo=None)
            return parsed.isoformat(sep=" ")
        except (ValueError, OverflowError):
            continue
    raise ValueError(f"Malformed timestamp: {text!r}")


def money_cents(value):
    """Validate the entire USD token before removing any currency punctuation."""
    text = str(value).strip()
    if not isinstance(value, (str, int, Decimal, float)) or not USD_AMOUNT.fullmatch(text):
        raise ValueError(f"Malformed monetary amount: {value!r}")
    dollars, _, fraction = text.removeprefix("$").replace(",", "").partition(".")
    dollars = dollars.lstrip("0") or "0"
    if len(dollars) <= 17:
        cents = int(dollars) * 100 + int(fraction.ljust(2, "0"))
        if cents <= 2**63 - 1:
            return cents
    raise ValueError(f"Monetary amount exceeds SQLite integer range: {value!r}")


def _csv_records(stream):
    # Keep the original physical lines in case a malformed quote spans several lines.
    lines = stream.readlines()
    reader = csv.DictReader(lines, restkey=EXTRA, strict=True)
    try:
        header = reader.fieldnames
    except csv.Error as exc:
        yield UnreadableInput("".join(lines), f"Malformed CSV header: {exc}")
        return
    if header and len(header) != len(set(header)):
        yield UnreadableInput("".join(lines), "Duplicate CSV column names")
        return
    while True:
        start = reader.reader.line_num
        try:
            yield next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            end = reader.reader.line_num
            yield UnreadableInput("".join(lines[start:end]), f"Malformed CSV: {exc}")


def _read_feed(path):
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return [UnreadableInput(path.name, f"Missing feed: {path.name}")]
    except OSError as exc:
        return [UnreadableInput(path.name, f"Cannot read {path.name}: {exc.strerror}")]

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # Keep the original bytes even when there is no safe text representation.
        reason = f"Invalid UTF-8 in {path.name} at byte {exc.start}: {exc.reason}"
        return [UnreadableInput("hex:" + data.hex(), reason)]

    if path.suffix == ".csv":
        return list(_csv_records(StringIO(text, newline="")))
    try:
        rows = json.loads(text)
    except json.JSONDecodeError as exc:
        # A broken JSON array has no trustworthy record boundaries.
        return [UnreadableInput(text, f"Malformed JSON: {exc}")]
    return rows if isinstance(rows, list) else [rows]


def read_sources(data_dir):
    return {source: _read_feed(Path(data_dir) / name) for source, name in FILES.items()}


def _text(row, key):
    value = row.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"Missing required field: {key}")
    if not isinstance(value, str):
        raise ValueError(f"Invalid field type for {key}: expected text")
    return value.strip()


def _choice(row, key, options):
    value = _text(row, key)
    for option in options:
        if value.casefold() == option.casefold():
            return option
    raise ValueError(f"Unsupported {key}: {value!r}")


def _carrier(row):
    value = row.get("carrier")
    if value is None:
        return "Unknown"
    if not isinstance(value, str):
        raise ValueError("Invalid field type for carrier: expected text")
    return value.strip() or "Unknown"


def _values(source, row, raw):
    if isinstance(row, UnreadableInput):
        raise ValueError(row.reason)
    if not isinstance(row, dict):
        raise ValueError("Expected a JSON object for the source record")
    if EXTRA in row:
        raise ValueError("Unexpected extra CSV fields")
    rid = _text(row, TABLES[source][1])
    oid = _text(row, "order_id")
    if source == "orders":
        return (
            oid, _text(row, "customer_name"), _choice(row, "customer_tier", SLA_PENALTY_RATES),
            _carrier(row), parse_date(_text(row, "order_date")), parse_date(_text(row, "promised_date")),
            money_cents(_text(row, "order_value")), money_cents(_text(row, "contracted_rate")),
            _choice(row, "order_status", ("Active", "Cancelled")),
        )
    if source == "tracking":
        return (rid, oid, _choice(row, "status", TRACKING_STATUSES),
                parse_date(_text(row, "timestamp")), raw)
    currency = _choice(row, "currency", (CURRENCY,))
    return (rid, oid, _carrier(row), parse_date(_text(row, "invoice_date")),
            money_cents(_text(row, "amount")), currency, raw)


def _existing(con, source, rid):
    table, key = TABLES[source]
    return con.execute(f"SELECT * FROM {table} WHERE {key} = ?", (rid,)).fetchone()


def _insert(con, source, values):
    table, _ = TABLES[source]
    slots = ",".join("?" for _ in values)
    con.execute(f"INSERT INTO {table} VALUES ({slots})", values)


def _accept(con, source, values, raw):
    """One source ID owns one accepted payload, regardless of ERP availability."""
    rid = values[0]
    previous = _existing(con, source, rid)
    if previous:
        if source == "orders":
            same = tuple(previous) == values
        else:
            same = json.loads(previous["raw_json"]) == json.loads(raw)
        if not same:
            raise ValueError("Conflicting duplicate record ID")
        return "duplicate"

    if source != "orders":
        orphan = con.execute(
            "SELECT raw_payload FROM orphan_evidence WHERE source=? AND record_id=?",
            (source, rid),
        ).fetchone()
        if orphan:
            if json.loads(orphan["raw_payload"]) != json.loads(raw):
                raise ValueError("Conflicting duplicate record ID")
            return "duplicate"
        if not _existing(con, "orders", values[1]):
            con.execute("INSERT INTO orphan_evidence VALUES (?,?,?,?)", (source, rid, values[1], raw))
            return "accepted"

    _insert(con, source, values)
    return "accepted"


def resolve_orphans(con):
    """Promote previously accepted records even without replay of the child feeds."""
    for saved in con.execute("SELECT * FROM orphan_evidence").fetchall():
        source, rid = saved["source"], saved["record_id"]
        raw = saved["raw_payload"]
        existing = _existing(con, source, rid)
        if not existing and not _existing(con, "orders", saved["order_id"]):
            continue
        try:
            values = _values(source, json.loads(raw), raw)
            if values[:2] != (rid, saved["order_id"]):
                raise ValueError("Orphan payload does not match stored identifiers")
            # A legacy database can already have this ID in both stores.
            if existing:
                if json.loads(existing["raw_json"]) != json.loads(raw):
                    raise ValueError("Conflicting duplicate record ID")
            else:
                _insert(con, source, values)
        except ValueError as exc:
            quarantine(con, source, rid, str(exc), raw)
        # The canonical row or quarantine now retains the payload in this transaction.
        con.execute("DELETE FROM orphan_evidence WHERE source=? AND record_id=?", (source, rid))


def accept_record(con, source, row):
    """Validate and route one input inside the caller's transaction."""
    raw = raw_payload(row)
    return _accept(con, source, _values(source, row, raw), raw)


def ingest(data_dir=None, db_path=None):
    sources = read_sources(data_dir or DATA)
    summary = {}
    with closing(connect(db_path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        for source, rows in sources.items():
            counts = {"raw": len(rows), "accepted": 0, "duplicate": 0, "quarantined": 0}
            key = TABLES[source][1]
            for row in rows:
                try:
                    result = accept_record(con, source, row)
                except ValueError as exc:
                    identifier = row.get(key) if isinstance(row, dict) else None
                    rid = str(identifier).strip() if identifier is not None else ""
                    added = quarantine(con, source, rid or "(missing)", str(exc), raw_payload(row))
                    result = "quarantined" if added else "duplicate"
                counts[result] += 1
            summary[source] = counts
            if source == "orders":
                resolve_orphans(con)
    return summary
