"""Session-owned disposable feeds. All parsing and inserts use the actual pipeline."""
import csv
import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .database import connect, read_quarantine
from .ingestion import FILES, ingest


def _batch(number):
    prefix = f"SIM-{number:04d}"
    orders = [{
        "order_id": f"{prefix}-{letter}", "customer_name": "Simulation", "customer_tier": "Standard",
        "carrier": "Demo carrier", "order_date": "2026-12-01 08:00:00",
        # Simulated ERP schema change affects the entire CSV, including its header.
        "delivery_due": "2026-12-10 12:00:00",
        "order_value": "200.00", "contracted_rate": "40.00", "order_status": "Active",
    } for letter in ("A", "B")]
    event = {"order_id": orders[0]["order_id"], "event_id": f"{prefix}-SCAN",
             "status": "InTransit", "timestamp": "2026-12-02T10:00:00"}
    bill = {"order_id": orders[0]["order_id"], "invoice_id": f"{prefix}-BILL",
            "amount": "40.00", "currency": "USD", "carrier": "Demo carrier",
            "invoice_date": "2026-12-03 12:00:00"}
    return {
        "orders": orders,
        "tracking": [event, event, dict(event, event_id=f"{prefix}-BAD-SCAN", timestamp="bad-date")],
        "invoices": [bill, bill, dict(bill, invoice_id=f"{prefix}-BAD-BILL", amount="1,2,3")],
    }


class Simulation:
    """Use a private directory per Streamlit session. Never accept a reset path."""

    def __init__(self):
        self._temp = TemporaryDirectory(prefix="swiftship-simulation-")
        self.folder = Path(self._temp.name)
        self.db_path = self.folder / "simulation.db"
        self.number = 0
        self.counts = {}

    def run(self):
        batch = _batch(self.number + 1)
        for source, rows in batch.items():
            with (self.folder / FILES[source]).open("w", encoding="utf-8", newline="") as stream:
                if source == "tracking":
                    json.dump(rows, stream)
                else:
                    writer = csv.DictWriter(stream, fieldnames=rows[0])
                    writer.writeheader()
                    writer.writerows(rows)
        self.counts = ingest(self.folder, self.db_path)
        self.number += 1
        return self.counts

    def snapshot(self):
        with closing(connect(self.db_path)) as db:
            rows = read_quarantine(db)
            orphans = db.execute("SELECT count(*) FROM orphan_evidence").fetchone()[0]
            return rows, orphans

    def reset(self):
        self._temp.cleanup()
