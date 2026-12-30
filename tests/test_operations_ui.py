"""User-facing changes run against isolated, freshly initialized dashboards."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src import database
from src.replay import attempts
from src.report import read_report


@pytest.fixture(autouse=True)
def fresh_dashboard(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "ui.db")


def launch(page):
    app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py"), default_timeout=40).run()
    app.switch_page(f"app_pages/{page}.py").run()
    assert not app.error and not app.exception
    return app


def click(app, label, index=0):
    matches = [b for b in app.button if b.label == label]
    assert matches[index].disabled is False
    matches[index].click().run()
    assert not app.exception


def test_workflow_buttons_retain_saved_state_and_operator():
    app = launch("investigator")
    click(app, "Approve Dispute")
    assert app.error and "operator" in app.error[0].value
    app.text_input(key="decision-operator").set_value("Riya")
    click(app, "Approve Dispute")
    assert not app.error and any("Dispute approved" in s.value for s in app.success)
    app = launch("investigator")
    assert not any(b.label == "Approve Dispute" for b in app.button)
    app.text_input(key="decision-operator").set_value("Sam")
    click(app, "Escalate")
    assert not app.error
    click(app, "Mark Resolved")
    assert not app.error and not any(b.label == "Escalate" for b in app.button)
    audit = next(d.value for d in app.dataframe if "Operator" in d.value.columns)
    assert audit["Operator"].tolist() == ["Sam", "Sam", "Riya"]
    assert audit["New status"].tolist() == ["Resolved", "Escalated", "Dispute approved"]
    app.text_input(key="search").set_value("UNKNOWN-001").run()
    assert any(b.label == "Escalate" for b in app.button)
    assert not any(b.label == "Approve Dispute" for b in app.button)
    assert read_report().totals["total_cents"] == 466200


def test_validate_edit_revalidate_replay_and_revisit_all_pages():
    app = launch("health")
    assert "INV-INVALID" in app.text_area[0].value
    app.text_input(key="main-operator").set_value("Lee")
    click(app, "Validate correction")
    assert app.error and "Validation failed" in app.error[0].value
    payload = json.loads(app.text_area[0].value)
    app.text_area[0].set_value(json.dumps(dict(payload, amount="10.00")))
    click(app, "Validate correction")
    assert not app.error and app.warning
    assert read_report().totals["total_cents"] == 466200
    app.text_area[0].set_value(json.dumps(dict(payload, amount="5.00"))).run()
    assert next(b for b in app.button if b.label == "Replay correction").disabled
    click(app, "Validate correction")
    click(app, "Replay correction")
    assert not app.error and any("Replayed" in s.value for s in app.success)
    assert not app.text_area
    assert any("Counts balanced" in h.body for h in app.get("html"))
    assert len(read_report().quarantine) == 1
    assert read_report().totals["total_cents"] == 466700
    for page in ("overview", "investigator", "timeline", "recovery", "health"):
        app.switch_page(f"app_pages/{page}.py").run()
        assert not app.exception and not app.error
        if page == "overview":
            assert any("$4,667.00" in h.body for h in app.get("html"))
    assert not app.text_area
    log = attempts(read_report().replayed[0])
    assert [event["outcome"] for event in reversed(log)] == [
        "Invalid", "Validated", "Validated", "Replayed",
    ]
    assert any("4 attempts" in e.label for e in app.expander)
    app.selectbox(key="main-rejection").select_index(1).run()
    assert "EVT-INVALID" in app.text_area[0].value


def test_isolated_simulation_correction_reset_and_page_switch():
    app = launch("health")
    app.button(key="simulate").click().run()
    assert not app.error and not app.exception
    sim = app.session_state["simulation"]
    assert sim.snapshot()[1] == 2
    app.selectbox(key="sandbox-rejection").select_index(1).run()
    data = json.loads(app.text_area[0].value)
    click(app, "Map delivery_due to promised_date")
    data["promised_date"] = data.pop("delivery_due")
    assert json.loads(app.text_area[0].value) == data
    assert sim.snapshot()[1] == 2
    assert next(b for b in app.button if b.label == "Replay correction").disabled
    app.text_input(key="sandbox-operator").set_value("Lee")
    click(app, "Validate correction")
    click(app, "Replay correction")
    assert not app.error and sim.snapshot()[1] == 0
    app.switch_page("app_pages/overview.py").run()
    assert any("$4,662.00" in h.body for h in app.get("html"))
    app.switch_page("app_pages/health.py").run()
    assert app.session_state["simulation"].number == 1
    app.button(key="simulate").click().run()
    assert sim.number == 2
    app.button(key="reset-simulation").click().run()
    assert not app.error and not app.exception and not sim.folder.exists()
    assert "simulation" not in app.session_state
    assert len(read_report().quarantine) == 2
    assert not read_report().replayed
