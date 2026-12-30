"""A case's current state is its latest committed transition for this evidence."""
import json
from contextlib import closing
from datetime import datetime, timezone

from .config import BILLING
from .database import connect, payload_hash
from .reconciliation import read_evidence, reconcile_evidence
from .report import enrich

APPROVE = "Approve Dispute"
RESOLVE = "Mark Resolved"
ESCALATE = "Escalate"
TRANSITIONS = {APPROVE: "Dispute approved", RESOLVE: "Resolved", ESCALATE: "Escalated"}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def operator_name(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
        raise ValueError("Enter an operator name of 1 to 80 characters.")
    if not value.strip().isprintable():
        raise ValueError("Use a single line for the operator name.")
    return value.strip()


def case_key(row):
    # Two orphans can share a reference, and a shipment can have several findings.
    return json.dumps([row[k] for k in ("order_id", "exception_type", "evidence_source", "record_id")])


def version(row):
    # An approval must never silently apply to an amended invoice ledger.
    if row["exception_type"] == BILLING:
        evidence = [row["order_status"], int(row["contracted_rate_cents"]), row["invoice_details"]]
    elif row["orphan"]:
        evidence = row["raw_evidence"]
    else:
        evidence = [row["latest_status"], row["latest_event_at"], row["promised_date"]]
    return payload_hash(json.dumps([case_key(row), evidence]))


def _history(con, key):
    return [dict(r) for r in con.execute(
        "SELECT * FROM workflow_log WHERE case_key=? ORDER BY entry_id DESC", (key,)
    )]


def history(row, db_path=None):
    with closing(connect(db_path)) as con:
        return _history(con, case_key(row))


def current_status(row, entries):
    if entries and entries[0]["evidence_version"] == version(row):
        return entries[0]["new_status"]
    return "Open"


def available_actions(row, status):
    if status == "Resolved":
        return []
    return [name for name, target in TRANSITIONS.items()
            if target != status and (name != APPROVE or row["exception_type"] == BILLING)]


def transition(row, action, operator, expected_entry, db_path=None):
    """Serialize concurrent decisions and reject a stale case, approval or click."""
    operator = operator_name(operator)
    key = case_key(row)
    with closing(connect(db_path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        orders, scans, invoices, orphans = read_evidence(con)
        findings = enrich(reconcile_evidence(orders, scans, invoices, orphans), orders, invoices)
        live = next((item for item in findings.to_dict("records") if case_key(item) == key), None)
        if live is None or version(live) != version(row):
            raise ValueError("The evidence changed. Refresh and review the exception again.")
        entries = _history(con, key)
        if (entries[0]["entry_id"] if entries else 0) != expected_entry:
            raise ValueError("Another decision was saved. Review the latest status before continuing.")
        previous = current_status(live, entries)
        if action not in available_actions(live, previous):
            raise ValueError("This action is unavailable for the current exception and status.")
        con.execute(
            """INSERT INTO workflow_log(case_key, evidence_version, occurred_at, operator,
               action, previous_status, new_status) VALUES (?,?,?,?,?,?,?)""",
            (key, version(live), utc_now(), operator, action, previous, TRANSITIONS[action]),
        )
        return TRANSITIONS[action]
