"""SQLite schema and a transactional upgrade for databases from the first demo."""
import hashlib
import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[1] / "swiftship.db"
QUARANTINE = """
CREATE TABLE IF NOT EXISTS quarantine(
    source TEXT NOT NULL,
    record_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    raw_payload TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    PRIMARY KEY(source, record_id, reason, payload_hash)
)
"""

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS orders(order_id TEXT PRIMARY KEY, customer_name TEXT NOT NULL, customer_tier TEXT NOT NULL, carrier TEXT NOT NULL, order_date TEXT NOT NULL, promised_date TEXT NOT NULL, order_value_cents INTEGER NOT NULL, contracted_rate_cents INTEGER NOT NULL, order_status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tracking_events(event_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(order_id), status TEXT NOT NULL, event_at TEXT NOT NULL, raw_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS invoices(invoice_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(order_id), carrier TEXT NOT NULL, invoice_date TEXT NOT NULL, amount_cents INTEGER NOT NULL, currency TEXT NOT NULL, raw_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orphan_evidence(source TEXT NOT NULL, record_id TEXT NOT NULL, order_id TEXT NOT NULL, raw_payload TEXT NOT NULL, PRIMARY KEY(source,record_id));
CREATE INDEX IF NOT EXISTS idx_events_order_time ON tracking_events(order_id,event_at);
CREATE INDEX IF NOT EXISTS idx_invoices_order ON invoices(order_id);
CREATE INDEX IF NOT EXISTS idx_orphan_order ON orphan_evidence(order_id);
CREATE TABLE IF NOT EXISTS workflow_log(
    entry_id INTEGER PRIMARY KEY,
    case_key TEXT NOT NULL,
    evidence_version TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    operator TEXT NOT NULL,
    action TEXT NOT NULL,
    previous_status TEXT NOT NULL,
    new_status TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workflow_case ON workflow_log(case_key, entry_id);
"""


def payload_hash(raw):
    """Ignore JSON key order and spacing, retaining the original text separately."""
    try:
        canonical = json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"))
    except ValueError:  # A legacy rejection may store unparseable text.
        canonical = raw
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def quarantine(con, source, record_id, reason, raw):
    inserted = con.execute(
        """INSERT INTO quarantine(source, record_id, reason, raw_payload, payload_hash)
           VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
        (source, record_id, reason, raw, payload_hash(raw)),
    )
    return inserted.rowcount == 1


def _ensure_quarantine(con):
    def columns():
        return {row["name"] for row in con.execute("PRAGMA table_info(quarantine)")}

    if "payload_hash" in columns():
        return
    with con:
        # Recheck after taking the writer lock in case two dashboard sessions overlap.
        con.execute("BEGIN IMMEDIATE")
        names = columns()
        if "payload_hash" in names:
            return
        if names:
            con.execute("ALTER TABLE quarantine RENAME TO quarantine_legacy")
        con.execute(QUARANTINE)
        if names:
            for row in con.execute(
                "SELECT source,record_id,reason,raw_payload FROM quarantine_legacy"
            ):
                quarantine(con, *row)


REPLAY_SCHEMA = """
CREATE TABLE IF NOT EXISTS replay_log(
    attempt_id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    record_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    operator TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    correction TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('Invalid','Validated','Replayed')),
    detail TEXT NOT NULL,
    FOREIGN KEY(source, record_id, reason, payload_hash)
        REFERENCES quarantine(source, record_id, reason, payload_hash)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_replay_success
ON replay_log(source, record_id, reason, payload_hash) WHERE outcome='Replayed';
"""


def read_quarantine(con):
    """Keep the rejected row intact, including after re-import of the source files."""
    return [dict(r) for r in con.execute("""
        SELECT q.*, (a.attempt_id IS NOT NULL) AS replayed
        FROM quarantine q LEFT JOIN replay_log a
        ON (q.source, q.record_id, q.reason, q.payload_hash) =
           (a.source, a.record_id, a.reason, a.payload_hash) AND a.outcome='Replayed'
        ORDER BY q.source, q.record_id, q.payload_hash
    """)]


def connect(path=None):
    db = Path(path) if path else DB_PATH
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.row_factory = sqlite3.Row
        con.executescript(SCHEMA)
        _ensure_quarantine(con)
        # Reference the upgraded composite key only after any legacy rename.
        con.executescript(REPLAY_SCHEMA)
        return con
    except Exception:
        con.close()
        raise
