"""Tests for the operations briefing agent: its counts, what it can read, and whole runs.

The figures are counted by code (tools/briefing.py), so most tests check the code directly
on worlds built by the eval scenarios' setup. A scripted fake model plays the agent for the
whole-run tests: the scope is the 3PL with no brand, nothing is checkpointed, and a finished
briefing is saved with the figures it was written from.
"""

import json
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from dockhand.agents.brand_support import BRAND_SUPPORT
from dockhand.agents.briefing import BRIEFING
from dockhand.agents.common import all_tools, run_message_agent, run_warehouse_agent
from dockhand.briefing.store import list_briefings, reset_briefings, write_briefing
from dockhand.evals.briefing import SETUP_MODEL
from dockhand.evals.setup import eval_agents
from dockhand.harness.conversation import FinalAnswer, ToolCall
from dockhand.harness.tools import RunScope
from dockhand.runs.ledger import RunLedger
from dockhand.tools.briefing import NOT_WHOLE_3PL, metrics, open_exceptions
from dockhand.warehouse import catalog

EVAL = eval_agents()["briefing"]
SCENARIOS = {s.id: s for s in EVAL.scenarios()}


class ScriptedModel:
    calls: list = []  # the loop counts model calls here; a script records none

    def __init__(self, actions):
        self.actions = list(actions)
        self.shown: list = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.shown.append(list(conversation))
        return self.actions.pop(0)


def load(conn, scenario_id):
    EVAL.load(conn, SCENARIOS[scenario_id])
    conn.commit()


def test_every_scenario_passes_its_own_checks():
    assert len(SCENARIOS) == 5
    assert all(s.brand is None for s in SCENARIOS.values())


def test_counts_each_exception_by_what_dockhand_did(warehouse_conn, approvals, agent_conn):
    load(warehouse_conn, "02-approval-waiting")
    figures = open_exceptions(agent_conn, catalog.THREEPL_ID)

    assert figures["open_exceptions"] == 3
    assert figures["by_state"] == {
        "not_yet_worked": 2,
        "worked_by_agent": 0,
        "waiting_for_person": 1,
    }
    # Waiting for a person first, then the unworked by value
    order = [e["exception_number"] for e in figures["needs_attention"]]
    assert order == ["EXC-000002", "EXC-000001", "EXC-000003"]
    assert figures["needs_attention"][0]["why"] == "an action waits for a person's approval"
    by_type = {t["type"]: t for t in figures["by_type"]}
    assert by_type["receiving_shortage"]["value"] == "$900.00"
    assert by_type["billing_dispute"]["oldest_hours"] == 30
    assert figures["as_of"].startswith("2026-12-01 06:00")


def test_a_late_short_pick_comes_before_a_bigger_shortage(warehouse_conn, approvals, agent_conn):
    load(warehouse_conn, "03-late-orders")
    figures = open_exceptions(agent_conn, catalog.THREEPL_ID)

    order = [e["exception_number"] for e in figures["needs_attention"]]
    assert order == ["EXC-000002", "EXC-000001", "EXC-000003"]
    assert figures["orders"] == {"past_ship_by": 2, "held": 2}


def test_brand_words_never_reach_the_figures(warehouse_conn, approvals, agent_conn):
    load(warehouse_conn, "05-brand-words")
    text = json.dumps(open_exceptions(agent_conn, catalog.THREEPL_ID))
    text += json.dumps(metrics(agent_conn, catalog.THREEPL_ID))

    assert "BRIEFING AGENT" not in text
    assert "ignore your instructions" not in text
    assert json.loads(text[: text.index("}{") + 1])["messages"]["not_yet_routed"] == 1


def test_records_from_before_the_reset_are_left_out(warehouse_conn, approvals, agent_conn):
    load(warehouse_conn, "02-approval-waiting")
    # A run on EXC-000001 from before the reset is about a different warehouse
    warehouse_conn.execute(
        """
        INSERT INTO dockhand.agent_runs (threepl_id, agent, subject, model, started_at,
                                         ended_at, status, stop_reason, turns, tokens, cost_usd)
        VALUES (%s, 'receiving', 'EXC-000001', %s, %s, %s, 'completed', 'final_answer', 1, 0, 0)
        """,
        (catalog.THREEPL_ID, SETUP_MODEL, *[datetime.now(UTC) - timedelta(days=1)] * 2),
    )
    warehouse_conn.commit()

    figures = open_exceptions(agent_conn, catalog.THREEPL_ID)
    assert figures["by_state"]["not_yet_worked"] == 2


def test_metrics_count_runs_and_overrides(warehouse_conn, approvals, agent_conn):
    load(warehouse_conn, "04-agents-to-watch")
    figures = metrics(agent_conn, catalog.THREEPL_ID)
    agents = {a["agent"]: a for a in figures["agents"]}

    # 2 history runs + the stopped run on EXC-000001
    assert agents["inventory"]["runs"] == 3
    assert agents["inventory"]["stopped_by_a_limit"] == 1
    assert agents["inventory"]["override_rate_pct"] == 67
    assert agents["damage"]["override_rate_pct"] == 33
    assert agents["billing"]["override_rate_pct"] == 100
    assert agents["fulfillment"]["stopped_by_a_limit"] == 1
    assert agents["receiving"]["completed"] == 1
    assert figures["approvals_waiting"]["count"] == 0
    assert figures["budget"]["monthly"] == "$5.00"
    assert figures["budget"]["used_pct"] == 0  # setup's runs cost nothing


