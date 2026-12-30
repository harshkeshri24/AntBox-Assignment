"""Chronological, accepted carrier scans for a single shipment."""
import json

import pandas as pd
import streamlit as st

from src.config import ACTIVE_SCANS, AS_OF, STALL_HOURS
from src.report import CONFLICT, SLA, STALL
from src.ui import badge, esc, facts, heading, icon, load_report, money, panel, stamp, status_name

report = load_report()
order_ids = list(report.orders)
if not order_ids:
    st.info("No ERP orders are available.")
    st.stop()

focus = st.session_state.pop("focus_order", None)
if focus in report.orders:
    st.session_state.shipment = focus
with st.container(horizontal=True, vertical_alignment="center"):
    oid = st.selectbox("Select order", order_ids, key="shipment", width=230, icon=":material/search:",
                       label_visibility="collapsed")
    order = report.orders[oid]
    st.html(f'<div class="ss-title"><h2>{esc(order["customer_name"])}</h2>'
            f'{badge(order["customer_tier"])}{badge(order["carrier"], "gray")}</div>')

events = report.events.get(oid, [])
flags = set(report.findings.loc[report.findings.order_id == oid, "exception_type"])
delivered = [e["event_at"] for e in events if e["status"] == "Delivered"]
actual = delivered[-1] if delivered else None
promised = order["promised_date"]
if CONFLICT in flags:
    outcome = badge("Conflicting scans", "red")
elif order["order_status"] == "Cancelled":
    outcome = badge("Cancelled", "gray")
elif SLA in flags:
    outcome = badge("Delivered late" if actual else "Overdue", "red")
else:
    outcome = badge("On time", "green") if actual else badge("In progress")
if STALL in flags:
    outcome += badge("Stalled", "amber")

left, right = st.columns([1.45, 1])
with left, panel("events"):
    heading("Shipment activity", "UTC")
    milestones = {
        "PickedUp": ("box", "Carrier collected the shipment."),
        "InTransit": ("truck", "Shipment entered the carrier network."),
        "OutForDelivery": ("pin", "Shipment left for final delivery."),
        "Delayed": ("pause", "Carrier reported a delay."),
        "Delivered": ("check", "Carrier recorded delivery."),
    }
    items = []
    for event in events:
        status = event["status"]
        symbol, description = milestones.get(status, ("pin", "Carrier recorded a tracking update."))
        tone = {"Delivered": "green", "Delayed": "amber"}.get(status, "blue")
        if delivered and status in ACTIVE_SCANS and event["event_at"] >= delivered[0]:
            symbol, tone = "alert", "red"
            description = "This scan conflicts with a recorded delivery. Check the proof of delivery."
        if status == "Delivered":
            if CONFLICT not in flags and event["event_at"] > promised:
                tone, description = "amber", "Carrier recorded delivery after the promised time."
        items.append(f"""
        <li class="ss-{tone}">
          <span class="ss-symbol">{icon(symbol)}</span>
          <div><div class="ss-line"><b>{esc(status_name(status))}</b>
            <time>{stamp(event["event_at"])}</time></div>
            <div>{esc(description)}</div><small>{esc(event["event_id"])}</small></div>
        </li>""")
    if items:
        st.html('<ol class="ss-events">' + "".join(items) + "</ol>")
    else:
        st.info("No valid tracking events were recorded for this shipment.")
    for rejected in report.quarantine:
        if rejected["source"] != "tracking":
            continue
        payload = json.loads(rejected["raw_payload"])
        if isinstance(payload, dict) and payload.get("order_id") == oid:
            st.warning(f'{rejected["record_id"]} was excluded. {rejected["reason"]}')

with right:
    with panel("delivery"):
        heading("Delivery window", "UTC")
        st.html(f'<div class="ss-title">{outcome}</div>')
        deadline = pd.Timestamp(promised)
        comparison = [
            ("Promised delivery", stamp(promised)),
            ("Actual delivery", stamp(actual) if actual else "No delivery recorded"),
        ]
        if CONFLICT in flags:
            comparison[-1] = ("Delivery scan · disputed", stamp(actual))
            st.warning("Verify proof of delivery. SLA and stall estimates and customer updates are withheld.")
        elif actual or SLA in flags:
            hours = ((pd.Timestamp(actual) if actual else AS_OF) - deadline).total_seconds()/3600
            comparison.append(("Timing", f"{abs(hours):g} h " +
                               ("early" if hours < 0 else "late" if actual else "overdue")))
        st.html("".join(f'<div class="ss-time"><span>{label}</span><b>{value}</b></div>'
                        for label, value in comparison))
        if STALL in flags:
            st.warning(f"The latest carrier scan is more than {STALL_HOURS} hours old.")
    st.html(facts("Shipment details", "box", [
        ("Order ID", oid), ("Created", stamp(order["order_date"])),
        ("ERP status", order["order_status"]), ("Contract", money(order["contracted_rate_cents"])),
    ]))
