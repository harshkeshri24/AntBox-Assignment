"""Reconcile one delivery history and one invoice ledger per ERP order."""
from collections import defaultdict
from contextlib import closing
from datetime import timedelta

import pandas as pd

from .config import (
    ACTIVE_SCANS, AS_OF, ATTRIBUTION_PRIORITY, BILLING, BILLING_TOLERANCE_CENTS,
    CONFLICT, MULTIPLE_INVOICE_TOLERANCE_CENTS, SLA, SLA_PENALTY_RATES,
    STALL, STALL_HOURS, STALLED_EXPOSURE_CENTS,
)
from .database import connect


def delivery_conflict(events):
    """Flag regressions even if a later delivery arrives or scans tie in time."""
    delivered = [e["event_at"] for e in events if e["status"] == "Delivered"]
    if not delivered:
        return False
    first_delivery = min(delivered)
    return any(e["status"] in ACTIVE_SCANS and e["event_at"] >= first_delivery for e in events)


def classify_order(order, latest_status="Unknown", latest_event_at=None,
                   invoiced_cents=0, invoice_count=0, as_of=AS_OF, tracking_conflict=False):
    """Billing remains independently assessable when the delivery status is disputed."""
    findings = []
    cancelled = order.get("order_status", "").lower() == "cancelled"
    if not cancelled and not tracking_conflict:
        promised = pd.Timestamp(order["promised_date"])
        scan = pd.Timestamp(latest_event_at) if latest_event_at else None
        delivered = latest_status == "Delivered"
        observed = scan if delivered else pd.Timestamp(as_of)
        if observed is not None and observed > promised:
            tier = order.get("customer_tier", "Standard")
            findings.append((SLA, SLA_PENALTY_RATES[tier], "Estimated"))
        if (latest_status in ACTIVE_SCANS and scan is not None
                and pd.Timestamp(as_of) - scan > timedelta(hours=STALL_HOURS)):
            findings.append((STALL, STALLED_EXPOSURE_CENTS, "Estimated"))

    total = int(invoiced_cents or 0)
    if invoice_count and total > 0:
        difference = total if cancelled else total - int(order["contracted_rate_cents"])
        tolerance = (MULTIPLE_INVOICE_TOLERANCE_CENTS if invoice_count > 1
                     else BILLING_TOLERANCE_CENTS)
        if cancelled or difference > tolerance:
            findings.append((BILLING, difference, "Confirmed"))
    if tracking_conflict:
        findings.append((CONFLICT, 0, "Observed"))
    return findings


def _order_rows(order, scans, bills):
    last = scans[-1] if scans else {}
    status = last.get("status", "Unknown")
    timestamp = last.get("event_at")
    conflict = delivery_conflict(scans)
    total = sum(b["amount_cents"] for b in bills)
    findings = classify_order(order, status, timestamp, total, len(bills), tracking_conflict=conflict)
    winner = next((kind for kind in ATTRIBUTION_PRIORITY
                   if any(k == kind and amount > 0 for k, amount, _ in findings)), None)
    for kind, impact, certainty in findings:
        yield {
            **order, "exception_type": kind, "impact_cents": impact, "certainty": certainty,
            "attributed_impact_cents": impact if kind == winner else 0,
            "latest_status": status, "latest_event_at": timestamp or "",
            "tracking_conflict": conflict, "invoiced_cents": total,
            "invoice_ids": [b["invoice_id"] for b in bills],
            "invoice_details": [(b["invoice_id"], b["invoice_date"], b["amount_cents"]) for b in bills],
            "evidence_source": "tracking" if kind == CONFLICT else "order",
        }


def read_evidence(con):
    events, invoices = defaultdict(list), defaultdict(list)
    orders = {r["order_id"]: dict(r) for r in con.execute("SELECT * FROM orders ORDER BY order_id")}
    for r in con.execute("""SELECT e.* FROM tracking_events e JOIN orders USING(order_id)
                            ORDER BY event_at, event_id"""):
        events[r["order_id"]].append(dict(r))
    for r in con.execute("""SELECT i.* FROM invoices i JOIN orders USING(order_id)
                            ORDER BY invoice_date, invoice_id"""):
        invoices[r["order_id"]].append(dict(r))
    orphans = [dict(r) for r in con.execute("SELECT * FROM orphan_evidence ORDER BY order_id, source, record_id")]
    return orders, dict(events), dict(invoices), orphans


def reconcile_evidence(orders, events, invoices, orphans):
    rows = []
    for oid, order in orders.items():
        rows.extend(_order_rows(order, events.get(oid, []), invoices.get(oid, [])))
    for orphan in orphans:
        rows.append({
            "order_id": orphan["order_id"], "carrier": "Unknown", "customer_tier": "Unknown",
            "exception_type": CONFLICT, "impact_cents": 0, "attributed_impact_cents": 0,
            "certainty": "Observed", "latest_status": "Unknown", "latest_event_at": "",
            "tracking_conflict": False, "invoiced_cents": 0, "evidence_source": orphan["source"],
            "raw_evidence": orphan["raw_payload"],
        })
    return pd.DataFrame(rows)


def reconcile(db_path=None):
    with closing(connect(db_path)) as con:
        con.execute("BEGIN")
        return reconcile_evidence(*read_evidence(con))


def summary(df):
    if df.empty:
        return {"total_cents": 0, "by_type": {}, "by_carrier": {}, "top_fixes": df}
    positive = df[df.attributed_impact_cents > 0]
    return {
        "total_cents": int(positive.attributed_impact_cents.sum()),
        "by_type": df.groupby("exception_type").attributed_impact_cents.sum().to_dict(),
        "by_carrier": df.groupby("carrier").attributed_impact_cents.sum().to_dict(),
        "top_fixes": positive.sort_values(["attributed_impact_cents", "order_id"],
                                         ascending=[False, True]).head(3),
    }
