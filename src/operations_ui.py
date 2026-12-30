"""Interactive controls shared by the existing investigator and data health pages."""
import json
import sqlite3

import streamlit as st

from . import replay, workflow
from .database import payload_hash
from .report import SOURCES
from .simulation import Simulation
from .ui import heading, invalidate_report, panel


def _notice(key):
    message = st.session_state.pop(key, None)
    if message:
        level, text = message
        if level == "success":
            st.success(text)
        else:
            st.error(text)


def workflow_panel(row):
    entries = workflow.history(row)
    status = workflow.current_status(row, entries)
    revision = entries[0]["entry_id"] if entries else 0
    evidence = workflow.version(row)
    key = f"decision-{evidence}-{revision}"
    actions = workflow.available_actions(row, status)
    icons = {workflow.APPROVE: "verified", workflow.RESOLVE: "task_alt", workflow.ESCALATE: "flag"}
    with panel("workflow", gap="small"):
        heading("Exception workflow", status)
        st.caption("Approval records an internal decision. Resolution closes the review. "
                   "Neither sends an email, posts a credit or reduces exposure.")
        _notice(f"notice-{evidence}")
        if entries and status == "Open":
            st.warning("The evidence changed since the last decision. Review this case again.")
        if actions:
            with st.form(key, border=False, enter_to_submit=False):
                operator = st.text_input("Operator name", key="decision-operator", max_chars=80,
                                         placeholder="Your name", width=320)
                with st.container(horizontal=True, gap="small"):
                    for action in actions:
                        if st.form_submit_button(action, icon=f":material/{icons[action]}:",
                                                 key=f"{key}-{icons[action]}"):
                            try:
                                saved = workflow.transition(row, action, operator, revision)
                            except ValueError as exc:
                                st.error(str(exc))
                            except sqlite3.Error:
                                st.error("Could not save the decision. Refresh and check the audit log.")
                            else:
                                st.session_state[f"notice-{evidence}"] = ("success", f"Decision saved · {saved}")
                                st.rerun()
        with st.expander(f"Audit log · {len(entries)} decisions", icon=":material/history:"):
            if entries:
                st.dataframe([{
                    "Time (UTC)": item["occurred_at"], "Operator": item["operator"],
                    "Action": item["action"], "Previous status": item["previous_status"],
                    "New status": item["new_status"],
                    "Evidence": "Current" if item["evidence_version"] == evidence else "Earlier",
                } for item in entries], hide_index=True,
                    alt="Decisions on this exception, most recent first")
            else:
                st.caption("No decisions recorded.")


def simulation_panel():
    with panel("simulation", gap="small"):
        sim = st.session_state.get("simulation")
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            with st.container(width="stretch", gap=None):
                heading("Dirty feed simulation", "Isolated session")
                st.caption("Test the same ingestion rules in a disposable database. Dashboard totals stay unchanged.")
            if st.button("Simulate dirty feed", key="simulate", icon=":material/science:"):
                try:
                    sim = sim or Simulation()
                    sim.run()
                    st.session_state.simulation = sim
                except (OSError, sqlite3.Error):
                    st.error("Could not run the simulation. Check temporary storage and try again.")
                    return
            if sim and st.button("Reset simulation", key="reset-simulation", icon=":material/restart_alt:"):
                sim.reset()
                del st.session_state.simulation
                st.session_state.pop("sandbox-preview", None)
                st.rerun()
        if not sim:
            return
        rows, orphans = sim.snapshot()
        heading(f"Simulation batch {sim.number}", f"{orphans} unmatched in this session")
        st.caption("The ERP export renamed promised_date to delivery_due. The carrier and invoice feeds "
                   "each contain a repeat and a malformed record. Valid records await an ERP match.")
        st.dataframe([{
            "Last batch": SOURCES[source], "Raw": counts["raw"], "Accepted": counts["accepted"],
            "Duplicates": counts["duplicate"], "Quarantined": counts["quarantined"],
        } for source, counts in sim.counts.items()], hide_index=True,
            alt="Validation and deduplication results for the last simulated batch")
        st.dataframe([{"Simulated ID": r["record_id"], "Failure": r["reason"],
                       "Status": "Replayed" if r["replayed"] else "Quarantined"} for r in rows],
                     hide_index=True, alt="Rejected simulation records and reasons")
        with st.expander("Correct a simulated record", icon=":material/edit_note:"):
            st.caption("For an ERP row, map delivery_due to promised_date, then validate and replay the correction.")
            correction_editor(rows, sim.db_path)


