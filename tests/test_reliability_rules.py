"""Financial policy and communications verified against independently queried evidence."""
import json
import re
from contextlib import closing
from datetime import timedelta

import pytest

from src.config import ACTIVE_SCANS, AS_OF, BILLING, CONFLICT, SLA, STALL
from src.database import connect
from src.diagnosis import diagnosis, email_drafts
from src.ingestion import ingest
from src.reconciliation import classify_order, reconcile
from src.report import read_report


@pytest.mark.parametrize("oid, amount", [("ORD-0011", 0), ("ORD-0004", 35600)])
def test_conflicting_scan_withholds_delay_and_updates_but_preserves_billing(tmp_path, oid, amount):
    db = tmp_path / "review.db"
    ingest(db_path=db)
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO tracking_events VALUES (?,?,?,?,?)",
                    ("REGRESSION", oid, "InTransit", "2026-12-28 09:00:00", "{}"))
    report = read_report(db_path=db)
    assert report.eligible == 56
    rows = report.findings.query("order_id == @oid")
    assert set(rows.exception_type) == ({BILLING, CONFLICT} if amount else {CONFLICT})
    assert rows.attributed_impact_cents.sum() == amount
    assert report.totals["total_cents"] == 466200
    for row in rows.to_dict("records"):
        assert row["tracking_conflict"]
        assert "withheld" in diagnosis(row)[0]
        drafts = email_drafts(row)
        if row["exception_type"] == BILLING:
            assert list(drafts) == ["Carrier dispute notice"]
            assert "$356.00" in drafts["Carrier dispute notice"]
        else:
            assert not drafts


def test_simultaneous_scan_is_ambiguous_even_if_delivery_sorts_last(tmp_path):
    db = tmp_path / "tie.db"
    ingest(db_path=db)
    with closing(connect(db)) as con, con:
        con.execute("""INSERT INTO tracking_events
                       SELECT 'AAA',order_id,'Delayed',event_at,'{}' FROM tracking_events
                       WHERE order_id='ORD-0010' AND status='Delivered'""")
    report = read_report(db_path=db)
    assert report.count(SLA) == 18 and report.eligible == 56
    assert report.totals["total_cents"] == 466200 - 15000
    rows = reconcile(db).query("order_id == 'ORD-0010'")
    assert rows.exception_type.tolist() == [CONFLICT]


@pytest.mark.parametrize("status", ACTIVE_SCANS)
def test_strict_stall_boundary_for_each_active_scan(status):
    order = {"order_status": "Active", "promised_date": AS_OF + timedelta(days=1)}
    last = AS_OF - timedelta(hours=48)
    assert not classify_order(order, status, last)
    assert classify_order(order, status, last - timedelta(seconds=1)) == [(STALL, 2500, "Estimated")]


@pytest.mark.parametrize("count,total,excess", [
    (1, 10100, 0), (1, 10101, 101), (2, 10000, 0), (2, 10001, 1), (2, 10099, 99),
])
def test_tolerance_depends_on_number_of_distinct_invoices(count, total, excess):
    order = {"promised_date": AS_OF, "contracted_rate_cents": 10000}
    expected = [(BILLING, excess, "Confirmed")] if excess else []
    assert classify_order(order, "Delivered", AS_OF, total, count) == expected


def test_cancellation_requires_positive_billing_and_disputes_full_charge():
    order = {"order_status": "Cancelled", "contracted_rate_cents": 10000}
    assert not classify_order(order, invoiced_cents=0, invoice_count=1)
    assert classify_order(order, invoiced_cents=1, invoice_count=1) == [(BILLING, 1, "Confirmed")]


