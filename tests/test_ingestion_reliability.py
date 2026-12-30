"""Exercise the same ingest entry point with small, isolated feed variants."""
import csv
import json
import sqlite3
from contextlib import closing

import pytest

from src.database import connect
from src.ingestion import DATA, ingest, money_cents, read_sources
from src.report import read_report

SEED = read_sources(DATA)
ORDER = SEED["orders"][0]
EVENT = next(e for e in SEED["tracking"] if e["event_id"] == "EVT-0001")
INVOICE = SEED["invoices"][0]


def write_feeds(folder, *, orders=(), tracking=(), invoices=()):
    for file, rows, sample in (("orders", orders, ORDER), ("invoices", invoices, INVOICE)):
        with (folder / f"{file}.csv").open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=sample)
            writer.writeheader()
            writer.writerows(rows)
    (folder / "tracking_events.json").write_text(json.dumps(tracking), encoding="utf-8")


def snapshot(db):
    with closing(connect(db)) as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        return {name: [dict(r) for r in con.execute(f"SELECT * FROM {name} ORDER BY rowid")]
                for name in ("orders", "tracking_events", "invoices", "quarantine", "orphan_evidence")}


def test_seed_replay_preserves_complete_snapshot_and_original_rejections(tmp_path):
    db = tmp_path / "audit.db"
    ingest(DATA, db)
    first = snapshot(db)
    assert [len(rows) for rows in first.values()] == [60, 220, 65, 2, 10]
    for record in first["quarantine"]:
        source = record["source"]
        key, reason = {
            "tracking": ("event_id", "Malformed timestamp: 'invalid-date'"),
            "invoices": ("invoice_id", "Malformed monetary amount: 'not-a-number'"),
        }[source]
        original = next(x for x in SEED[source] if x[key] == record["record_id"])
        assert record["reason"] == reason
        assert json.loads(record["raw_payload"]) == original
    replay = ingest(DATA, db)
    assert all(r["duplicate"] == r["raw"] and r["quarantined"] == r["accepted"] == 0
               for r in replay.values())
    assert snapshot(db) == first


def test_distinct_conflicts_and_missing_ids_survive_exact_replays(tmp_path):
    db = tmp_path / "evidence.db"
    rejected = [
        dict(EVENT, status="Delayed"), dict(EVENT, status="InTransit"),
        dict(EVENT, event_id=""), dict(EVENT, event_id="", status="Delayed"),
    ]
    copy = dict(reversed(list(rejected[0].items())))
    write_feeds(tmp_path, orders=[ORDER], tracking=[EVENT, *rejected, copy, rejected[-1]])
    assert ingest(tmp_path, db)["tracking"] == {
        "raw": 7, "accepted": 1, "duplicate": 2, "quarantined": 4,
    }
    first = snapshot(db)
    rows = first["quarantine"]
    assert [json.loads(r["raw_payload"]) for r in rows] == rejected
    assert len({r["payload_hash"] for r in rows}) == 4
    assert {r["reason"] for r in rows} == {
        "Missing required field: event_id", "Conflicting duplicate record ID",
    }
    assert ingest(tmp_path, db)["tracking"]["duplicate"] == 7
    assert snapshot(db) == first


@pytest.mark.parametrize("token, expected", [
    ("0", 0), ("1.2", 120), ("$1,234.56", 123456), (" 5000.00 ", 500000),
    ("$12,345,678", 1234567800), ("92233720368547758.07", 2**63 - 1),
])
def test_supported_usd(token, expected):
    assert money_cents(token) == expected


@pytest.mark.parametrize("token", [
    "1,2,3.00", "1$5.00", "1,23", "12,34.56", "1.000,00", "1 234.56",
    "1.001", "1.", ".50", "1e2", "1_200", "EUR 3", "€1", "NaN", "-Infinity",
    float("inf"), float("nan"), "", " ", "++1", "-1", "$$1", None, True, [], "92233720368547758.08",
])
def test_ambiguous_or_invalid_money_is_rejected(token):
    with pytest.raises(ValueError):
        money_cents(token)