def correction_editor(records, db_path=None):
    """Session preview is bound to this exact proposal. SQLite revalidates before every insert."""
    if not records:
        return
    simulated = db_path is not None
    scope = "sandbox" if simulated else "main"
    records = sorted(records, key=replay.identity)
    by_id = {payload_hash(json.dumps(replay.identity(r))): r for r in records}

    def label(key):
        item = by_id[key]
        return f"{item['record_id']} · {SOURCES[item['source']]} · {item['payload_hash'][:8]}"

    selected = st.selectbox("Rejected record", list(by_id), format_func=label, key=f"{scope}-rejection")
    record = by_id[selected]
    target = payload_hash(json.dumps([selected, str(db_path)]))
    message_key = f"replay-notice-{scope}"
    _notice(message_key)
    st.text(record["reason"])
    try:
        payload = json.loads(record["raw_payload"])
        original = json.dumps(payload, indent=2, ensure_ascii=False)
    except ValueError:
        payload = None
        original = record["raw_payload"]
    with st.expander("Original rejected payload", icon=":material/code:"):
        st.code(original, language="json", wrap_lines=True)
    if record["replayed"]:
        st.success("Replayed · The original rejection is retained. Further replay is blocked.")
    else:
        st.caption("Edit one JSON object. Keep existing record and order IDs. Use UTC timestamps and USD.")
        operator = st.text_input("Operator name", key=f"{scope}-operator", max_chars=80, width=320)
        proposal_key = f"proposal-{target}"
        draft = st.session_state.setdefault(proposal_key, original if len(original) <= replay.MAX_LENGTH else "")
        if (simulated and record["source"] == "orders" and draft == original
                and isinstance(payload, dict) and "delivery_due" in payload and "promised_date" not in payload):
            if st.button("Map delivery_due to promised_date", key=f"map-{target}"):
                payload["promised_date"] = payload.pop("delivery_due")
                st.session_state[proposal_key] = json.dumps(payload, indent=2, ensure_ascii=False)
        text = st.text_area("Corrected JSON", key=proposal_key, height=220, max_chars=replay.MAX_LENGTH)
        preview_key = f"{scope}-preview"
        proposal = (target, operator, text)
        valid = st.session_state.get(preview_key) == proposal
        if valid:
            if simulated:
                st.info("Validation passed. Replay affects only the simulation.")
            else:
                st.warning("Validation passed. Replay adds evidence to the dashboard database and may "
                           "change financial results. Review the corrected values before continuing.")
        with st.container(horizontal=True, gap="small"):
            validate = st.button("Validate correction", icon=":material/fact_check:",
                                 key=f"validate-{target}", disabled=valid)
            commit = st.button("Replay correction", icon=":material/replay:", type="primary",
                               key=f"replay-{target}", disabled=not valid)
        if validate or (commit and valid):
            st.session_state.pop(preview_key, None)
            try:
                result = replay.correct(record, text, operator, commit=commit, db_path=db_path)
            except ValueError as exc:
                st.error(str(exc))
            except sqlite3.Error:
                st.error("The database could not save the correction. Check the history and retry.")
            else:
                if result.outcome == "Validated":
                    st.session_state[preview_key] = proposal
                    st.rerun()
                elif result.outcome in {"Replayed", "Already replayed"}:
                    if not simulated:
                        invalidate_report()
                    st.session_state[message_key] = ("success", result.outcome + " · " + result.detail)
                    st.rerun()
                else:
                    st.error("Validation failed. No record was inserted.")
                    st.text(result.detail)
    events = replay.attempts(record, db_path)
    with st.expander(f"Correction history · {len(events)} attempts", icon=":material/history:"):
        if not events:
            st.caption("No attempts recorded.")
        for event in events:
            st.text(f"{event['occurred_at']} · {event['operator']} · {event['outcome']}")
            st.text(event["detail"])
            st.code(event["correction"], language="json", wrap_lines=True)
