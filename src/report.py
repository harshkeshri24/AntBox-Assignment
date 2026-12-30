"""Read the reconciled SQLite snapshot for all five views."""
import json
from collections import Counter
from contextlib import closing
from dataclasses import dataclass

import pandas as pd

from .config import BILLING, CONFLICT, SLA, STALL
from .database import connect, read_quarantine
from .ingestion import DATA, ingest, money_cents, parse_date, raw_payload, read_sources
from .reconciliation import read_evidence, reconcile_evidence, summary

SOURCES = {"orders": "ERP orders", "tracking": "Carrier events", "invoices": "Invoices"}


@dataclass
class Report:
    orders: dict
    events: dict
    invoices: dict
    orphans: list
    quarantine: list
    feeds: pd.DataFrame
    findings: pd.DataFrame
    totals: dict
    replayed: list

    @property
    def eligible(self):
        disputed = set(self.findings.loc[self.findings.tracking_conflict, "order_id"])
        return sum(o["order_status"].lower() != "cancelled" and oid not in disputed
                   for oid, o in self.orders.items())

    @property
    def unmatched_invoice_cents(self):
        return sum(money_cents(json.loads(row["raw_payload"])["amount"])
                   for row in self.orphans if row["source"] == "invoices")

    def count(self, kind):
        return int(self.findings.exception_type.eq(kind).sum())

    def attributed(self, kind):
        return self.totals["by_type"].get(kind, 0)

    def ranked_fixes(self):
        """Group attributed cents by the control that could prevent each loss."""
        amounts = Counter({
            "Alert operations before the promised date (estimate)": self.attributed(SLA),
            "Follow up on stalled shipments (estimate)": self.attributed(STALL),
        })
        billing = self.findings[self.findings.exception_type == BILLING]
        for case in billing.itertuples():
            order = self.orders[case.order_id]
            amount = case.attributed_impact_cents
            if order["order_status"] == "Cancelled":
                amounts["Stop charges on cancelled shipments"] += amount
                continue
            # Bills are ordered by issue time, then ID. Count the first bill's
            # rate excess once and only the remaining excess as repeat charges.
            first = self.invoices[case.order_id][0]["amount_cents"]
            rate_excess = max(first - order["contracted_rate_cents"], 0)
            amounts["Check invoice rates against contracts"] += rate_excess
            amounts["Block second charges pending review"] += amount - rate_excess
        return [(action, cents) for action, cents in amounts.most_common() if cents > 0]


def feed_counts(orders, events, invoices, orphans, quarantine, data_dir):
    """Show source duplicates, even when the whole batch was already in SQLite."""
    matched = {
        "orders": len(orders),
        "tracking": sum(map(len, events.values())),
        "invoices": sum(map(len, invoices.values())),
    }
    unmatched = Counter(row["source"] for row in orphans)
    invalid = Counter(row["source"] for row in quarantine)
    rows = []
    for key, records in read_sources(data_dir).items():
        unique = {raw_payload(r) for r in records}
        rows.append({
            "Source": SOURCES[key], "Raw": len(records), "Matched": matched[key],
            "Accepted": matched[key] + unmatched[key], "Duplicates": len(records) - len(unique),
            "Orphans": unmatched[key], "Quarantined": invalid[key],
        })
    return pd.DataFrame(rows)


def severity(row):
    cents = row["attributed_impact_cents"]
    if cents >= 30000:
        return "Critical"
    if cents >= 10000:
        return "High"
    if cents > 0:
        return "Moderate"
    return "Review" if row["exception_type"] == CONFLICT else "Informational"


def issue(row, bills):
    kind = row["exception_type"]
    if kind == BILLING:
        if row["order_status"] == "Cancelled":
            return "Cancelled shipment billed"
        if len(bills) > 1:
            if bills[0]["amount_cents"] > row["contracted_rate_cents"]:
                return "Multiple charges + rate variance"
            return "Possible duplicate charge"
        return "Rate above contract"
    if kind == SLA:
        return "Late delivery" if row["latest_status"] == "Delivered" else "Overdue delivery"
    if kind == CONFLICT:
        if row["orphan"]:
            return "Unmatched invoice" if row["evidence_source"] == "invoices" else "Unmatched event"
        return "Conflicting statuses"
    return "Stalled shipment"


