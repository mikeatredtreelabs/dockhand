"""Tests for error handling (component 6): retries, safe error results, repair turns, and
stopping with a handoff instead of crashing. Models are scripted fakes; no real model is
called. The last tests use the test database to fail real connections."""

import psycopg
import pytest
from conftest import TEST_AGENT_DATABASE_URL

from dockhand.agents.receiving import investigate, load_exception
from dockhand.harness.budgets import Budget, RunLimits
from dockhand.harness.context import ContextManager
from dockhand.harness.conversation import (
    FinalAnswer,
    HarnessNote,
    MalformedReply,
    ModelError,
    TemporaryToolError,
    Tool,
    ToolCall,
    ToolResult,
)
from dockhand.harness.errors import (
    TOOL_FAILED,
    TOOL_NOT_RESPONDING,
    ErrorPolicy,
    run_tool,
)
from dockhand.harness.faults import inject_fault
from dockhand.harness.loop import run_agent
from dockhand.harness.tools import RunScope, ToolRegistry
from dockhand.tools.warehouse import warehouse_tools
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AGENT_STATEMENT_TIMEOUT_MS, AgentConnection, connect_agent
from dockhand.warehouse.simulator import WarehouseSimulator

# No real waiting in tests
FAST = ErrorPolicy(tool_retry_delays=(0.0,))
CALL = ToolCall("get_receipt", {"asn_number": "ASN-000001"})


class ScriptedModel:
    """Replies with a fixed list of actions in order; an exception in the list is raised."""

    calls: list = []

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def failing_tool(errors: list[Exception], result: str = "receipt data") -> tuple[Tool, list[dict]]:
    """A tool that raises each error in `errors` in turn, then returns `result`. Also
    returns the list of inputs it was called with, to count the tries."""
    remaining = list(errors)
    calls = []

    def run(tool_input):
        calls.append(tool_input)
        if remaining:
            raise remaining.pop(0)
        return result

    return Tool("get_receipt", "Get a receipt", run), calls


def tools_by_name(*tools: Tool) -> dict[str, Tool]:
    return {tool.name: tool for tool in tools}


# --- Tool failures --------------------------------------------------------------------------


def test_a_temporary_failure_is_retried_with_growing_pauses():
    tool, calls = failing_tool([TemporaryToolError("connection lost"), TemporaryToolError("again")])
    pauses = []

    result = run_tool(CALL, tools_by_name(tool), ErrorPolicy(), sleep=pauses.append)

    assert result == ToolResult("get_receipt", "receipt data")
    assert pauses == [0.5, 1.0]


def test_a_tool_that_keeps_failing_gives_a_fixed_error_result():
    tool, calls = failing_tool([TemporaryToolError("password=secret SELECT * FROM receipts")] * 5)

    result = run_tool(CALL, tools_by_name(tool), FAST)

    assert result.is_error
    assert result.output == TOOL_NOT_RESPONDING.format(attempts=3)
    assert len(calls) == 3
    # Nothing from the raw error reaches the model
    assert "secret" not in result.output and "SELECT" not in result.output


def test_any_other_tool_error_is_not_retried_and_never_shown_to_the_model():
    tool, calls = failing_tool([KeyError("column receipt_lines.secret_cost")])

    result = run_tool(CALL, tools_by_name(tool), FAST)

    assert result == ToolResult("get_receipt", TOOL_FAILED, is_error=True)
    assert len(calls) == 1


def test_no_retry_when_the_pause_would_not_fit_in_the_runs_time():
    tool, calls = failing_tool([TemporaryToolError("slow")])
    pauses = []

    result = run_tool(
        CALL, tools_by_name(tool), ErrorPolicy(), seconds_left=lambda: 0.1, sleep=pauses.append
    )

    assert result.is_error
    assert pauses == []
    assert len(calls) == 1


def test_three_tool_failures_in_a_row_stop_the_run_with_a_handoff():
    tool, calls = failing_tool([TemporaryToolError("down")] * 20)
    model = ScriptedModel([CALL, CALL, CALL, FinalAnswer("never reached")])

    result = run_agent(model, "system", "task", [tool], errors=FAST)

    assert result.status == "stopped"
    assert result.stop_reason == "tool_failures"
    assert result.turns == 3
    assert "tools failed too many times in a row" in result.handoff
    assert "3 tool errors in a row" in result.handoff


def test_a_success_resets_the_failure_count():
    # One try per call, so each listed outcome is one tool call: fail, fail, work, fail, fail
    outcomes = ["fail", "fail", "work", "fail", "fail"]

    def run(tool_input):
        if outcomes.pop(0) == "fail":
            raise TemporaryToolError("down")
        return "receipt data"

    tool = Tool("get_receipt", "Get a receipt", run)
    model = ScriptedModel([CALL] * 5 + [FinalAnswer("done")])
    policy = ErrorPolicy(tool_attempts=1, max_tool_failures_in_row=3)
    budget = Budget(RunLimits(max_turns=10))

    result = run_agent(model, "system", "task", [tool], budget=budget, errors=policy)

    # Four failures in all, but never three in a row
    assert result.status == "completed"
    assert result.answer == "done"


