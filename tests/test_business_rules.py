from datetime import timedelta
from pathlib import Path

import pandas as pd

from src.config import AS_OF, SLA_PENALTY_RATES
from src.database import connect
from src.diagnosis import email_drafts, explain
from src.ingestion import ingest
from src.reconciliation import classify_order, reconcile


def order(**overrides):
    value = {
        "order_id": "ORD-TEST",
        "customer_name": "Example Customer",
        "customer_tier": "Standard",
        "carrier": "DHL",
        "promised_date": "2026-12-20 12:00:00",
        "contracted_rate_cents": 10000,
        "order_status": "Active",
    }
    value.update(overrides)
    return value


def test_sla_tiers_and_cancelled_exclusion():
    delivered_late = AS_OF - timedelta(days=1)
    enterprise = classify_order(order(customer_tier="Enterprise"), "Delivered", delivered_late)
    standard = classify_order(order(customer_tier="Standard"), "Delivered", delivered_late)
    assert enterprise == [("SLA Breach", SLA_PENALTY_RATES["Enterprise"], "Estimated")]
    assert standard == [("SLA Breach", SLA_PENALTY_RATES["Standard"], "Estimated")]
    cancelled = classify_order(order(order_status="Cancelled"), "InTransit", delivered_late)
    assert not any(kind == "SLA Breach" for kind, _, _ in cancelled)


def test_invoice_tolerance_cancelled_charge_and_independent_duplicates():
    base = order(promised_date="2026-12-31 12:00:00")
    assert classify_order(base, "Delivered", AS_OF, 10100, 1) == []
    assert classify_order(base, "Delivered", AS_OF, 10101, 1) == [
        ("Billing Overcharge", 101, "Confirmed")
    ]
    cancelled = classify_order(order(order_status="Cancelled"), "Unknown", None, 10000, 1)
    assert ("Billing Overcharge", 10000, "Confirmed") in cancelled
    independent_invoice_ids = classify_order(base, "Delivered", AS_OF, 20000, 2)
    assert ("Billing Overcharge", 10000, "Confirmed") in independent_invoice_ids


def test_stalled_requires_more_than_48_hours_and_active_status():
    order_record = order(promised_date="2026-12-31 12:00:00")
    exactly_48h = AS_OF - timedelta(hours=48)
    over_48h = AS_OF - timedelta(hours=48, seconds=1)
    assert not any(item[0] == "Stalled Shipment" for item in classify_order(order_record, "InTransit", exactly_48h))
    assert ("Stalled Shipment", 2500, "Estimated") in classify_order(order_record, "Delayed", over_48h)
    assert not any(item[0] == "Stalled Shipment" for item in classify_order(order(order_status="Cancelled"), "Delayed", over_48h))


def test_sla_denominator_and_seed_financial_totals(tmp_path):
    db = tmp_path / "audit.db"
    ingest(Path(__file__).parents[1] / "data", db)
    con = connect(db)
    order_count = con.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    cancelled = con.execute("SELECT COUNT(*) FROM orders WHERE lower(order_status)='cancelled'").fetchone()[0]
    con.close()
    findings = reconcile(db)
    late_count = findings.loc[findings.exception_type == "SLA Breach", "order_id"].nunique()
    eligible = order_count - cancelled
    assert (order_count, cancelled, eligible, late_count) == (60, 3, 57, 19)
    assert late_count / eligible == 19 / 57
    # The one-per-order attributed total is independent of overlapping raw findings.
    assert findings.attributed_impact_cents.sum() == 466200
    assert findings.loc[findings.exception_type == "Billing Overcharge", "attributed_impact_cents"].sum() == 321200
    assert findings.loc[findings.exception_type == "SLA Breach", "attributed_impact_cents"].sum() == 145000
    assert findings.loc[findings.exception_type == "Stalled Shipment", "attributed_impact_cents"].sum() == 0
    assert (findings.groupby("order_id").attributed_impact_cents.apply(lambda values: (values > 0).sum()) <= 1).all()


def test_missing_carrier_and_no_false_seed_status_conflict(tmp_path):
    db = tmp_path / "carrier.db"
    ingest(Path(__file__).parents[1] / "data", db)
    con = connect(db)
    carrier = con.execute("SELECT carrier FROM orders WHERE order_id='ORD-0010'").fetchone()[0]
    con.close()
    result = reconcile(db)
    assert carrier == "Unknown"
    # Normal InTransit -> Delivered progress is not a contradictory status.
    tracked_conflicts = result[
        (result.exception_type == "Orphan or Conflict")
        & (result.evidence_source == "tracking")
        & result.order_id.str.startswith("ORD-")
    ]
    assert tracked_conflicts.empty


def test_diagnosis_and_email_figures_are_database_grounded(tmp_path):
    db = tmp_path / "grounded.db"
    ingest(Path(__file__).parents[1] / "data", db)
    finding = reconcile(db).query("exception_type == 'Billing Overcharge'").iloc[0].to_dict()
    narrative = explain(finding)
    drafts = email_drafts(finding)
    amount = f"${finding['invoiced_cents'] / 100:.2f}"
    contracted = f"${finding['contracted_rate_cents'] / 100:.2f}"
    assert finding["order_id"] in narrative
    assert amount in narrative and contracted in narrative
    assert finding["order_id"] in drafts["Carrier dispute notice"]
    assert amount in drafts["Carrier dispute notice"]
    assert finding["order_id"] in drafts["Customer shipment update"]