def enrich(findings, orders, invoices):
    """Keep canonical field names for evidence, emails and filtering."""
    cases = []
    for case in findings.to_dict("records"):
        oid = case["order_id"]
        case["orphan"] = oid not in orders
        case["record_id"] = oid
        bills = invoices.get(oid, [])
        case["invoice_ids"] = [bill["invoice_id"] for bill in bills]
        if case["orphan"]:
            raw = json.loads(case["raw_evidence"])
            case["contracted_rate_cents"] = None
            case["invoiced_cents"] = None
            if case["evidence_source"] == "invoices":
                case.update(record_id=raw["invoice_id"], carrier=raw.get("carrier") or "Unknown",
                            invoiced_cents=money_cents(raw["amount"]), invoice_ids=[raw["invoice_id"]])
            else:
                case.update(record_id=raw["event_id"], latest_status=raw["status"],
                            latest_event_at=parse_date(raw["timestamp"]))
        case["issue"] = issue(case, bills)
        case["severity"] = severity(case)
        cases.append(case)
    if not cases:
        return pd.DataFrame(columns=[
            "order_id", "exception_type", "carrier", "customer_tier", "attributed_impact_cents",
            "impact_cents", "severity", "certainty", "issue", "latest_event_at", "orphan", "tracking_conflict",
        ])
    return pd.DataFrame(cases).sort_values(
        ["attributed_impact_cents", "order_id", "exception_type", "record_id"],
        ascending=[False, True, True, True], ignore_index=True,
    )


def read_report(data_dir=None, db_path=None):
    data_dir = data_dir or DATA
    ingest(data_dir, db_path)
    with closing(connect(db_path)) as db:
        db.execute("BEGIN")
        orders, events, invoices, orphans = read_evidence(db)
        records = read_quarantine(db)
        quarantine = [r for r in records if not r["replayed"]]
        replayed = [r for r in records if r["replayed"]]
    feeds = feed_counts(orders, events, invoices, orphans, quarantine, data_dir)
    findings = enrich(reconcile_evidence(orders, events, invoices, orphans), orders, invoices)
    return Report(orders, events, invoices, orphans, quarantine, feeds, findings, summary(findings), replayed)


def filter_cases(cases, search, filters, sort):
    result = cases[cases.order_id.str.contains(search.strip(), case=False, regex=False, na=False)]
    for field, choices in filters.items():
        if choices:
            result = result[result[field].isin(choices)]
    key, ascending = {
        "Highest exposure": ("attributed_impact_cents", False),
        "Lowest exposure": ("attributed_impact_cents", True),
        "Order ID": ("order_id", True),
        "Latest update": ("latest_event_at", False),
    }[sort]
    return result.sort_values(key, ascending=ascending, kind="stable")


def export_cases(cases):
    result = cases.rename(columns={
        "order_id": "Order ID", "record_id": "Record ID", "carrier": "Carrier",
        "customer_tier": "Customer tier", "exception_type": "Exception", "issue": "Issue",
        "severity": "Severity", "certainty": "Exposure type", "promised_date": "Promised delivery",
        "latest_status": "Latest status", "latest_event_at": "Latest update",
    }).filter(items=["Order ID", "Record ID", "Carrier", "Customer tier", "Exception", "Issue",
                     "Severity", "Exposure type", "Promised delivery", "Latest status", "Latest update"])
    for field, label in [("attributed_impact_cents", "Exposure"), ("contracted_rate_cents", "Contract"),
                         ("invoiced_cents", "Invoiced")]:
        result[f"{label} (USD)"] = cases[field] / 100
    return result.to_csv(index=False, float_format="%.2f").encode("utf-8-sig")