# --- Model failures -------------------------------------------------------------------------


def test_an_unusable_reply_gets_one_repair_turn():
    model = ScriptedModel([MalformedReply("call_tool without a tool name"), FinalAnswer("done")])

    result = run_agent(model, "system", "task", [], errors=FAST)

    assert result.status == "completed"
    assert result.answer == "done"
    assert result.turns == 2  # the unusable reply was a model call too
    note = HarnessNote(
        "Your last reply could not be used: call_tool without a tool name. Reply again with "
        "exactly one valid action."
    )
    assert model.seen[1][-1] == note


def test_a_second_unusable_reply_stops_the_run():
    model = ScriptedModel(
        [MalformedReply("final_answer without an answer"), MalformedReply("still bad")]
    )

    result = run_agent(model, "system", "task", [], errors=FAST)

    assert result.status == "stopped"
    assert result.stop_reason == "model_error"
    assert "unusable reply: still bad" in result.handoff


def test_a_model_that_cannot_be_reached_stops_the_run_instead_of_crashing():
    model = ScriptedModel([ModelError("Claude Code failed 3 times: usage limit reached")])

    result = run_agent(model, "system", "task", [], errors=FAST)

    assert result.status == "stopped"
    assert result.stop_reason == "model_error"
    # The person taking over sees why
    assert "usage limit reached" in result.handoff


def test_a_failed_knowledge_search_does_not_stop_the_run():
    def broken_search(query):
        raise psycopg.OperationalError("connection refused")

    model = ScriptedModel([FinalAnswer("done without knowledge")])
    context = ContextManager(retrieve=broken_search)

    result = run_agent(model, "instructions", "task", [], context=context, errors=FAST)

    assert result.status == "completed"
    assert result.knowledge_failed
    assert result.system_prompt == "instructions"


# --- Fault injection ------------------------------------------------------------------------


def test_a_flaky_tool_fails_once_and_the_retry_hides_it():
    real = Tool("get_receipt", "Get a receipt", lambda tool_input: "receipt data")
    (flaky,) = inject_fault([real], "get_receipt", "flaky")

    result = run_tool(CALL, tools_by_name(flaky), FAST)

    assert result == ToolResult("get_receipt", "receipt data")


def test_a_tool_that_is_down_fails_every_time():
    real = Tool("get_receipt", "Get a receipt", lambda tool_input: "receipt data")
    (down,) = inject_fault([real], "get_receipt", "down")

    result = run_tool(CALL, tools_by_name(down), FAST)

    assert result.is_error
    assert result.output == TOOL_NOT_RESPONDING.format(attempts=3)


def test_a_fault_cannot_be_injected_into_a_tool_that_does_not_exist():
    with pytest.raises(ValueError):
        inject_fault([], "get_receipt", "down")


# --- Against the database -------------------------------------------------------------------


def test_agent_queries_have_a_time_limit(agent_conn):
    setting = agent_conn.execute("SHOW statement_timeout").fetchone()[0]

    assert setting == f"{AGENT_STATEMENT_TIMEOUT_MS // 1000}s"
    # A cancelled query is an OperationalError, so the tools treat it as temporary
    assert issubclass(psycopg.errors.QueryCanceled, psycopg.OperationalError)


def test_a_lost_connection_is_reopened_and_the_tool_retried(warehouse_conn):
    tools_conn = AgentConnection(lambda: connect_agent(TEST_AGENT_DATABASE_URL))
    registry = ToolRegistry()
    for spec in warehouse_tools(tools_conn):
        registry.register(spec)
    scope = RunScope(threepl_id=catalog.THREEPL_ID, brand_id=catalog.BRANDS[0].id)
    tools = tools_by_name(*registry.bind(scope))

    # Open the connection, then cut it from the server side, as a database restart would
    pid = tools_conn.execute("SELECT pg_backend_pid()").fetchone()[0]
    warehouse_conn.execute("SELECT pg_terminate_backend(%s)", (pid,))

    result = run_tool(ToolCall("get_brand_rules", {}), tools, FAST)

    assert not result.is_error
    assert catalog.BRANDS[0].name in result.output
    new_pid = tools_conn.execute("SELECT pg_backend_pid()").fetchone()[0]
    assert new_pid != pid
    tools_conn.close()


def test_a_run_whose_model_fails_is_still_recorded(warehouse_conn, agent_conn, ledger):
    WarehouseSimulator(warehouse_conn, seed=7, shortage_rate=1.0).run(24)
    record = load_exception(agent_conn, None)
    model = ScriptedModel([ModelError("Claude Code failed 3 times")])

    result = investigate(record, model, agent_conn, ledger=ledger)

    # Before component 6 this run crashed, and its cost never reached the monthly budget
    assert result.stop_reason == "model_error"
    row = ledger.conn.execute(
        "SELECT status, stop_reason FROM dockhand.agent_runs WHERE subject = %s",
        (record.exception_number,),
    ).fetchone()
    assert row == ("stopped", "model_error")
