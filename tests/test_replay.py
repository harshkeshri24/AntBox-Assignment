"""A rejection is immutable evidence. Only a successful transaction adds a source row."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3

import pytest

from src import database
from src.config import BILLING
from src.diagnosis import email_drafts
from src.ingestion import ingest
from src.replay import attempts, correct
from src.report import read_report
from src.simulation import Simulation
from src.workflow import APPROVE, RESOLVE, current_status, history, transition


@pytest.fixture
def ledger(tmp_path):
    db = tmp_path / "replay.db"
    report = read_report(db_path=db)
    return db, {r["source"]: r for r in report.quarantine}


def proposal(record, **edits):
    return json.dumps({**json.loads(record["raw_payload"]), **edits})


def test_validate_replay_and_reingest_keep_one_invoice_and_history(ledger):
    db, errors = ledger
    record = errors["invoices"]
    text = proposal(record, amount="12.50")
    before = read_report(db_path=db)
    assert correct(record, text, "Jo", db_path=db).outcome == "Validated"
    assert read_report(db_path=db).invoices == before.invoices
    assert correct(record, text, "Jo", commit=True, db_path=db).outcome == "Replayed"
    for new in [text, proposal(record, amount="999.99")]:
        assert correct(record, new, "Sam", commit=True, db_path=db).outcome == "Already replayed"
    counts = ingest(db_path=db)
    assert all(v["raw"] == v["duplicate"] for v in counts.values())
    after = read_report(db_path=db)
    assert after.totals["total_cents"] == 466200 + 1250
    assert len(after.quarantine) == len(after.replayed) == 1
    assert after.replayed[0]["raw_payload"] == record["raw_payload"]
    assert len(after.invoices["ORD-0002"]) == 3
    assert after.feeds.Accepted.sum() + after.feeds.Quarantined.sum() + after.feeds.Duplicates.sum() == 374
    updated = after.findings.query('order_id == "ORD-0002"').iloc[0].to_dict()
    notice = email_drafts(updated)["Carrier dispute notice"]
    assert all(x in notice for x in ["INV-INVALID", "$604.50", "$308.50"])
    events = attempts(record, db)
    assert [r["outcome"] for r in events] == ["Replayed", "Validated"]
    assert events[0]["correction"] == text and events[0]["operator"] == "Jo"
    with closing(database.connect(db)) as con:
        assert not con.execute("PRAGMA foreign_key_check").fetchall()


@pytest.mark.parametrize("edit,reason", [
    ({"amount": "1,2,3"}, "Malformed monetary"),
    ({"amount": "92233720368546000.00"}, "combined amounts"),
    ({"amount": "70368744177664.01"}, "nearest cent"),
    ({"amount": "8", "currency": "EUR"}, "Unsupported currency"),
    ({"amount": "8", "invoice_id": "NEW"}, "original invoice_id"),
    ({"amount": "8", "order_id": "NEW"}, "original order_id"),
    ({"amount": "8", "invoice_date": "2027-01-01 00:00:00"}, "cutoff"),
    ('{"amount":', "Invalid JSON"),
    ('{"amount":1,"amount":2}', "Duplicate JSON"),
    ('{"amount":NaN}', "Non-finite"),
    ('[]', "single JSON object"),
])
def test_invalid_changes_keep_original_and_write_only_failed_attempt(ledger, edit, reason):
    db, errors = ledger
    record = errors["invoices"]
    text = proposal(record, **edit) if isinstance(edit, dict) else edit
    result = correct(record, text, "A", commit=True, db_path=db)
    assert result.outcome == "Invalid" and reason in result.detail
    report = read_report(db_path=db)
    assert report.totals["total_cents"] == 466200
    assert record in report.quarantine and not report.replayed
    assert attempts(record, db)[0]["correction"] == text


def test_concurrent_replay_and_invalid_then_corrected_scan(ledger):
    db, errors = ledger
    record = errors["tracking"]
    assert correct(record, record["raw_payload"], "Op", db_path=db).outcome == "Invalid"
    text = proposal(record, timestamp="2026-12-27T12:00:00")

    def run(operator):
        return correct(record, text, operator, commit=True, db_path=db).outcome

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(run, ["Op", "Other"])) == ["Already replayed", "Replayed"]
    assert [r["outcome"] for r in attempts(record, db)] == ["Replayed", "Invalid"]
    report = read_report(db_path=db)
    assert sum(e["event_id"] == "EVT-INVALID" for e in report.events["ORD-0001"]) == 1
    assert report.events["ORD-0001"][-1]["event_at"] == "2026-12-27 12:00:00"
    assert report.totals["total_cents"] == 466200


def test_replay_cannot_overwrite_or_duplicate_a_valid_invoice(ledger):
    db, _ = ledger
    with closing(database.connect(db)) as con, con:
        bill = con.execute("SELECT invoice_id,raw_json FROM invoices LIMIT 1").fetchone()
        row = json.loads(bill["raw_json"])
        for bad in ("err1", "err2"):
            database.quarantine(con, "invoices", bill["invoice_id"], "Bad", json.dumps(dict(row, amount=bad)))
        errors = [r for r in database.read_quarantine(con) if r["reason"] == "Bad"]
    assert len(errors) == 2
    for record, replacement in zip(errors, [row, dict(row, amount="12345")]):
        assert correct(record, json.dumps(replacement), "QA", commit=True, db_path=db).outcome == "Invalid"
        assert len(attempts(record, db)) == 1
    assert read_report(db_path=db).totals["total_cents"] == 466200


def test_simulated_erp_repair_promotes_matches_only_after_commit(ledger):
    db, _ = ledger
    sim = Simulation()
    try:
        sim.run()
        record = next(r for r in sim.snapshot()[0] if r["record_id"].endswith("-A"))
        row = json.loads(record["raw_payload"])
        row["promised_date"] = row.pop("delivery_due")
        text = json.dumps(row)
        with pytest.raises(ValueError, match="not found"):
            correct(record, text, "QA", commit=True, db_path=db)
        assert correct(record, text, "QA", db_path=sim.db_path).outcome == "Validated"
        assert sim.snapshot()[1] == 2
        assert correct(record, text, "QA", commit=True, db_path=sim.db_path).outcome == "Replayed"
        assert sim.snapshot()[1] == 0
        with closing(database.connect(sim.db_path)) as con:
            for table in ("orders", "tracking_events", "invoices"):
                assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 1
        assert read_report(db_path=db).totals["total_cents"] == 466200
    finally:
        sim.reset()


def test_replay_and_log_are_atomic_on_storage_error(ledger):
    db, errors = ledger
    record = errors["invoices"]
    with closing(database.connect(db)) as con, con:
        con.execute("""CREATE TRIGGER fail_log BEFORE INSERT ON replay_log
                       BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        correct(record, proposal(record, amount="5"), "Op", commit=True, db_path=db)
    report = read_report(db_path=db)
    assert report.totals["total_cents"] == 466200 and record in report.quarantine


def test_updated_ledger_needs_a_fresh_dispute_review(ledger):
    db, errors = ledger

    def billing_case():
        return next(r for r in read_report(db_path=db).findings.to_dict("records")
                    if r["exception_type"] == BILLING and r["order_id"] == "ORD-0002")

    row = billing_case()
    transition(row, APPROVE, "A", 0, db)
    record = errors["invoices"]
    correct(record, proposal(record, amount="10.00"), "A", commit=True, db_path=db)
    updated = billing_case()
    previous = history(updated, db)
    assert current_status(updated, previous) == "Open"
    with pytest.raises(ValueError, match="evidence changed"):
        transition(row, RESOLVE, "B", previous[0]["entry_id"], db)
    assert transition(updated, APPROVE, "B", previous[0]["entry_id"], db) == "Dispute approved"
    assert len(history(updated, db)) == 2
