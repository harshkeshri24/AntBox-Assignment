"""Feed reconciliation, evidence, corrections and disposable simulation."""
import json

import streamlit as st

from src.operations_ui import correction_editor, simulation_panel
from src.report import SOURCES
from src.ui import badge, esc, heading, load_report, metrics, money, panel

report = load_report()
feeds = report.feeds
raw = int(feeds.Raw.sum())
valid = int(feeds.Accepted.sum())
invalid = len(report.quarantine)
duplicates = int(feeds.Duplicates.sum())
metrics([
    ("Raw records", f"{raw:,}", f"{len(feeds)} source feeds", "data", "blue"),
    ("Accepted", f"{valid:,}", f"Includes {len(report.orphans)} orphans", "check", "green"),
    ("Exact duplicates", f"{duplicates:,}", "Excluded from reconciliation", "copy", "amber"),
    ("Quarantined", f"{invalid:,}", f"{invalid/raw:.2%} of input" if raw else "No input", "alert", "red"),
])

with panel("sources"):
    heading("Source reconciliation", f"{int(feeds.Matched.sum())} matched records")
    names = ["Source", "Raw", "Accepted", "Duplicates", "Orphans", "Quarantined"]
    body = []
    for source in feeds.to_dict("records"):
        cells = "".join(f'<td data-label="{field}">{source[field]}</td>' for field in names[1:])
        body.append(f'<tr><th scope="row">{esc(source["Source"])}</th>{cells}</tr>')
    labels = "".join(f'<th scope="col">{name}</th>' for name in names)
    st.html(f'<div class="ss-fit"><table class="ss-sources"><thead><tr>{labels}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')
    if raw == valid + duplicates + invalid:
        st.html(f'<div class="ss-muted">{badge("Counts balanced", "green")} &nbsp;'
                ' Accepted records include orphans. Exact repeats are excluded from accepted totals.</div>')
    else:
        st.warning("The source files and stored totals differ. Check the current batch and database.")

simulation_panel()

failures, unmatched = st.columns(2)
with failures, panel("quarantine", height="stretch"):
    heading("Validation failures", f"{invalid} quarantined")
    for record in report.quarantine:
        st.html(f'<div class="ss-error"><div class="ss-line"><b>{esc(record["record_id"])}</b>'
                f'{badge(SOURCES[record["source"]], "red")}</div>{esc(record["reason"])}</div>')
        with st.expander(f'Raw payload · {record["record_id"]}', icon=":material/code:"):
            try:
                payload = json.loads(record["raw_payload"])
            except ValueError:
                payload = record["raw_payload"]
            if isinstance(payload, (dict, list)):
                st.json(payload)
            else:
                st.code(record["raw_payload"], language="json", wrap_lines=True)
    if not report.quarantine:
        st.success("No unresolved validation failures.")

with unmatched, panel("orphans", height="stretch"):
    heading("Orphan evidence", f"{len(report.orphans)} records")
    held = report.unmatched_invoice_cents
    if held:
        st.caption(f"Unmatched invoices · {money(held, compact=True)} unverified, on hold until an ERP match. "
                   "Excluded from total exposure.")
    elif report.orphans:
        st.caption("These records have no ERP match and are excluded from total exposure.")
    if report.orphans:
        index = st.selectbox("Unmatched order and source record", range(len(report.orphans)),
                             format_func=lambda i: report.orphans[i]["order_id"] + " · " + report.orphans[i]["record_id"],
                             key="orphan")
        selected = report.orphans[index]
        st.json(json.loads(selected["raw_payload"]))
    else:
        st.success("All valid records have ERP matches.")

if report.quarantine or report.replayed:
    with panel("corrections", gap="small"):
        heading("Correct and replay", f"{invalid} pending · {len(report.replayed)} replayed")
        st.caption("Dashboard database · Browse pending and replayed records. "
                   "Original source files are preserved.")
        correction_editor(report.quarantine + report.replayed)
