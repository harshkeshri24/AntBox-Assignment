"""Financial overview and direct routes to the most material cases."""
import plotly.graph_objects as go
import streamlit as st

from src.report import BILLING, SLA, STALL
from src.ui import RECOVERY, color, esc, heading, icon, load_report, metrics, money, panel, queue

report = load_report()
total = report.totals["total_cents"]
positive = report.findings[report.findings.attributed_impact_cents > 0]
breaches = report.count(SLA)
sla_count = int(positive.exception_type.eq(SLA).sum())
metrics([
    ("Total attributed exposure", money(total), f"{len(positive)} orders at risk", "wallet", "hero"),
    ("Confirmed discrepancies", money(report.attributed(BILLING)),
     f"{report.count(BILLING)} billing exceptions", "bill", "blue"),
    ("Estimated SLA exposure", money(report.attributed(SLA)),
     f"{sla_count} breaches after overlap", "clock", "amber"),
    ("SLA breach rate", f"{breaches/report.eligible:.1%}" if report.eligible else "—",
     f"{breaches} of {report.eligible} eligible orders", "alert", "red"),
])

if report.findings.tracking_conflict.any():
    st.caption("Disputed deliveries are excluded from the SLA rate and delay estimates pending verification.")

chart_config = {"displayModeBar": False, "scrollZoom": False, "displaylogo": False}
chart_font = dict(family=st.get_option("theme.font"), color=color("text"), size=13)
chart_height = 206
mix, carriers = st.columns([1, 1.12])
with mix, panel("mix", height="stretch"):
    heading("Exposure breakdown", "By exception")
    buckets = [
        (name, report.attributed(kind), color(tone))
        for kind, name, tone in [(BILLING, "Billing overcharges", "primary"),
                                 (SLA, "SLA breaches", "orange"), (STALL, "Stalled shipments", "gray")]
        if report.attributed(kind)
    ]
    if total:
        pie = go.Figure(go.Pie(
            labels=[b[0] for b in buckets], values=[b[1]/100 for b in buckets],
            marker=dict(colors=[b[2] for b in buckets], line=dict(color=color("secondaryBackground"), width=3)),
            sort=False, direction="clockwise", hole=.72, textinfo="none",
            hovertemplate="%{label}<br>$%{value:,.2f} · %{percent:.1%}<extra></extra>",
        ))
        pie.update_layout(
            template="none", height=chart_height, margin=dict(t=9, b=9, l=2, r=2),
            showlegend=False, font=chart_font, paper_bgcolor="rgba(0,0,0,0)",
            annotations=[
                dict(text="<b>" + money(total, compact=True) + "</b>", x=.5, y=.54,
                     showarrow=False, font=dict(size=21), xanchor="center", yanchor="middle"),
                dict(text="At risk", x=.5, y=.40, showarrow=False, xanchor="center", yanchor="middle",
                     font=dict(size=12, color=color("gray"))),
            ],
        )
        with st.container(horizontal=True, vertical_alignment="center"):
            with st.container(width="stretch"):
                st.plotly_chart(pie, theme=None, config=chart_config,
                                alt=f"{money(total)} at risk. " + ", ".join(f"{k} {money(v)}" for k,v,_ in buckets))
            legend = "".join(
                f'<div class="ss-legend-item"><i style="background:{tone}"></i>{name}'
                f'<div class="ss-line"><strong>{money(amount, compact=True)}</strong>'
                f'<span>{amount / total:.1%}</span></div></div>'
                for name, amount, tone in buckets
            )
            st.html(f'<div class="ss-legend">{legend}</div>')
    else:
        st.info("No financial exposure was attributed.")

with carriers, panel("carriers", height="stretch"):
    heading("Exposure by carrier", "USD")
    ranked = sorted(report.totals["by_carrier"].items(), key=lambda pair: -pair[1])
    if ranked and total:
        labels = [esc(c) for c, _ in ranked]
        amounts = [value / 100 for _, value in ranked]
        peak = max(amounts)
        bars = go.Figure()
        bars.add_bar(x=[peak] * len(labels), y=labels, orientation="h", marker_color="#eff4fc",
                     width=.38, hoverinfo="skip")
        bars.add_bar(x=amounts, y=labels, orientation="h", marker_color=color("primary"),
                     width=.38, hovertemplate="%{y} · $%{x:,.2f}<extra></extra>")
        bars.update_layout(
            template="none", height=chart_height, margin=dict(t=2, b=2, l=78, r=65),
            showlegend=False, barmode="overlay", barcornerradius=6,
            font=chart_font, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
            xaxis=dict(visible=False, range=[0, peak], fixedrange=True),
            yaxis=dict(visible=False, autorange="reversed", fixedrange=True),
        )
        for label, (_, amount) in zip(labels, ranked):
            bars.add_annotation(x=0, xref="paper", y=label, text=label,
                                xanchor="left", xshift=-77, showarrow=False)
            bars.add_annotation(x=1, xref="paper", y=label, text=f"<b>{money(amount, compact=True)}</b>",
                                xanchor="right", xshift=63, showarrow=False)
        st.plotly_chart(bars, theme=None, config=chart_config,
                        alt="Attributed exposure by carrier. " + ", ".join(f"{c} {money(v)}" for c,v in ranked))
    else:
        st.info("No carrier exposure was attributed.")

actions, risks = st.columns([1.92, 1])
with actions, panel("queue", gap=None, height="stretch"):
    with st.container(horizontal=True, vertical_alignment="center", key="ss-all"):
        heading("Priority action queue")
        st.page_link(RECOVERY, label="View all", icon=":material/arrow_forward:", icon_position="right")
    st.space("xsmall")
    if positive.empty:
        st.caption("No orders have positive attributed exposure.")
    queue(positive.head(3))

with risks, panel("risks", gap=None, height="stretch"):
    heading("Operational risk")
    signals = [
        ("Stalled shipments", report.count(STALL), "pause", "amber"),
        ("Orphan records", len(report.orphans), "unlink", "blue"),
        ("Quarantined records", len(report.quarantine), "alert", "red"),
        ("Duplicates excluded", report.feeds.Duplicates.sum(), "copy", "gray"),
    ]
    lines = "".join(
        f'<div class="ss-line ss-{tone}"><span class="ss-symbol">{icon(symbol, 17)}</span>'
        f'{title}<b>{count}</b></div>' for title, count, symbol, tone in signals
    )
    st.html(f'<div class="ss-risk">{lines}</div>')
