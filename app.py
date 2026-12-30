"""SwiftShip entry point. Streamlit owns routing, history and active page state."""
import streamlit as st

from src.ui import header, load_report, sidebar, styles

st.set_page_config(layout="wide", page_icon=":material/local_shipping:")
sections = {
    "Workspace": [
        ("overview", "Executive overview", "space_dashboard", "Financial exposure and operational risks across all shipments."),
        ("investigator", "Exception investigator", "manage_search", "Trace each exception to its order, carrier scans and invoices."),
        ("timeline", "Shipment timeline", "route", "Compare carrier milestones with the promised delivery window."),
    ],
    "Assurance": [
        ("recovery", "Revenue recovery", "account_balance_wallet", "Prioritize billing disputes and review estimated exposure."),
        ("health", "Data health & quarantine", "database", "Monitor source quality and inspect records that need attention."),
    ],
}
pages = {}
descriptions = {}
for group, entries in sections.items():
    pages[group] = []
    for slug, title, icon, description in entries:
        pages[group].append(st.Page(
            f"app_pages/{slug}.py", title=title, icon=f":material/{icon}:",
            default=slug == "overview", help=description,
        ))
        descriptions[title] = description

page = st.navigation(pages, position="hidden")
st.set_page_config(page_title=f"{page.title} · SwiftShip")
styles()
header(page.title, descriptions[page.title])
report = load_report()
sidebar(pages, page, report)
page.run()
