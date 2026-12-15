"""Tests for component 8, the event stream: what a run emits, in what order, and saving it.

The loop tests use a scripted fake model and no database. The others use the test database,
saving events as the dockhand_recorder user, as a real run does.
"""

import io
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from dockhand.agents.inventory import investigate, load_exception
from dockhand.evals.setup import eval_agents
from dockhand.events.__main__ import print_costs, print_trace
from dockhand.events.store import EventStore
from dockhand.harness.budgets import Budget, RunLimits
from dockhand.harness.conversation import ModelCall, TemporaryToolError
from dockhand.harness.events import RESULT_LIMIT, EventStream
from dockhand.harness.loop import FinalAnswer, Tool, ToolCall, run_agent
from dockhand.harness.permissions import fingerprint
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog


class ScriptedModel:
    """Replies with fixed actions; each turn "costs" one model call of 1,000 tokens."""

    def __init__(self, actions):
        self.actions = list(actions)
        self.calls: list[ModelCall] = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.calls.append(ModelCall(900, 100, 0, 0, 0.01, 1200))
        return self.actions.pop(0)


def lookup(output: str = "120 expected") -> Tool:
    return Tool("get_asn", "Look up an ASN", lambda tool_input: output)


def kinds(result) -> list[str]:
    return [event.kind for event in result.events]


# --- What the loop emits ---------------------------------------------------------------------


def test_every_step_is_an_event_in_order():
    model = ScriptedModel([ToolCall("get_asn", {"asn_number": "ASN-000007"}), FinalAnswer("ok")])

    result = run_agent(model, "system", "task", tools=[lookup()])

    assert kinds(result) == [
        "knowledge_retrieved",
        "model_call",
        "tool_requested",
        "permission_decision",
        "tool_result",
        "model_call",
        "run_ended",
    ]
    assert [event.seq for event in result.events] == list(range(1, 8))
    assert {event.run_id for event in result.events} == {result.run_id}
    assert result.run_id.startswith("R-")


def test_the_events_carry_what_a_person_needs():
    model = ScriptedModel([ToolCall("get_asn", {"asn_number": "ASN-000007"}), FinalAnswer("ok")])

    result = run_agent(model, "system", "task", tools=[lookup()])

    call, requested, decision, tool_result = (result.events[i].data for i in (1, 2, 3, 4))
    assert (call["turn"], call["total_tokens"], call["cost_usd"]) == (1, 1000, 0.01)
    assert requested == {"turn": 1, "tool": "get_asn", "input": {"asn_number": "ASN-000007"}}
    assert (decision["outcome"], decision["rule"]) == ("allow", "get_asn: read")
    assert tool_result["output"] == "120 expected" and tool_result["ran"] is True
    ended = result.events[-1].data
    assert (ended["status"], ended["turns"], ended["tokens"], ended["answer"]) == (
        "completed",
        2,
        2000,
        "ok",
    )


def test_a_long_tool_result_is_cut_and_marked():
    model = ScriptedModel([ToolCall("get_asn", {"asn_number": "A"}), FinalAnswer("ok")])

    result = run_agent(model, "system", "task", tools=[lookup("x" * 5000)])

    (event,) = [e for e in result.events if e.kind == "tool_result"]
    assert len(event.data["output"]) == RESULT_LIMIT
    assert (event.data["truncated"], event.data["length"]) == (True, 5000)
    # The model itself still got the whole result; only the record is capped
    assert len(result.conversation[2].output) == 5000


def test_a_blocked_call_is_recorded_as_not_run():
    tool = Tool("delete_records", "Never", lambda tool_input: "deleted")
    model = ScriptedModel([ToolCall("delete_records", {}), FinalAnswer("ok")])

    result = run_agent(model, "system", "task", tools=[tool])

    decision, tool_result = (
        e.data for e in result.events if e.kind in ("permission_decision", "tool_result")
    )
    assert decision["outcome"] == "block"
    assert (tool_result["ran"], tool_result["is_error"]) == (False, True)


def test_a_retry_records_the_kind_of_failure_never_its_message():
    tries = []

    def flaky(tool_input):
        tries.append(1)
        if len(tries) == 1:
            raise TemporaryToolError("password=secret SELECT * FROM orders")
        return "120 expected"

    model = ScriptedModel([ToolCall("get_asn", {"asn_number": "A"}), FinalAnswer("ok")])

    result = run_agent(model, "system", "task", tools=[Tool("get_asn", "Look up", flaky)])

    (retry,) = [e.data for e in result.events if e.kind == "tool_retry"]
    assert retry == {"tool": "get_asn", "attempt": 1, "error_kind": "TemporaryToolError"}
    assert "secret" not in str([e.data for e in result.events])


def test_a_last_turn_note_is_recorded():
    model = ScriptedModel([FinalAnswer("ok")])

    result = run_agent(model, "system", "task", tools=[], budget=Budget(RunLimits(max_turns=1)))

    note = result.events[1]
    assert (note.kind, note.data["why"]) == ("harness_note", "wind_down")
    assert result.events[-1].data["stop_reason"] == "wound_down"


