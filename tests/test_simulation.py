"""Schema drift and ingestion exercises must never touch the dashboard ledger."""
from contextlib import closing
import json

from src import database
from src.ingestion import DATA, FILES, ingest
from src.report import read_report
from src.simulation import Simulation


def test_dirty_feed_real_parsing_replay_and_safe_reset(tmp_path, monkeypatch):
    main = tmp_path / "dashboard.db"
    monkeypatch.setattr(database, "DB_PATH", main)
    report = read_report()
    files = {p: p.read_bytes() for p in [main, *(DATA / f for f in FILES.values())]}
    sim = Simulation()
    try:
        counts = sim.run()
        assert counts["orders"] == {"raw": 2, "accepted": 0, "quarantined": 2, "duplicate": 0}
        assert counts["tracking"] == counts["invoices"] == {
            "raw": 3, "accepted": 1, "quarantined": 1, "duplicate": 1,
        }
        rows, orphans = sim.snapshot()
        assert len(rows) == 4 and orphans == 2
        orders = [r for r in rows if r["source"] == "orders"]
        assert len(orders) == 2
        assert all(r["reason"] == "Missing required field: promised_date" for r in orders)
        assert all("delivery_due" in json.loads(r["raw_payload"]) for r in orders)
        assert {r["reason"] for r in rows} >= {
            "Malformed timestamp: 'bad-date'", "Malformed monetary amount: '1,2,3'"}
        repeats = ingest(sim.folder, sim.db_path)
        assert all(v["raw"] == v["duplicate"] for v in repeats.values())
        assert sim.snapshot() == (rows, orphans)
        assert sim.run() == counts and sim.number == 2
        assert len(sim.snapshot()[0]) == 8
    finally:
        sim.reset()
    assert not sim.folder.exists()
    assert all(p.read_bytes() == before for p, before in files.items())
    assert report.totals["total_cents"] == read_report().totals["total_cents"] == 466200


def test_simulation_sessions_do_not_share_storage():
    first, second = Simulation(), Simulation()
    try:
        first.run()
        second.run()
        assert first.db_path != second.db_path
        first.reset()
        with closing(database.connect(second.db_path)) as con:
            assert con.execute("SELECT count(*) FROM quarantine").fetchone()[0] == 4
    finally:
        first.reset()
        second.reset()
