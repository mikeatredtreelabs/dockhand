"""Tests for the run ledger: each 3PL's budget and the record of every run.

Uses the test database. The ledger connects as the dockhand_recorder user, as it does in a
real run, so these tests also check what that user can and cannot do.
"""

from datetime import UTC, datetime

import psycopg
import pytest

from dockhand.agents.receiving import investigate, load_exception
from dockhand.harness.budgets import RunLimits
from dockhand.harness.loop import FinalAnswer, RunResult
from dockhand.warehouse import catalog
from dockhand.warehouse.simulator import WarehouseSimulator

RED_CLAY = catalog.THREEPL_ID
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def a_result(cost: float, status="completed", reason="final_answer") -> RunResult:
    return RunResult(status, reason, "answer", turns=4, tokens=50_000, cost_usd=cost)


def record(ledger, cost, started_at=NOW, threepl_id=RED_CLAY):
    ledger.record(
        a_result(cost),
        threepl_id=threepl_id,
        brand_id="kettle-ridge",
        agent="receiving",
        subject="EXC-000001",
        model="sonnet",
        started_at=started_at,
    )


def test_limits_come_from_the_3pls_budget_row(ledger):
    assert ledger.limits(RED_CLAY) == RunLimits()


def test_a_3pl_without_a_budget_cannot_start_runs(ledger):
    with pytest.raises(LookupError, match="cannot start runs"):
        ledger.budget_for("unknown-3pl")


def test_monthly_spend_adds_up_this_months_runs_for_this_3pl_only(ledger):
    record(ledger, 0.12)
    record(ledger, 0.13)
    record(ledger, 9.00, started_at=datetime(2026, 11, 30, 23, 0, tzinfo=UTC))  # last month
    record(ledger, 7.00, threepl_id="another-3pl")

    month = ledger.monthly(RED_CLAY, now=NOW)

    assert round(month.spent_usd, 2) == 0.25
    assert round(month.remaining_usd, 2) == 4.75


def test_a_runs_budget_is_capped_by_what_is_left_of_the_month(ledger):
    record(ledger, 4.90, started_at=datetime.now(UTC))

    budget = ledger.budget_for(RED_CLAY)

    assert round(budget.max_cost_usd, 2) == 0.10  # not the per-run $0.20


def test_recorder_can_add_runs_but_not_change_or_delete_them(ledger):
    record(ledger, 0.12)

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        ledger.conn.execute("UPDATE dockhand.agent_runs SET cost_usd = 0")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        ledger.conn.execute("DELETE FROM dockhand.agent_runs")


def test_recorder_cannot_change_budgets(ledger):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        ledger.conn.execute("UPDATE dockhand.ai_budgets SET monthly_usd = 1000")


def test_recorder_cannot_read_warehouse_or_knowledge_data(ledger):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        ledger.conn.execute("SELECT * FROM warehouse.asns")


class AnsweringModel:
    calls: list = []
    model = "fake-model"

    def __init__(self):
        self.asked = 0

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.asked += 1
        return FinalAnswer("proposal")


@pytest.fixture
def exception_record(warehouse_conn, agent_conn):
    WarehouseSimulator(warehouse_conn, seed=7, shortage_rate=1.0).run(24)
    return load_exception(agent_conn, None)


def test_investigate_records_the_run_in_the_ledger(exception_record, agent_conn, ledger):
    result = investigate(exception_record, AnsweringModel(), agent_conn, ledger=ledger)

    row = ledger.conn.execute(
        "SELECT threepl_id, brand_id, agent, subject, model, status, stop_reason, turns "
        "FROM dockhand.agent_runs"
    ).fetchone()
    assert result.status == "completed"
    assert row == (
        RED_CLAY,
        exception_record.brand_id,
        "receiving",
        exception_record.exception_number,
        "fake-model",
        "completed",
        "final_answer",
        1,
    )


def test_a_used_up_month_stops_the_run_before_any_model_call(exception_record, agent_conn, ledger):
    record(ledger, 5.00, started_at=datetime.now(UTC))
    model = AnsweringModel()

    result = investigate(exception_record, model, agent_conn, ledger=ledger)

    assert model.asked == 0
    assert result.status == "stopped"
    assert result.stop_reason == "monthly_budget"
    assert "monthly AI budget is used up" in result.handoff
    # The refused run is recorded too, at no cost, so it shows up for the 3PL
    reasons = [r[0] for r in ledger.conn.execute("SELECT stop_reason FROM dockhand.agent_runs")]
    assert "monthly_budget" in reasons