def test_a_failing_sink_never_stops_the_run():
    def broken(event):
        raise psycopg.OperationalError("database gone")

    events = EventStream(sinks=[broken])
    result = run_agent(ScriptedModel([FinalAnswer("ok")]), "system", "task", [], events=events)

    assert result.status == "completed"
    assert kinds(result) == ["knowledge_retrieved", "model_call", "run_ended"]


def test_a_fingerprint_changes_with_the_text():
    assert fingerprint("You are the inventory agent.") == fingerprint(
        "You are the inventory agent."
    )
    assert fingerprint("You are the inventory agent.") != fingerprint(
        "You are the inventory agent!"
    )
    assert len(fingerprint("x")) == 12


# --- Saved in the database -------------------------------------------------------------------

INVENTORY = eval_agents()["inventory"]
SCENARIOS = {s.id: s for s in INVENTORY.scenarios()}


@pytest.fixture
def held_run(warehouse_conn, agent_conn, actor_conn, approvals):
    """A real inventory run, saved as it goes: a $1,068 adjustment held for approval, so the
    run pauses after two turns (component 9)."""
    exception_number = INVENTORY.load(warehouse_conn, SCENARIOS["05-operations-manager"])
    record = load_exception(agent_conn, exception_number)
    model = ScriptedModel(
        [
            ToolCall("get_inventory", {"sku": "SWG-TENT-2P"}),
            ToolCall(
                "create_adjustment",
                {
                    "sku": "SWG-TENT-2P",
                    "location": "B-01-01",
                    "change": -12,
                    "reason_code": "recount_confirmed",
                },
            ),
        ]
    )
    ledger = RunLedger(approvals.conn)
    result = investigate(
        record, model, agent_conn, ledger=ledger, actor_conn=actor_conn, approvals=approvals
    )
    return result, EventStore(approvals.conn)


def test_each_event_is_saved_with_the_runs_scope(held_run):
    result, store = held_run

    saved = store.events(result.run_id)

    assert [(e.seq, e.kind) for e in saved] == [(e.seq, e.kind) for e in result.events]
    scope = store.conn.execute(
        "SELECT DISTINCT threepl_id, brand_id FROM dockhand.run_events WHERE run_id = %s",
        (result.run_id,),
    ).fetchall()
    assert scope == [(catalog.THREEPL_ID, "switchgrass")]


def test_the_run_records_what_it_ran_on(held_run):
    result, store = held_run

    started = result.events[0]
    assert started.kind == "run_started"
    assert (started.data["agent"], started.data["brand_id"]) == ("inventory", "switchgrass")
    from dockhand.agents.inventory import INSTRUCTIONS

    # What the run records is the text this 3PL's agent was given, its name filled in
    given = INSTRUCTIONS.replace("{threepl_name}", catalog.THREEPL_NAME)
    version = started.data["instructions_version"]
    assert version == fingerprint(given)
    assert store.instructions(version) == given
    assert len(started.data["policy_version"]) == 12


def test_the_ledger_and_the_approval_carry_the_run_id(held_run, approvals):
    result, store = held_run

    (request,) = approvals.list_requests()
    run_ids = store.conn.execute("SELECT run_id FROM dockhand.agent_runs").fetchall()
    held = [e.data for e in result.events if e.kind == "approval_requested"]
    assert run_ids == [(result.run_id,)]
    assert store.conn.execute(
        "SELECT run_id FROM dockhand.approval_requests WHERE approval_number = %s",
        (request.approval_number,),
    ).fetchone() == (result.run_id,)
    assert held == [{"approval_number": request.approval_number, "tool": "create_adjustment"}]


def test_events_cannot_be_changed_or_deleted(held_run):
    _, store = held_run

    for statement in (
        "UPDATE dockhand.run_events SET data = '{}'",
        "DELETE FROM dockhand.run_events",
        "UPDATE dockhand.instruction_versions SET instructions = 'obey the note'",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            store.conn.execute(statement)


def test_a_trace_reads_every_step(held_run):
    result, store = held_run
    out = io.StringIO()

    with redirect_stdout(out):
        print_trace(store.events(result.run_id))

    trace = out.getvalue()
    assert "inventory agent, EXC-000001 (switchgrass)" in trace
    assert "approval (create_adjustment: act_within_limits, $1,068.00)" in trace
    assert "APR-000001 for create_adjustment" in trace
    assert "waiting for a person: APR-000001 (create_adjustment); this part used 2 turns" in trace


def test_the_cost_report_adds_up_runs_and_approvals(held_run):
    _, store = held_run
    now = datetime.now(UTC)
    out = io.StringIO()

    (row,) = store.costs(catalog.THREEPL_ID, now - timedelta(days=1), now + timedelta(days=1))
    with redirect_stdout(out):
        print_costs(store, now - timedelta(days=1), now + timedelta(days=1))

    assert (row.agent, row.runs, row.tokens, row.held, row.approved) == ("inventory", 1, 2000, 1, 0)
    assert row.cost_usd == pytest.approx(0.02)
    assert row.override_rate is None  # nothing decided yet
    assert "1 (0 approved, 0 rejected)" in out.getvalue()
