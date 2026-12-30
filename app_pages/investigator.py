"""Filter the case list, then inspect one selected row using its original fields."""
import json

import streamlit as st

from src.diagnosis import diagnosis, email_drafts
from src.operations_ui import workflow_panel
from src.report import export_cases, filter_cases
from src.ui import (TIMELINE, badge, esc, facts, heading, load_report, money, panel,
                    stamp, status_name)

report = load_report()
cases = report.findings
filters = {
    "carrier": "Carriers", "customer_tier": "Tiers",
    "exception_type": "Exceptions", "severity": "Severities",
}
sorts = ["Highest exposure", "Lowest exposure", "Latest update", "Order ID"]
tones = {"Critical": "red", "High": "amber", "Moderate": "blue", "Review": "blue",
         "Informational": "gray"}


def reset_filters():
    for field in filters:
        st.session_state[field] = []
    st.session_state.search = ""
    st.session_state.sort = sorts[0]
    st.session_state.last_results = None


def select_case(index):
    st.session_state.chosen_case = index


def results_table(filtered):
    """The order button selects a case. The other columns reflow on small screens."""
    page_size = 5
    sequence = tuple(filtered.index)
    if st.session_state.get("last_results") != sequence or "case_start" not in st.session_state:
        st.session_state.last_results = sequence
        st.session_state.case_start = 0
        st.session_state.chosen_case = sequence[0]

    with st.container(horizontal=True, vertical_alignment="center", gap="xsmall"):
        st.caption("Choose an order to inspect its evidence.")
        if len(filtered) > page_size:
            st.selectbox(
                "Result range", range(0, len(filtered), page_size), key="case_start",
                format_func=lambda i: f"{i+1}–{min(i+page_size, len(filtered))} of {len(filtered)}",
                width=136, label_visibility="collapsed",
            )
    start = st.session_state.case_start
    batch = filtered.iloc[start:start+page_size]
    if st.session_state.chosen_case not in batch.index:
        select_case(batch.index[0])
    with st.container(key="ss-results", gap=None):
        st.html("""<div class="ss-fit"><div class="ss-th">
          <span>Order ID</span><div class="ss-columns">
          <span>Issue</span><span>Carrier</span><span>Tier</span><span>Severity</span>
          <span>Assessment</span><span>At risk</span></div></div></div>""")
        for index, item in batch.iterrows():
            active = index == st.session_state.chosen_case
            state = "chosen" if active else "normal"
            with st.container(horizontal=True, wrap=False, vertical_alignment="center", gap=None,
                              key=f"ss-record-{state}-{index}"):
                st.button(item.order_id, key=f"select-{index}", width=120, type="tertiary",
                          size="medium", help=f"Inspect {item.order_id} · {item.issue}",
                          on_click=select_case, args=(index,))
                st.html(f"""<div class="ss-fit"><div class="ss-columns">
                  <span>{esc(item.issue)}</span><span>{esc(item.carrier)}</span>
                  <span>{esc(item.customer_tier)}</span>
                  <span>{badge(item.severity, tones[item.severity])}</span>
                  <span>{esc(item.certainty)}</span><span>{money(item.attributed_impact_cents)}</span>
                </div></div>""")
    return filtered.loc[st.session_state.chosen_case].to_dict()


if cases.empty:
    st.success("Reconciliation found no exceptions.")
    st.stop()

focused = st.session_state.pop("focus_case", None)
if focused in cases.index:
    reset_filters()
    st.session_state.search = cases.loc[focused, "order_id"]
    st.session_state.exception_type = [cases.loc[focused, "exception_type"]]

with panel("filters", gap="small"):
    with st.grid(5, min_column_width=148, gap="xsmall"):
        search = st.text_input("Order ID", key="search", placeholder="Find order ID",
                               live=True, icon=":material/search:", label_visibility="collapsed")
        for field, label in filters.items():
            st.multiselect(label, sorted(cases[field].unique()), key=field,
                           placeholder="All " + label.lower(), label_visibility="collapsed", wrap=False)
    with st.container(horizontal=True, vertical_alignment="center", gap="xsmall"):
        result_title = st.empty()
        sort = st.selectbox("Sort by", sorts, key="sort", width=180, label_visibility="collapsed")
        st.button("Reset", icon=":material/restart_alt:", key="reset", on_click=reset_filters, type="tertiary")
        export = st.empty()
    selected = {key: st.session_state[key] for key in filters}
    filtered = filter_cases(cases, search, selected, sort)
    result_title.html(f'<div class="ss-result"><b>{len(filtered)} of {len(cases)} exceptions</b>'
                      f' · {money(filtered.attributed_impact_cents.sum())} at risk</div>')
    if filtered.empty:
        st.info("No matching exceptions. Change the order ID or reset the filters.")
        st.stop()
    export.download_button("Export CSV", export_cases(filtered), file_name="swiftship-exceptions.csv",
                           mime="text/csv", icon=":material/download:", on_click="ignore")
    row = results_table(filtered)

