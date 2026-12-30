"""Review non-overlapping exposure and the rules behind each amount."""
import streamlit as st

from src.config import BILLING_TOLERANCE_CENTS, SLA_PENALTY_RATES, STALL_HOURS, STALLED_EXPOSURE_CENTS
from src.report import BILLING, SLA, STALL
from src.ui import heading, load_report, metrics, money, panel, queue

report = load_report()
cases = report.findings
positive = cases[cases.attributed_impact_cents > 0]
billing = report.attributed(BILLING)
estimated = report.attributed(SLA) + report.attributed(STALL)
metrics([
    ("Total at risk", money(report.totals["total_cents"]), "One exposure per order", "wallet", "hero"),
    ("Confirmed billing", money(billing), "Review for carrier disputes", "bill", "blue"),
    ("Estimated exposure", money(estimated), "SLA and shipment risk", "clock", "amber"),
])
st.caption("Amounts show potential exposure. The source feeds do not record credits or recovered funds.")
held = report.unmatched_invoice_cents
if held:
    st.caption(f"Outside the total · {money(held, compact=True)} unverified, on hold until the invoices match ERP orders.")

work, policy = st.columns([1.85, 1])
with work, panel("queue", gap=None):
    heading("Recovery opportunities", "Highest exposure first")
    st.space("small")
    view = st.segmented_control("Exposure type", ["All", "Confirmed", "Estimated"], default="All",
                                required=True, label_visibility="collapsed", key="recovery-type")
    subset = positive if view == "All" else positive[positive.certainty == view]
    if subset.empty:
        st.info("No attributed orders in this category.")
    else:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.caption(f"{len(subset)} orders · {money(subset.attributed_impact_cents.sum())}")
            groups = list(range(0, len(subset), 6))
            start = st.selectbox("Show orders", groups, width=134, label_visibility="collapsed",
                                 format_func=lambda i: f"{i+1}–{min(i+6,len(subset))} of {len(subset)}",
                                 key=f"recovery-page-{view}")
        queue(subset.iloc[start:start+6], detailed=True, start=start+1)

with policy:
    with panel("calculation"):
        heading("Exposure calculation")
        amounts = []
        for kind, label in [(BILLING, "Billing"), (SLA, "SLA"), (STALL, "Stalls")]:
            bucket = cases[cases.exception_type == kind]
            gross = int(bucket.impact_cents.sum())
            net = report.attributed(kind)
            amounts.append(f'<div class="ss-formula"><div class="ss-line"><b>{label}</b>'
                           f'<b>{money(net)}</b></div><small>{money(gross)} before overlap'
                           f' · {money(gross-net)} excluded</small></div>')
        st.html("".join(amounts))
        st.caption("Billing takes priority, followed by SLA and then stalls. Unmatched records and conflicts carry no attributed amount.")
    with panel("next"):
        heading("Top fixes by exposure")
        priorities = report.ranked_fixes()[:3]
        for rank, (action, amount) in enumerate(priorities, start=1):
            st.text(f"{rank}. {action} · {money(amount, compact=True)}")
        if not priorities:
            st.caption("No positive exposure to rank.")

with st.expander("Rate assumptions and billing rules", icon=":material/calculate:"):
    st.html(f"""<div class="ss-analysis">
      <div><b>Billing</b>Single charges must exceed the contract by more than {money(BILLING_TOLERANCE_CENTS)}.
      Each ID counts once. Multiple distinct invoices trigger review for any positive excess over one contract.
      Cancelled orders use the full billed amount. For repeat charges, the first invoice's excess over
      contract counts as a rate difference. Only the remaining excess counts toward the second-charge check.</div>
      <div><b>Delivery SLA</b>Late deliveries and overdue active orders use
      {money(SLA_PENALTY_RATES['Enterprise'])} for Enterprise and
      {money(SLA_PENALTY_RATES['Standard'])} for Standard. Cancellations and disputed delivery histories are excluded from the SLA rate.</div>
      <div><b>Stalled shipments</b>In-transit orders with no scan for more than {STALL_HOURS} hours
      carry a {money(STALLED_EXPOSURE_CENTS)} estimate before overlap.</div>
      <div><b>Conflicting scans</b>We withhold SLA and stall estimates and customer updates
      until delivery is verified. Independent billing discrepancies remain eligible.</div>
    </div>""")