def test_top_three_diagnoses_have_exact_amounts_and_invoice_times(tmp_path):
    report = read_report(db_path=tmp_path / "money.db")
    amounts = [cents for _, cents in report.ranked_fixes()]
    assert amounts == [145000, 131900, 121700, 67600]
    assert sum(amounts) == report.totals["total_cents"]
    top = report.totals["top_fixes"].to_dict("records")
    assert [(r["order_id"], r["attributed_impact_cents"]) for r in top] == [
        ("ORD-0004", 35600), ("ORD-0051", 34700), ("ORD-0002", 29600),
    ]
    for row in top:
        oid = row["order_id"]
        observed, cause, action = diagnosis(row)
        assert oid in observed and "may" in cause and action
        for bill in report.invoices[oid]:
            assert bill["invoice_id"] in observed and bill["invoice_date"] + " UTC" in observed
            assert f"${bill['amount_cents']/100:.2f}" in observed
    assert "$82.00" in diagnosis(top[0])[0]
    assert "2026-12-26 12:00:00 UTC" in diagnosis(top[1])[0]
    assert "No valid carrier scan" in diagnosis(top[1])[0]


def test_all_evidence_and_draft_tokens_match_sqlite(tmp_path):
    db = tmp_path / "grounding.db"
    report = read_report(db_path=db)
    totals = {"Carrier dispute notice": 0, "Customer shipment update": 0}

    def tokens(text):
        return (set(re.findall(r"(?:ORD|UNKNOWN|EVT|INV|Customer)-[A-Z0-9-]+", text)),
                re.findall(r"\$\d+\.\d\d", text),
                re.findall(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", text))

    def usd(cents):
        return "$" + format(cents / 100, ".2f")

    with closing(connect(db)) as con:
        for row in report.findings.to_dict("records"):
            oid = row["order_id"]
            drafts = email_drafts(row)
            assert drafts == email_drafts(row)
            observed = diagnosis(row)[0]
            order = con.execute("SELECT * FROM orders WHERE order_id=?", (oid,)).fetchone()
            if not order:
                assert not drafts
                raw = json.loads(con.execute(
                    "SELECT raw_payload FROM orphan_evidence WHERE source=? AND record_id=?",
                    (row["evidence_source"], row["record_id"]),
                ).fetchone()[0])
                assert raw["order_id"] == oid and tokens(observed)[0] == {oid, row["record_id"]}
                if "amount" in raw:
                    assert tokens(observed)[1] == ["$" + raw["amount"]]
                else:
                    assert tokens(observed)[2] == [raw["timestamp"].replace("T", " ")]
                continue
            bills = con.execute("SELECT * FROM invoices WHERE order_id=? ORDER BY invoice_date, invoice_id",
                                (oid,)).fetchall()
            latest = con.execute("""SELECT * FROM tracking_events WHERE order_id=?
                                    ORDER BY event_at DESC,event_id DESC LIMIT 1""", (oid,)).fetchone()
            ids = {oid} | {i["invoice_id"] for i in bills}
            bill_total = sum(i["amount_cents"] for i in bills)
            rate = order["contracted_rate_cents"]
            cancelled = order["order_status"] == "Cancelled"
            dates = [latest["event_at"]] if latest else []
            amounts = [usd(rate), usd(bill_total)]
            if row["exception_type"] == BILLING:
                dates.extend(i["invoice_date"] for i in bills)
                amounts.extend(usd(i["amount_cents"]) for i in bills)
                if len(bills) > 1 and bills[0]["amount_cents"] > rate:
                    amounts.append(usd(bills[0]["amount_cents"] - rate))
                notice = drafts["Carrier dispute notice"]
                assert order["carrier"] + " team" in notice
                dispute = bill_total if cancelled else bill_total - rate
                assert tokens(notice) == (ids, [usd(rate), usd(bill_total), usd(dispute)], [])
            if row["exception_type"] == SLA:
                dates.append(order["promised_date"])
            assert tokens(observed) == (ids, amounts, dates)
            if not cancelled:
                update = drafts["Customer shipment update"]
                assert tokens(update) == ({oid, order["customer_name"]}, [], [latest["event_at"]])
                assert latest["status"] in update
                late = latest["status"] == "Delivered" and latest["event_at"] > order["promised_date"]
                assert ("late delivery" in update) == late
            else:
                assert "Customer shipment update" not in drafts
            for name, draft in drafts.items():
                assert draft.startswith("Subject: ")
                totals[name] += 1
    assert totals == {"Carrier dispute notice": 22, "Customer shipment update": 46}
