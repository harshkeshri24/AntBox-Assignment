"""Shared, display-only components. Interactive controls are Streamlit widgets."""
from base64 import b64encode
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

from . import database
from .config import AS_OF
from .ingestion import DATA, FILES
from .report import read_report

INVESTIGATOR = "app_pages/investigator.py"
TIMELINE = "app_pages/timeline.py"
RECOVERY = "app_pages/recovery.py"
CSS = Path(__file__).with_name("style.css")


@st.cache_data(max_entries=1, show_spinner=False)
def _snapshot(stamps):
    """Cache one dashboard snapshot, including the active and archived rejections."""
    return read_report()


def invalidate_report():
    """After a confirmed replay, refresh even on filesystems with coarse timestamps."""
    _snapshot.clear()


def load_report():
    db = database.DB_PATH
    sources = [DATA / name for name in FILES.values()]
    return _snapshot(tuple((str(f), f.stat().st_mtime_ns) for f in [*sources, db] if f.exists()))


def esc(value):
    return escape(str(value), quote=True)


def money(cents, *, compact=False):
    if pd.isna(cents):
        return "—"
    if compact and cents % 100 == 0:
        return f"${cents/100:,.0f}"
    return f"${cents/100:,.2f}"


def stamp(value):
    return pd.Timestamp(value).strftime("%d %b %Y · %H:%M") if value else "No valid scan"


def status_name(status):
    return {"PickedUp": "Picked up", "InTransit": "In transit",
            "OutForDelivery": "Out for delivery"}.get(status, status)


def color(token):
    return st.get_option("theme." + token + "Color")


def styles():
    tokens = {
        "navy": "text", "blue": "primary", "muted": "gray", "line": "border",
        "paper": "secondaryBackground", "bg": "background", "red": "red",
        "amber": "orange", "green": "green",
    }
    values = "".join(f"--ss-{key}:{color(value)};" for key, value in tokens.items())
    st.html("<style>:root{" + values + "}" + CSS.read_text(encoding="utf-8") + "</style>")


# Small, local stroke icons. Names and vector geometry are application constants.
PATHS = {
    "wallet": "M20 8H5a2 2 0 0 1 0-4h13v4M3 6v12a2 2 0 0 0 2 2h15V8m0 4h-5v4h5",
    "bill": "M5 21V3l3 2 4-2 4 2 3-2v18l-3-2-4 2-4-2zM9 9h6m-6 5h4",
    "clock": "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M12 7v5l3 2",
    "alert": "M10.3 4a2 2 0 0 1 3.4 0l8.1 14a2 2 0 0 1-1.7 3H3.9a2 2 0 0 1-1.7-3zM12 9v4m0 4h.01",
    "date": "M4 5h16v16H4zM8 3v4m8-4v4M4 10h16m-12 4h.1m4 0h.1m4 0h.1M8 17h.1m4 0h.1",
    "demo": "M9 3h6m-5 0v7L4 19q-1 2 2 2h12q3 0 2-2l-6-9V3M8 14h8",
    "truck": "M3 17H2V5h12v12H8m6-9h4l4 5v4h-2m-4 0h-2M8 17.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0m12 0a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
    "copy": "M8 8h13v13H8zM4 16H3V3h13v1",
    "unlink": "M8 5H5V2m14 14v3h3M10 14l4-4M8 10l-4 4a4 4 0 0 0 6 6l4-4M10 8l4-4a4 4 0 0 1 6 6l-4 4",
    "box": "M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5",
    "check": "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M8 12l3 3 5-6",
    "data": "M3 6a9 3 0 1 0 18 0 9 3 0 1 0-18 0v12a9 3 0 1 0 18 0V6M3 12a9 3 0 1 0 18 0",
    "pin": "M20 10q0 5-8 12-8-7-8-12A8 8 0 0 1 20 10ZM15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
    "pause": "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M10 9v6m4-6v6",
    "shield": "M12 2l8 3v6q0 7-8 11-8-4-8-11V5zM8.5 12l2.5 2.5 5-5",
}


def svg_url(svg):
    """Encode only the static, locally authored vector assets."""
    return "data:image/svg+xml;base64," + b64encode(svg.encode()).decode()