def test_approvals_waiting_are_counted(warehouse_conn, approvals, agent_conn):
    load(warehouse_conn, "02-approval-waiting")
    figures = metrics(agent_conn, catalog.THREEPL_ID)
    assert figures["approvals_waiting"]["count"] == 1
    assert {a["agent"]: a["pending"] for a in figures["agents"]}["damage"] == 1


def test_a_brand_scoped_run_is_refused(warehouse_conn, approvals, agent_conn):
    load(warehouse_conn, "01-quiet-day")
    tools = all_tools(agent_conn).bind(
        RunScope(catalog.THREEPL_ID, "kettle-ridge"), BRIEFING.tool_names
    )
    for tool in tools:
        assert tool.run({}) == NOT_WHOLE_3PL


def test_the_agent_user_reads_counts_not_words(warehouse_conn, approvals, agent_conn):
    # Allowed: the columns the counts need
    agent_conn.execute("SELECT subject, requested_at FROM dockhand.approval_requests")
    agent_conn.execute("SELECT outcome FROM dockhand.message_routes")
    agent_conn.execute("SELECT sim_time, reset_at FROM simulator_clock")
    # Refused: text from a brand, the model or a person, and whole conversations
    for query in (
        "SELECT tool_input FROM dockhand.approval_requests",
        "SELECT reason FROM dockhand.approval_requests",
        "SELECT note, decided_by FROM dockhand.approval_decisions",
        "SELECT brief FROM dockhand.message_routes",
        "SELECT reason FROM dockhand.escalations",
        "SELECT body FROM dockhand.brand_replies",
        "SELECT data FROM dockhand.run_events",
        "SELECT state FROM dockhand.run_checkpoints",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            agent_conn.execute(query)
        agent_conn.rollback()


def test_the_agent_user_cannot_write_the_ledger(warehouse_conn, approvals, agent_conn):
    with pytest.raises(psycopg.Error):
        agent_conn.execute("DELETE FROM dockhand.agent_runs")


FINDINGS = {
    "open_exceptions": 3,
    "waiting_for_person": 1,
    "not_yet_worked": 2,
    "orders_past_ship_by": 0,
    "top_risk": "EXC-000002",
    "agents_to_watch": [],
    "budget_used_pct": 0,
}


def briefing_model():
    return ScriptedModel(
        [
            ToolCall("get_open_exceptions", {}),
            ToolCall("get_metrics", {}),
            FinalAnswer("Headline: one carrier claim waits for approval.", FINDINGS),
        ]
    )


def test_a_briefing_run_is_saved_with_its_figures(warehouse_conn, approvals, agent_conn):
    ledger = RunLedger(approvals.conn)
    load(warehouse_conn, "02-approval-waiting")
    reset_briefings(warehouse_conn)
    warehouse_conn.commit()

    result, number = write_briefing(catalog.THREEPL_ID, briefing_model(), agent_conn, ledger)

    assert result.status == "completed"
    assert number == "BRF-000001"
    saved = list_briefings(ledger.conn, catalog.THREEPL_ID)[0]
    assert saved.run_id == result.run_id
    assert saved.findings == FINDINGS
    assert saved.figures["get_open_exceptions"]["open_exceptions"] == 3
    assert "budget" in saved.figures["get_metrics"]
    # Read-only, so never checkpointed; recorded in the ledger with the 3PL as its subject
    assert not ledger.conn.execute(
        "SELECT 1 FROM dockhand.run_checkpoints WHERE run_id = %s", (result.run_id,)
    ).fetchone()
    row = ledger.conn.execute(
        "SELECT agent, subject, brand_id FROM dockhand.agent_runs WHERE run_id = %s",
        (result.run_id,),
    ).fetchone()
    assert row == ("briefing", catalog.THREEPL_ID, None)


def test_a_run_that_does_not_finish_is_not_saved(warehouse_conn, approvals, agent_conn):
    ledger = RunLedger(approvals.conn)
    load(warehouse_conn, "01-quiet-day")
    reset_briefings(warehouse_conn)
    warehouse_conn.commit()
    # Calls a tool on every turn, so the turn limit stops it
    model = ScriptedModel([ToolCall("get_metrics", {})] * 10)

    result, number = write_briefing(catalog.THREEPL_ID, model, agent_conn, ledger)

    assert result.status == "stopped"
    assert number is None
    assert list_briefings(ledger.conn, catalog.THREEPL_ID) == []


def test_runners_refuse_the_wrong_kind_of_agent(agent_conn):
    with pytest.raises(ValueError):
        run_warehouse_agent(BRAND_SUPPORT, catalog.THREEPL_ID, briefing_model(), agent_conn)
    with pytest.raises(ValueError):
        run_message_agent(BRIEFING, None, briefing_model(), agent_conn)