def test_bad_rows_in_each_source_do_not_abort_valid_neighbors(tmp_path):
    db = tmp_path / "malformed.db"
    invalid_events = [None, [], "scalar", 3, False, {}, dict(EVENT, order_id=[]),
                      dict(EVENT, status=42), dict(EVENT, timestamp=None),
                      dict(EVENT, event_id={"bad": "id"}), dict(EVENT, status="Invented")]
    write_feeds(
        tmp_path, orders=[dict(ORDER, customer_name=" "), dict(ORDER, customer_tier="Other"),
                          dict(ORDER, contracted_rate="1$5.00"), ORDER],
        tracking=[*invalid_events, EVENT],
        invoices=[dict(INVOICE, amount="1,2,3.00"), dict(INVOICE, currency="EUR"),
                  dict(INVOICE, currency=""), dict(INVOICE, invoice_date=""), INVOICE],
    )
    result = ingest(tmp_path, db)
    assert [r["accepted"] for r in result.values()] == [1, 1, 1]
    assert [r["quarantined"] for r in result.values()] == [3, len(invalid_events), 4]
    rows = snapshot(db)["quarantine"]
    assert [json.loads(r["raw_payload"]) for r in rows if r["source"] == "tracking"] == invalid_events
    assert {r["reason"] for r in rows} >= {
        "Expected a JSON object for the source record", "Invalid field type for status: expected text",
        "Missing required field: timestamp", "Missing required field: customer_name",
        "Missing required field: invoice_date", "Unsupported currency: 'EUR'",
        "Malformed monetary amount: '1,2,3.00'", "Malformed monetary amount: '1$5.00'",
    }
    assert all(r["quarantined"] == 0 for r in ingest(tmp_path, db).values())


@pytest.mark.parametrize("orphan_first", [False, True])
def test_identity_cannot_cross_storage_boundaries(tmp_path, orphan_first):
    db = tmp_path / "ownership.db"
    for orphan in (orphan_first, not orphan_first):
        oid = "UNKNOWN" if orphan else ORDER["order_id"]
        write_feeds(tmp_path, orders=[ORDER], tracking=[dict(EVENT, order_id=oid)],
                    invoices=[dict(INVOICE, order_id=oid)])
        result = ingest(tmp_path, db)
    assert result["tracking"]["quarantined"] == result["invoices"]["quarantined"] == 1
    state = snapshot(db)
    assert len(state["orphan_evidence"]) == (2 if orphan_first else 0)
    assert len(state["tracking_events"]) == len(state["invoices"]) == int(not orphan_first)
    assert {r["reason"] for r in state["quarantine"]} == {"Conflicting duplicate record ID"}
    assert all(r["duplicate"] == r["raw"] for r in ingest(tmp_path, db).values())
    assert state == snapshot(db)


def test_late_erp_order_promotes_orphans_without_replaying_the_children(tmp_path):
    db = tmp_path / "arrival.db"
    bills = [INVOICE, dict(INVOICE, invoice_id="INV-DISTINCT")]
    write_feeds(tmp_path, tracking=[EVENT], invoices=bills)
    waiting = read_report(tmp_path, db)
    assert len(waiting.orphans) == len(waiting.findings) == 3
    assert waiting.totals["total_cents"] == 0
    write_feeds(tmp_path, orders=[ORDER])
    ingest(tmp_path, db)
    state = snapshot(db)
    assert not state["orphan_evidence"] and not state["quarantine"]
    assert len(state["tracking_events"]) == 1 and len(state["invoices"]) == 2
    write_feeds(tmp_path, orders=[ORDER], tracking=[EVENT], invoices=bills)
    assert all(r["duplicate"] == r["raw"] for r in ingest(tmp_path, db).values())
    assert snapshot(db) == state
    report = read_report(tmp_path, db)
    assert report.totals["by_type"]["Billing Overcharge"] == 19400


def test_legacy_quarantine_migration_keeps_original_bytes_and_existing_rows(tmp_path):
    db = tmp_path / "legacy.db"
    bad = dict(EVENT, timestamp="bad")
    old_text = json.dumps(bad, indent=2)
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("""CREATE TABLE quarantine(source TEXT NOT NULL, record_id TEXT NOT NULL,
                     reason TEXT NOT NULL, raw_payload TEXT NOT NULL,
                     PRIMARY KEY(source, record_id, reason))""")
        con.execute("INSERT INTO quarantine VALUES(?,?,?,?)",
                    ("tracking", EVENT["event_id"], "Malformed timestamp: 'bad'", old_text))
    write_feeds(tmp_path, tracking=[bad, dict(bad, status="Delayed")], orders=[ORDER])
    summary = ingest(tmp_path, db)
    assert summary["tracking"]["quarantined"] == summary["tracking"]["duplicate"] == 1
    saved = snapshot(db)
    assert saved["quarantine"][0]["raw_payload"] == old_text
    assert len(saved["quarantine"]) == 2
    with closing(connect(db)) as con:
        assert con.execute("SELECT raw_payload FROM quarantine_legacy").fetchone()[0] == old_text
    ingest(tmp_path, db)
    assert snapshot(db) == saved


