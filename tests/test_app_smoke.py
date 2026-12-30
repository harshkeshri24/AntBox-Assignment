from contextlib import closing
import csv
from io import StringIO
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src import database
from src.ingestion import ingest

from src.report import export_cases, filter_cases, read_report


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "swiftship.db")


def launch():
    app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py"), default_timeout=45).run()
    assert not app.exception
    return app


def test_all_dashboard_pages_render_without_exceptions():
    app = launch()
    assert len(app.sidebar.page_link) == 5
    assert len(app.get("plotly_chart")) == 2
    assert not app.radio
    for page in ("investigator", "timeline", "recovery", "health", "overview"):
        app.switch_page(f"app_pages/{page}.py").run()
        assert not app.exception, f"Streamlit page failed: {page}"
        assert not app.error
        if page in ("recovery", "health"):
            assert any("$750 unverified, on hold" in item.value for item in app.caption)


def test_priority_queue_opens_the_selected_order_and_timeline():
    app = launch()
    app.button[2].click().run()
    assert not app.exception
    assert app.text_input(key="search").value == "ORD-0002"
    assert app.button(key="select-2").label == "ORD-0002"
    assert "ORD-0002" in app.code[0].value
    assert "$592.00" in app.code[0].value
    app.button(key="view-timeline").click().run()
    assert not app.exception
    assert app.selectbox(key="shipment").value == "ORD-0002"


def test_literal_search_reset_and_orphan_selection():
    app = launch().switch_page("app_pages/investigator.py").run()
    app.text_input(key="search").set_value("[").run()
    assert not app.exception and app.info
    app.button(key="reset").click().run()
    app.text_input(key="search").set_value("unknown-001").run()
    assert not app.exception and sum(b.label == "UNKNOWN-001" for b in app.button) == 2
    assert app.json and not app.code
    evidence = " ".join(x.body for x in app.get("html"))
    assert all(label in evidence for label in (
        "ERP order", "No matching order", "Carrier scans", "Invoice ledger",
        "INV-ORPHAN-001", "$150.00", "In transit",
    ))
    first_payload = app.json[0].value
    [b for b in app.button if b.label == "UNKNOWN-001"][1].click().run()
    assert not app.exception and not app.code and app.json[0].value != first_payload
    app.button(key="reset").click().run()
    app.multiselect(key="severity").set_value(["Critical"]).run()
    assert not app.exception
    assert [b.label for b in app.button if b.key.startswith("select-")] == ["ORD-0004", "ORD-0051"]


def test_paging_selection_and_cancelled_invoice():
    app = launch().switch_page("app_pages/investigator.py").run()
    app.selectbox(key="case_start").select(5).run()
    assert "ORD-0003" in app.code[0].value
    app.selectbox(key="case_start").select(0).run()
    app.button(key="select-1").click().run()
    assert not app.exception
    assert len(app.code) == 1
    assert "INV-0051" in app.code[0].value and "$347.00" in app.code[0].value
    app.text_input(key="search").set_value("NO MATCH").run()
    app.button(key="reset").click().run()
    assert not app.exception and app.selectbox(key="case_start").value == 0


def test_csv_includes_all_filtered_rows_with_dollars():
    report = read_report()
    rows = filter_cases(report.findings, "", {"exception_type": ["Billing Overcharge"]},
                        "Highest exposure")
    exported = list(csv.DictReader(StringIO(export_cases(rows).decode("utf-8-sig"))))
    assert len(exported) == 22
    assert exported[0]["Order ID"] == "ORD-0004"
    assert exported[0]["Exposure (USD)"] == "356.00"
    assert exported[0]["Contract (USD)"] == "192.00"
    assert exported[0]["Invoiced (USD)"] == "548.00"



def test_combined_filters_evidence_and_recovery_link():
    app = launch().switch_page("app_pages/investigator.py").run()
    for key, value in (("carrier", "FedEx"), ("customer_tier", "Enterprise"),
                       ("exception_type", "Billing Overcharge"), ("severity", "Critical")):
        app.multiselect(key=key).set_value([value]).run()
    app.selectbox(key="sort").select("Lowest exposure").run()
    assert not app.exception and len(app.get("download_button")) == 1
    assert [b.label for b in app.button if b.key.startswith("select-")] == ["ORD-0004"]
    html = " ".join(h.body for h in app.get("html"))
    assert all(x in html for x in ("ERP order", "Carrier scans", "Invoice ledger", "$82.00", "INV-DUP-004"))
    assert len(app.code) == 2
    assert "$356.00" in app.code[0].value and "Customer-004" in app.code[1].value
    assert "proof of delivery" in app.code[1].value
    app.switch_page("app_pages/recovery.py").run()
    fixes = [line.value for line in app.text if line.value.startswith(("1. ", "2. ", "3. "))]
    assert [line.split(" · ")[-1] for line in fixes] == ["$1,450", "$1,319", "$1,217"]
    app.segmented_control(key="recovery-type").set_value("Estimated").run()
    assert any("13 orders" in x.value and "$1,450" in x.value for x in app.caption)
    app.button[0].click().run()
    assert not app.exception and app.multiselect(key="exception_type").value == ["SLA Breach"]


def test_conflict_and_scalar_quarantine_are_safe_on_all_evidence_pages():
    ingest()
    with closing(database.connect()) as con, con:
        con.execute("INSERT INTO tracking_events VALUES (?,?,?,?,?)",
                    ("REGRESSION", "ORD-0011", "InTransit", "2026-12-28 09:00:00", "{}"))
        for raw in ('null', '42', '"invalid"', '[]'):
            database.quarantine(con, "tracking", "(missing)", "Expected a JSON object", raw)
    app = launch().switch_page("app_pages/investigator.py").run()
    app.text_input(key="search").set_value("ORD-0011").run()
    assert not app.exception and not app.code
    assert any("withheld" in x.body for x in app.get("html"))
    app.button(key="view-timeline").click().run()
    assert not app.exception and any("withheld" in x.value for x in app.warning)
    app.switch_page("app_pages/health.py").run()
    assert not app.exception and not app.error
    assert {"null", "42", '"invalid"'} <= {x.value for x in app.code}
    assert len(app.selectbox(key="orphan").options) == 10
