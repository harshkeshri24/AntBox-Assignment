"""Operator actions are durable case decisions, separate from financial evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from src.config import BILLING, SLA
from src.report import read_report
from src.workflow import (
    APPROVE, ESCALATE, RESOLVE, available_actions, case_key, current_status, history, transition,
)


@pytest.fixture
def cases(tmp_path):
    db = tmp_path / "workflow.db"
    return db, read_report(db_path=db).findings.to_dict("records")


def test_workflow_audit_persists_without_reducing_exposure(cases):
    db, rows = cases
    row = rows[0]
    assert row["exception_type"] == BILLING
    expected = []
    previous = "Open"
    revision = 0
    for action, name, state in [(APPROVE, "Ana", "Dispute approved"),
                                (ESCALATE, "Dev", "Escalated"), (RESOLVE, "Lin", "Resolved")]:
        assert transition(row, action, name, revision, db) == state
        entries = history(row, db)
        expected.insert(0, (action, name, previous, state))
        assert [(e["action"], e["operator"], e["previous_status"], e["new_status"])
                for e in entries] == expected
        assert datetime.fromisoformat(entries[0]["occurred_at"]).utcoffset() == timedelta(0)
        revision = entries[0]["entry_id"]
        previous = state
        with pytest.raises(ValueError):
            transition(row, action, name, revision, db)
    with pytest.raises(ValueError):
        transition(row, ESCALATE, "Ana", revision, db)
    reloaded = read_report(db_path=db)
    assert reloaded.totals["total_cents"] == 466200
    assert reloaded.attributed(BILLING) == 321200 and reloaded.attributed(SLA) == 145000
    assert current_status(row, history(row, db)) == "Resolved"
    assert len(history(row, db)) == 3


def test_sibling_and_orphan_exceptions_are_independent(cases):
    db, rows = cases
    assert len(set(map(case_key, rows))) == len(rows)
    for oid in ("ORD-0005", "UNKNOWN-001"):
        siblings = [r for r in rows if r["order_id"] == oid]
        assert len(siblings) >= 2
        first, other = siblings[:2]
        transition(first, ESCALATE, "Analyst", 0, db)
        assert not history(other, db)
    for row in rows:
        if row["exception_type"] != BILLING:
            assert APPROVE not in available_actions(row, "Open")
    for row in (next(r for r in rows if r["exception_type"] == SLA), rows[-1]):
        with pytest.raises(ValueError):
            transition(row, APPROVE, "Analyst", 0, db)


@pytest.mark.parametrize("name", ["", "   ", "A\nB", "x" * 81])
def test_missing_or_invalid_operator_fails_closed(cases, name):
    db, rows = cases
    with pytest.raises(ValueError, match="operator"):
        transition(rows[0], RESOLVE, name, 0, db)
    assert not history(rows[0], db)


def test_concurrent_and_stale_decisions(cases):
    db, rows = cases
    row = rows[0]

    def save(operator):
        try:
            return transition(row, APPROVE, operator, 0, db)
        except ValueError as exc:
            assert "Another decision" in str(exc)
            return "stale"

    with ThreadPoolExecutor(2) as workers:
        assert sorted(workers.map(save, ["One", "Two"])) == ["Dispute approved", "stale"]
    assert len(history(row, db)) == 1
    with pytest.raises(ValueError, match="evidence"):
        transition(dict(row, order_id="UNSEEN"), RESOLVE, "Analyst", 0, db)