def test_legacy_cross_store_collision_is_preserved_for_review(tmp_path):
    db = tmp_path / "collision.db"
    write_feeds(tmp_path, orders=[ORDER], tracking=[EVENT])
    ingest(tmp_path, db)
    other = dict(EVENT, order_id="UNKNOWN")
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO orphan_evidence VALUES (?,?,?,?)",
                    ("tracking", EVENT["event_id"], "UNKNOWN", json.dumps(other)))
    ingest(tmp_path, db)
    state = snapshot(db)
    assert not state["orphan_evidence"]
    assert json.loads(state["quarantine"][0]["raw_payload"]) == other
    assert json.loads(state["tracking_events"][0]["raw_json"]) == EVENT


def test_unreadable_document_and_unclosed_csv_row_retain_text_on_replay(tmp_path):
    db = tmp_path / "syntax.db"
    write_feeds(tmp_path, orders=[ORDER], invoices=[INVOICE])
    broken_json = '[{"event_id":"EVT-X",]'
    broken_csv = 'INV-BROKEN,"unfinished\n'
    (tmp_path / "tracking_events.json").write_text(broken_json, encoding="utf-8")
    with (tmp_path / "invoices.csv").open("a", encoding="utf-8", newline="") as stream:
        stream.write(broken_csv)
    report = read_report(tmp_path, db)
    assert len(report.orders) == 1 and len(report.invoices[ORDER["order_id"]]) == 1
    rejected = {r["source"]: r for r in report.quarantine}
    assert json.loads(rejected["tracking"]["raw_payload"]) == broken_json
    assert "Malformed JSON" in rejected["tracking"]["reason"]
    assert "line 1 column 22" in rejected["tracking"]["reason"]
    assert json.loads(rejected["invoices"]["raw_payload"]) == broken_csv
    assert "unexpected end of data" in rejected["invoices"]["reason"]
    assert all(r["duplicate"] == r["raw"] for r in ingest(tmp_path, db).values())
    assert len(snapshot(db)["quarantine"]) == 2


def test_offset_dates_are_compared_in_utc_and_raw_scans_are_preserved(tmp_path):
    db = tmp_path / "offsets.db"
    order = dict(ORDER, promised_date="2026-12-10T04:30:00+05:30")
    delivered = dict(EVENT, status="Delivered", timestamp="2026-12-09T23:00:00Z")
    invalid = dict(EVENT, event_id="BAD-OFFSET", timestamp="2026-12-10T04:30:00+25:00")
    invoice = dict(INVOICE, invoice_date="2026-12-09 22:15:00-04:00")
    write_feeds(tmp_path, orders=[order], tracking=[invalid, delivered], invoices=[invoice])
    report = read_report(tmp_path, db)
    oid = order["order_id"]
    assert report.orders[oid]["promised_date"] == "2026-12-09 23:00:00"
    assert report.events[oid][0]["event_at"] == report.orders[oid]["promised_date"]
    assert json.loads(report.events[oid][0]["raw_json"]) == delivered
    assert report.invoices[oid][0]["invoice_date"] == "2026-12-10 02:15:00"
    assert report.count("SLA Breach") == 0
    assert [row["record_id"] for row in report.quarantine] == ["BAD-OFFSET"]


def test_missing_and_non_utf8_feeds_do_not_block_good_records_or_duplicate_errors(tmp_path):
    db = tmp_path / "partial.db"
    write_feeds(tmp_path, invoices=[INVOICE])
    (tmp_path / "orders.csv").unlink()
    broken = b'[{"event_id":"\xff"}]'
    (tmp_path / "tracking_events.json").write_bytes(broken)
    partial = read_report(tmp_path, db)
    rejected = {row["source"]: row for row in partial.quarantine}
    assert rejected["orders"]["reason"] == "Missing feed: orders.csv"
    assert "Invalid UTF-8 in tracking_events.json" in rejected["tracking"]["reason"]
    assert json.loads(rejected["tracking"]["raw_payload"]) == "hex:" + broken.hex()
    assert partial.unmatched_invoice_cents == money_cents(INVOICE["amount"])
    assert partial.totals["total_cents"] == 0
    first = snapshot(db)
    assert all(r["raw"] == r["duplicate"] for r in ingest(tmp_path, db).values())
    assert snapshot(db) == first
    write_feeds(tmp_path, orders=[ORDER], tracking=[EVENT], invoices=[INVOICE])
    restored = read_report(tmp_path, db)
    assert restored.unmatched_invoice_cents == 0
    assert len(restored.invoices[ORDER["order_id"]]) == 1