def icon(name, size=18):
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
           'fill="none" stroke="black" stroke-width="1.8" stroke-linecap="round" '
           f'stroke-linejoin="round"><path d="{PATHS[name]}"/></svg>')
    return (f'<span class="ss-icon" aria-hidden="true" style="width:{size}px;height:{size}px;'
            f'mask:url({svg_url(svg)}) center / contain no-repeat"></span>')


def badge(text, tone="blue"):
    return f'<span class="ss-badge ss-{tone}">{esc(text)}</span>'


def sidebar(pages, current, report):
    with st.sidebar, st.container(key="ss-sidebar", gap=None):
        mark = svg_url("""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 42 42">
            <rect width="42" height="42" rx="11" fill="#2563EB"/>
            <path fill="white" d="M6 14 22 6l14 7-15 8z"/>
            <path fill="#93C5FD" d="M22 24l14-8v12l-14 8z"/>
            <path fill="white" d="M6 18l13 6v12l-9-5v-4l6 3v-3L4 21z"/>
          </svg>""")
        st.html(f"""
        <div class="ss-brand">
          <div><img width="40" height="40" alt="" src="{mark}">SwiftShip</div>
          <div class="ss-tagline">Revenue Intelligence &amp;<br>Logistics Assurance</div>
        </div>""")
        for group, links in pages.items():
            st.html(f'<div class="ss-group">{esc(group)}</div>')
            for link in links:
                state = "active" if link.url_path == current.url_path else "idle"
                with st.container(key=f"ss-nav-{state}-{link.url_path or 'home'}"):
                    st.page_link(link, width="stretch")
    st.sidebar.html(f"""
    <div class="ss-footer">
      <div>{icon("shield")} Reconciliation complete</div>
      <span>{len(report.orders)} orders &nbsp;·&nbsp; {len(report.feeds)} sources &nbsp;·&nbsp; USD</span>
    </div>""")


def header(title, description):
    st.html(f"""
    <div class="ss-header">
      <div><h1>{esc(title)}</h1><div>{esc(description)}</div></div>
      <div class="ss-meta">
        <span>{icon('demo', 15)} Synthetic demo</span>
        <span>{icon('date', 16)} {AS_OF:%d %b %Y} · {AS_OF:%H:%M} UTC</span>
      </div>
    </div>""")


def metrics(items):
    cards = []
    for label, value, hint, symbol, tone in items:
        cards.append(f"""
        <div class="ss-kpi ss-{tone}">
          <div class="ss-kpi-label"><span class="ss-symbol">{icon(symbol)}</span>{esc(label)}</div>
          <strong>{esc(value)}</strong><div class="ss-hint">{esc(hint)}</div>
        </div>""")
    st.html(f'<div class="ss-fit"><div class="ss-metrics ss-n{len(cards)}">{"".join(cards)}</div></div>')


def panel(key, **options):
    return st.container(key=f"ss-panel-{key}", **options)


def heading(title, hint=""):
    note = f'<span>{esc(hint)}</span>' if hint else ""
    st.html(f'<div class="ss-heading"><h2>{esc(title)}</h2>{note}</div>')


def facts(title, symbol, pairs):
    lines = "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in pairs)
    return (f'<section class="ss-facts"><h3>{icon(symbol)}{esc(title)}</h3>'
            f'<dl>{lines}</dl></section>')


def open_case(index):
    st.session_state.focus_case = index
    st.switch_page(INVESTIGATOR)


def queue(rows, *, detailed=False, start=1):
    for rank, (index, row) in enumerate(rows.iterrows(), start):
        with st.container(horizontal=True, wrap=False, vertical_alignment="center",
                          gap="xsmall", key=f"ss-queue-{index}"):
            sub = row["certainty"] if detailed else row["exception_type"]
            st.html(f"""
            <div class="ss-fit"><div class="ss-order">
              <span class="ss-rank">{rank:02d}</span>
              <div><b>{esc(row['order_id'])}</b><small>{esc(row['carrier'])}</small></div>
              <div class="ss-issue">{esc(row['issue'])}<small>{esc(sub)}</small></div>
              <b>{money(row['attributed_impact_cents'])}</b>
            </div></div>""")
            if st.button("Investigate", key=f"case-{index}", icon=":material/arrow_forward:",
                         icon_position="right", size="medium",
                         help=f"Investigate {row['order_id']} · {row['issue']}"):
                open_case(index)