oid = row["order_id"]
erp = report.orders.get(oid)
events = report.events.get(oid, [])
bills = report.invoices.get(oid, [])

with st.container(horizontal=True, vertical_alignment="center"):
    tone = tones[row["severity"]]
    st.html(f'<div class="ss-title"><h2>{esc(oid)} · {esc(row["issue"])}</h2>'
            f'{badge(row["severity"], tone)}{badge(money(row["attributed_impact_cents"]) + " at risk")}</div>')
    if erp and st.button("View timeline", key="view-timeline", icon=":material/route:", size="medium"):
        st.session_state.focus_order = oid
        st.switch_page(TIMELINE)

if row["orphan"]:
    st.info("There is no matching ERP order. Exposure and outbound drafts are withheld pending review.")
    # Co-display evidence sharing this reference without treating it as a verified match.
    related = cases[(cases.order_id == oid) & cases.orphan]
    scans = [(r.record_id, f"{status_name(r.latest_status)} · {stamp(r.latest_event_at)}")
             for r in related.itertuples() if r.evidence_source == "tracking"]
    charges = [(r.record_id, f"{r.carrier} · {money(r.invoiced_cents)}")
               for r in related.itertuples() if r.evidence_source == "invoices"]
    order_card = facts("ERP order", "box", [("Reference", oid), ("Status", "No matching order")])
    tracking_card = facts("Carrier scans", "truck", scans or [("Events", "No matching scans")])
    invoice_card = facts("Invoice ledger", "bill", charges or [("Invoices", "No matching invoices")])
else:
    if row["impact_cents"] and not row["attributed_impact_cents"]:
        winner = cases[(cases.order_id == oid) & (cases.attributed_impact_cents > 0)].iloc[0]
        st.caption(f'The {money(row["impact_cents"])} estimate is excluded. '
                   f'{winner.exception_type} takes priority for this order.')
    order_card = facts("ERP order", "box", [
        ("Customer", erp["customer_name"]), ("Tier", erp["customer_tier"]),
        ("Order status", erp["order_status"]), ("Promised", stamp(erp["promised_date"])),
        ("Contract", money(erp["contracted_rate_cents"])),
    ])
    tracking_card = facts("Carrier scans", "truck", [("Carrier", erp["carrier"])] + [
        (status_name(e["status"]), stamp(e["event_at"])) for e in events
    ] + ([] if events else [("Events", "No valid scans")]))
    invoice_card = facts("Invoice ledger", "bill", [
        (b["invoice_id"], money(b["amount_cents"])) for b in bills
    ] + [("Invoice total", money(row["invoiced_cents"])),
         ("Discrepancy", money(row["impact_cents"]) if row["certainty"] == "Confirmed" else "—")])

st.html(f'<div class="ss-fit"><div class="ss-facts-grid">{order_card}{tracking_card}{invoice_card}</div></div>')
if row["orphan"]:
    st.caption("Original payload for the selected record")
    st.json(json.loads(row["raw_evidence"]))
else:
    with st.expander("Source details · UTC", icon=":material/receipt_long:"):
        for label, records in [
            ("Tracking", [{"Event ID": e["event_id"], "Status": status_name(e["status"]),
                           "Time": e["event_at"]} for e in events]),
            ("Billing", [{"Invoice ID": b["invoice_id"], "Carrier": b["carrier"],
                          "Date": b["invoice_date"], "Amount": money(b["amount_cents"])} for b in bills]),
        ]:
            if records:
                st.dataframe(records, hide_index=True, alt=f"{label} records for {oid}")

with panel("diagnosis"):
    observed, inferred, action = diagnosis(row)
    heading("Diagnosis")
    st.html(f'<div class="ss-analysis"><div><b>Observed evidence</b>{esc(observed)}</div>'
            f'<div><b>Possible cause</b>{esc(inferred)}</div>'
            f'<div><b>Recommended action</b>{esc(action)}</div></div>')

workflow_panel(row)
drafts = email_drafts(row)
if drafts:
    heading("Email drafts", "Review before sending")
    for label, draft in drafts.items():
        with st.expander(label, icon=":material/mail:"):
            st.code(draft, language=None, wrap_lines=True)
