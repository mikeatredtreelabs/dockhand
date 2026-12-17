"""Tests for state and persistence (component 9): checkpoints, pausing, resuming.

The first half uses the loop alone with a scripted fake model. The second half uses the
test database: a real inventory run pauses on a held adjustment, a person's decision
carries it on, and a run that crashed is carried on from its last checkpoint.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from dockhand.agents.inventory import investigate, load_exception
from dockhand.agents.resume import ResumeError, after_crash, after_decision, decide
from dockhand.agents.resume import _carry_on as carry_on
from dockhand.evals.setup import eval_agents
from dockhand.events.store import EventStore
from dockhand.harness.budgets import Budget, RunLimits
from dockhand.harness.conversation import (
    FinalAnswer,
    HarnessNote,
    ModelCall,
    Summary,
    Tool,
    ToolCall,
    ToolResult,
    UserMessage,
)
from dockhand.harness.events import EventStream
from dockhand.harness.loop import run_agent
from dockhand.harness.permissions import PermissionHook, Policy, Rule, Settings
from dockhand.harness.state import RunState, entry_from_json, entry_to_json
from dockhand.runs.checkpoints import CheckpointStore
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog

INVENTORY = eval_agents()["inventory"]
SCENARIOS = {s.id: s for s in INVENTORY.scenarios()}


class ScriptedModel:
    """Replies with fixed actions, and remembers what it was shown and which tools it had."""

    def __init__(self, actions):
        self.actions = list(actions)
        self.calls: list[ModelCall] = []
        self.seen: list[list] = []
        self.tools_offered: list[list[str]] = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.calls.append(ModelCall(900, 100, 0, 0, 0.01, 1200))
        self.seen.append(list(conversation))
        self.tools_offered.append([tool.name for tool in tools])
        action = self.actions.pop(0)
        if isinstance(action, Exception):
            raise action  # the program "crashes" here
        return action


POLICY = Policy(
    version=1,
    rules={
        "look": Rule("look", "read", "Reads only."),
        "credit": Rule("credit", "act_with_approval", "Money to a brand."),
    },
    source="test",
)


def tools(ran: list) -> list[Tool]:
    return [
        Tool("look", "Look something up", lambda tool_input: ran.append("look") or "120 found"),
        Tool("credit", "Credit a brand", lambda tool_input: ran.append("credit") or "credited"),
    ]


def hook(requests: list) -> PermissionHook:
    def request_approval(call, decision):
        requests.append(call)
        return f"APR-{len(requests):06d}"

    return PermissionHook(POLICY, Settings(), request_approval=request_approval)


# --- The saved state -------------------------------------------------------------------------


def test_a_state_turns_into_json_and_back_unchanged():
    state = RunState(
        run_id="R-000000000001",
        part=2,
        step=7,
        status="paused",
        started_at=datetime(2026, 12, 8, 9, 30, tzinfo=UTC),
        system_prompt="You are a test agent.",
        task="Check it.",
        conversation=[
            UserMessage("Check it."),
            ToolCall("look", {"sku": "KRC-DECAF-12", "count": 3}),
            ToolResult("look", "120 found"),
            HarnessNote("Last turn."),
            ToolResult("look", "failed", is_error=True),
            FinalAnswer("Done.", {"action": "adjust", "unchecked": []}),
        ],
        limits=RunLimits(max_turns=2, max_cost_usd=0.1),
        turns=1,
        tokens=1000,
        cost_usd=0.01,
        seconds=2.5,
        approval_number="APR-000001",
    )

    assert RunState.from_json(state.to_json()) == state


def test_only_entries_a_run_records_can_be_saved_or_loaded():
    with pytest.raises(TypeError):
        entry_to_json(Summary("earlier turns"))  # only ever in the copy sent to the model
    with pytest.raises(ValueError, match="Unknown conversation entry"):
        entry_from_json({"type": "something_else", "text": "x"})


def test_after_a_crash_a_run_gets_what_was_left_of_its_limits():
    state = RunState(
        "R-1", 1, 3, "running", datetime.now(UTC), "", "", [], RunLimits(), 2, 25_000, 0.15, 30
    )

    left = state.remaining_limits()

    # The defaults (5 turns, 90,000 tokens, $0.30, 120 s) minus what was used
    assert (left.max_turns, left.max_tokens, left.max_seconds) == (3, 65_000, 90)
    assert left.max_cost_usd == pytest.approx(0.15)


# --- The loop saves its state ------------------------------------------------------------------


def test_the_state_is_saved_after_every_step():
    saved: list[RunState] = []
    model = ScriptedModel([ToolCall("look", {}), FinalAnswer("Done.")])

    result = run_agent(model, "system", "task", tools([]), checkpoint=saved.append)

    assert [s.step for s in saved] == [1, 2, 3, 4, 5]
    assert [s.status for s in saved] == ["running"] * 4 + ["ended"]
    # The task, then the call, its result and the answer, each saved as it was added
    assert [len(s.conversation) for s in saved] == [1, 2, 3, 4, 4]
    assert saved[-1].turns == 2
    assert saved[-1].events_recorded == len(result.events)  # every event so far


def test_a_failed_save_never_stops_the_run():
    def broken(state):
        raise RuntimeError("database is down")

    result = run_agent(ScriptedModel([FinalAnswer("Done.")]), "s", "t", [], checkpoint=broken)

    assert result.status == "completed"


def test_a_held_call_pauses_the_run_before_anything_runs():
    saved: list[RunState] = []
    ran: list = []
    requests: list = []
    model = ScriptedModel([ToolCall("credit", {"amount": 50}), FinalAnswer("never reached")])

    result = run_agent(
        model, "system", "task", tools(ran), permissions=hook(requests), checkpoint=saved.append
    )

    assert (result.status, result.stop_reason) == ("paused", "awaiting_approval")
    assert result.approval_number == "APR-000001"
    assert ran == []
    assert len(model.seen) == 1  # the model is not asked again
    assert saved[-1].status == "paused"
    assert saved[-1].unanswered_call == ToolCall("credit", {"amount": 50})
    assert [e.kind for e in result.events][-1] == "run_paused"


def test_without_a_checkpoint_a_held_call_is_only_described_to_the_model():
    requests: list = []
    model = ScriptedModel([ToolCall("credit", {}), FinalAnswer("Waiting for APR-000001.")])

    result = run_agent(model, "system", "task", tools([]), permissions=hook(requests))

    assert result.status == "completed"
    assert "Held for a person's approval as APR-000001" in model.seen[1][-1].output


def paused_state() -> RunState:
    saved: list[RunState] = []
    run_agent(
        ScriptedModel([ToolCall("credit", {"amount": 50})]),
        "system",
        "task",
        tools([]),
        permissions=hook([]),
        checkpoint=saved.append,
    )
    return saved[-1]


def test_a_resumed_run_carries_on_from_the_decision_with_its_own_budget():
    state = paused_state()
    decision = ToolResult("credit", "A person approved it. The tool returned: credited")
    resume_at = replace(
        state, part=2, step=1, status="running", conversation=[*state.conversation, decision]
    )
    saved: list[RunState] = []
    events = EventStream(run_id=state.run_id, recorded_before=state.events_recorded)
    model = ScriptedModel([FinalAnswer("Credited after approval.")])

    result = run_agent(
        model,
        "ignored",
        "ignored",
        tools([]),
        budget=Budget(RunLimits(max_turns=2, max_cost_usd=0.10)),
        events=events,
        checkpoint=saved.append,
        resume=resume_at,
    )

    assert (result.status, result.answer, result.part) == (
        "completed",
        "Credited after approval.",
        2,
    )
    assert model.seen[0][-1] == decision  # it read the decision as the answer to its call
    assert result.turns == 1  # this part's own count
    assert result.events[0].seq == state.events_recorded + 1  # numbering carries on
    assert result.run_id == state.run_id
    assert [s.step for s in saved] == [2, 3]


def test_after_a_crash_an_unanswered_read_is_done_again():
    state = RunState(
        "R-2", 1, 2, "running", datetime.now(UTC), "system", "task",
        [UserMessage("task"), ToolCall("look", {})],
    )  # fmt: skip
    ran: list = []

    result = run_agent(
        ScriptedModel([FinalAnswer("Found 120.")]),
        "s",
        "t",
        tools(ran),
        permissions=hook([]),
        resume=replace(state, part=2, step=1),
    )

    assert ran == ["look"]
    assert result.answer == "Found 120."


def test_after_a_crash_an_unanswered_action_is_never_done_again():
    state = RunState(
        "R-3", 1, 2, "running", datetime.now(UTC), "system", "task",
        [UserMessage("task"), ToolCall("credit", {"amount": 50})],
    )  # fmt: skip
    ran: list = []
    model = ScriptedModel([])

    result = run_agent(
        model,
        "s",
        "t",
        tools(ran),
        permissions=hook([]),
        resume=replace(state, part=2, step=1),
    )

    assert ran == []
    assert model.seen == []
    assert (result.status, result.stop_reason) == ("stopped", "interrupted")
    assert "check the warehouse before doing it again" in result.handoff


# --- With the database: pausing, deciding, carrying on --------------------------------------------

ADJUST = ToolCall(
    "create_adjustment",
    {
        "sku": "SWG-TENT-2P",
        "location": "B-01-01",
        "change": -12,
        "reason_code": "recount_confirmed",
    },
)


@pytest.fixture
def paused_run(warehouse_conn, agent_conn, actor_conn, approvals):
    """A real inventory run that asks for a $1,068 adjustment and pauses on it."""
    exception_number = INVENTORY.load(warehouse_conn, SCENARIOS["05-operations-manager"])
    record = load_exception(agent_conn, exception_number)
    model = ScriptedModel([ToolCall("get_inventory", {"sku": "SWG-TENT-2P"}), ADJUST])
    result = investigate(
        record,
        model,
        agent_conn,
        ledger=RunLedger(approvals.conn),
        actor_conn=actor_conn,
        approvals=approvals,
    )
    return result


def on_hand(conn) -> int:
    return conn.execute(
        "SELECT on_hand FROM inventory WHERE sku = 'SWG-TENT-2P' AND location = 'B-01-01'"
    ).fetchone()[0]


def ledger_rows(conn, run_id):
    return conn.execute(
        "SELECT part, status, stop_reason, turns FROM dockhand.agent_runs WHERE run_id = %s "
        "ORDER BY part",
        (run_id,),
    ).fetchall()


def test_a_held_adjustment_pauses_the_run_and_saves_it(paused_run, warehouse_conn, approvals):
    saved = CheckpointStore(approvals.conn).latest(paused_run.run_id)

    assert paused_run.status == "paused"
    assert (saved.state.status, saved.state.approval_number) == ("paused", "APR-000001")
    assert (saved.threepl_id, saved.brand_id, saved.agent) == (
        catalog.THREEPL_ID,
        "switchgrass",
        "inventory",
    )
    assert ledger_rows(warehouse_conn, paused_run.run_id) == [(1, "paused", "awaiting_approval", 2)]
    assert on_hand(warehouse_conn) == 40


def test_approving_runs_the_call_and_the_agent_finishes(
    paused_run, warehouse_conn, agent_conn, actor_conn, approvals
):
    model = ScriptedModel([FinalAnswer("Adjusted after approval.", {"action_status": "done"})])

    outcome, resumed = decide(
        approvals, "APR-000001", "approved", "Dana Ruiz", "", model, agent_conn, actor_conn
    )

    assert '"on_hand_after": 28' in outcome
    assert on_hand(warehouse_conn) == 28
    assert (resumed.status, resumed.part, resumed.run_id) == ("completed", 2, paused_run.run_id)
    told = model.seen[0][-1]
    assert told.output.startswith("A person (Dana Ruiz) approved approval request APR-000001")
    assert '"on_hand_after": 28' in told.output
    assert "create_adjustment" in model.tools_offered[0]  # it may check its work
    assert ledger_rows(warehouse_conn, paused_run.run_id) == [
        (1, "paused", "awaiting_approval", 2),
        (2, "completed", "final_answer", 1),
    ]
    events = EventStore(approvals.conn).events(paused_run.run_id)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))  # one unbroken trace
    resumed_event = next(e for e in events if e.kind == "run_resumed")
    assert (resumed_event.data["part"], resumed_event.data["decided_by"]) == (2, "Dana Ruiz")
    assert resumed_event.data["limits"]["max_turns"] == 2  # the resume allowance
    (costs,) = EventStore(approvals.conn).costs(
        catalog.THREEPL_ID,
        datetime.now(UTC) - timedelta(days=1),
        datetime.now(UTC) + timedelta(days=1),
    )
    assert costs.runs == 1  # two parts, one run


def test_rejecting_tells_the_agent_and_gives_it_no_tools(
    paused_run, warehouse_conn, agent_conn, actor_conn, approvals
):
    model = ScriptedModel([FinalAnswer("Rejected; a supervisor should recount.")])

    outcome, resumed = decide(
        approvals,
        "APR-000001",
        "rejected",
        "Dana Ruiz",
        "Found them",
        model,
        agent_conn,
        actor_conn,
    )

    assert outcome is None
    assert on_hand(warehouse_conn) == 40
    assert model.tools_offered == [[]]
    assert "rejected approval request APR-000001" in model.seen[0][-1].output
    assert "Their note: Found them" in model.seen[0][-1].output
    assert resumed.answer == "Rejected; a supervisor should recount."


def test_a_run_is_resumed_only_once(paused_run, agent_conn, actor_conn, approvals):
    model = ScriptedModel([FinalAnswer("Done.")])
    decide(approvals, "APR-000001", "approved", "Dana Ruiz", "", model, agent_conn, actor_conn)

    # Its newest checkpoint is no longer "paused", so there is nothing to carry on
    request = approvals.get("APR-000001")
    assert after_decision(request, model, agent_conn, actor_conn, approvals.conn) is None


def test_two_resumes_at_once_cannot_both_start(paused_run, agent_conn, actor_conn, approvals):
    store = CheckpointStore(approvals.conn)
    saved = store.latest(paused_run.run_id)
    # Another resume got there first and saved part 2's first step
    first = replace(saved.state, part=2, step=1, status="running")
    store.save(first, saved.threepl_id, saved.brand_id, saved.agent, saved.subject, saved.model)

    with pytest.raises(ResumeError, match="already being resumed"):
        carry_on(
            saved,
            ScriptedModel([]),
            agent_conn,
            actor_conn,
            approvals.conn,
            Budget(),
            reason="rejected",
            with_tools=False,
        )


@pytest.fixture
def crashed_run(warehouse_conn, agent_conn, actor_conn, approvals):
    """A real inventory run whose program dies on its second model call."""
    exception_number = INVENTORY.load(warehouse_conn, SCENARIOS["05-operations-manager"])
    record = load_exception(agent_conn, exception_number)
    model = ScriptedModel(
        [ToolCall("get_inventory", {"sku": "SWG-TENT-2P"}), RuntimeError("power cut")]
    )
    with pytest.raises(RuntimeError):
        investigate(
            record,
            model,
            agent_conn,
            ledger=RunLedger(approvals.conn),
            actor_conn=actor_conn,
            approvals=approvals,
        )
    (run_id,) = approvals.conn.execute(
        "SELECT DISTINCT run_id FROM dockhand.run_checkpoints"
    ).fetchone()
    return run_id


def test_a_crashed_run_carries_on_with_what_was_left(
    crashed_run, warehouse_conn, agent_conn, actor_conn, approvals
):
    later = datetime.now(UTC) + timedelta(minutes=10)
    model = ScriptedModel([FinalAnswer("Finished after the crash.")])

    result = after_crash(crashed_run, model, agent_conn, actor_conn, approvals.conn, now=later)

    assert (result.status, result.part) == ("completed", 2)
    assert "get_inventory" in model.seen[0][-1].tool  # it carries on after the lookup
    rows = ledger_rows(warehouse_conn, crashed_run)
    assert rows == [(1, "stopped", "crashed", 1), (2, "completed", "final_answer", 1)]
    resumed = CheckpointStore(approvals.conn).latest(crashed_run).state
    assert resumed.limits.max_turns == 4  # 5 turns, 1 used before the crash


def test_a_run_that_may_still_be_working_is_not_resumed(
    crashed_run, agent_conn, actor_conn, approvals
):
    with pytest.raises(ResumeError, match="may still be running"):
        after_crash(crashed_run, ScriptedModel([]), agent_conn, actor_conn, approvals.conn)


def test_a_paused_run_is_resumed_by_a_decision_not_as_a_crash(
    paused_run, agent_conn, actor_conn, approvals
):
    later = datetime.now(UTC) + timedelta(hours=3)
    with pytest.raises(ResumeError, match="waiting for a person's decision on APR-000001"):
        after_crash(
            paused_run.run_id, ScriptedModel([]), agent_conn, actor_conn, approvals.conn, now=later
        )


def test_checkpoints_cannot_be_changed_or_deleted(paused_run, approvals):
    conn = approvals.conn
    for statement in (
        "UPDATE dockhand.run_checkpoints SET status = 'ended'",
        "DELETE FROM dockhand.run_checkpoints",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute(statement)
