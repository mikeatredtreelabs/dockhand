"""Component 9: carrying on a saved run, after a person's decision or after a crash.

A run saves its state after every step (harness/state.py, runs/checkpoints.py). This file
picks a run up again from its newest checkpoint, in one of two cases:

- After a decision. The run paused because a tool call was held for a person. When they
  approve, the approval queue runs exactly the recorded call (approvals/store.py), and its
  result becomes the answer to that call. When they reject, the answer says so and the
  agent gets no tools: it can only write up the outcome, never try another way round.
  Either way this part of the run has its own small budget (the 3PL's resume limits,
  decision 0013), since the first part has usually used most of its own.
- After a crash. The program died and the run's newest checkpoint still says "running".
  It carries on with whatever was left of that part's budget. The crashed part is recorded
  in the ledger first, with what it had used by its last checkpoint. If it died while an
  action was running, the loop stops with a handoff instead of doing it again.

The run's scope (3PL, brand, exception) is worked out again from the exception record, as
when the run started, and must match the checkpoint. For the brand support agent, which
works a brand's message, it is worked out from the message record the same way. A resumed
run keeps its id: one run, one trace.
"""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import psycopg

from dockhand.agents.common import (
    AgentDefinition,
    all_tools,
    build_permissions,
    load_exception,
    load_scope,
)
from dockhand.agents.registry import ALL_AGENTS
from dockhand.approvals.store import ApprovalQueue, ApprovalRequest, approve, reject
from dockhand.events.store import EventStore
from dockhand.harness.budgets import Budget
from dockhand.harness.checks import AnswerCheck
from dockhand.harness.context import ContextManager, model_summarizer
from dockhand.harness.conversation import Model, ToolResult
from dockhand.harness.events import EventStream, capped
from dockhand.harness.loop import RunResult, run_agent
from dockhand.harness.permissions import load_policy
from dockhand.harness.routing import ModelRouter, RoutedModel
from dockhand.harness.state import RunState
from dockhand.harness.tools import RunScope
from dockhand.runs.checkpoints import CheckpointStore, SavedRun
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse.db import AgentConnection

AGENTS: dict[str, AgentDefinition] = ALL_AGENTS

# A run whose newest checkpoint is "running" counts as crashed once that checkpoint is
# older than the run's time limit plus this margin. Before that it may still be working.
STUCK_MARGIN = timedelta(seconds=60)

APPROVED = (
    "A person ({by}) approved approval request {number}, and the harness ran exactly the "
    "call you asked for. The tool returned: {result}"
)
REJECTED = (
    "A person ({by}) rejected approval request {number}, so nothing was changed.{note} No "
    "tools are available now. Give your final answer: say what was rejected, and what a "
    "person should do next."
)


class ResumeError(Exception):
    """A run that cannot be carried on: unknown, finished, waiting, or still running."""


Conn = psycopg.Connection | AgentConnection


def decide(
    queue: ApprovalQueue,
    approval_number: str,
    decision: str,
    decided_by: str,
    note: str,
    model: Model | ModelRouter,
    tools_conn: Conn,
    actor_conn: Conn,
) -> tuple[str | None, RunResult | None]:
    """Approve or reject a held call, then carry on the run that asked for it.

    Returns what the approved call did (None for a rejection), and the resumed run's result
    (None if the request has no saved run to carry on, for example one held before runs
    could pause). `queue` must use the recorder user's connection.
    """
    if decision == "approved":

        def tool_for(name: str, scope: RunScope):
            (tool,) = all_tools(tools_conn, actor_conn).bind(scope, [name])
            return tool

        outcome = approve(queue, approval_number, decided_by, note, load_policy(), tool_for)
    else:
        reject(queue, approval_number, decided_by, note)
        outcome = None
    request = queue.get(approval_number)
    resumed = after_decision(request, model, tools_conn, actor_conn, queue.conn)
    return outcome, resumed


def after_decision(
    request: ApprovalRequest,
    model: Model | ModelRouter,
    tools_conn: Conn,
    actor_conn: Conn,
    recorder: psycopg.Connection,
) -> RunResult | None:
    """Carry on the run that is paused on this (now decided) request, if there is one."""
    if request.decision is None:
        raise ResumeError(f"{request.approval_number} has not been decided yet.")
    checkpoints = CheckpointStore(recorder)
    saved = checkpoints.latest(request.run_id) if request.run_id else None
    if (
        saved is None
        or saved.state.status != "paused"
        or saved.state.approval_number != request.approval_number
    ):
        return None
    if (saved.threepl_id, saved.brand_id, saved.subject) != (
        request.threepl_id,
        request.brand_id,
        request.subject,
    ):
        raise ResumeError(f"{request.approval_number} does not belong to run {request.run_id}.")

    held = saved.state.unanswered_call
    if request.decision == "approved":
        text = APPROVED.format(
            by=request.decided_by, number=request.approval_number, result=request.result
        )
    else:
        note = f" Their note: {request.note}" if request.note else ""
        text = REJECTED.format(by=request.decided_by, number=request.approval_number, note=note)
    answer = ToolResult(held.tool if held else request.tool, text)

    ledger = RunLedger(recorder)
    budget = ledger.budget_for(saved.threepl_id, ledger.resume_limits(saved.threepl_id))
    return _carry_on(
        saved,
        model,
        tools_conn,
        actor_conn,
        recorder,
        budget,
        answer=answer,
        reason=request.decision,
        approval_number=request.approval_number,
        decided_by=request.decided_by,
        with_tools=request.decision == "approved",
    )


def after_crash(
    run_id: str,
    model: Model | ModelRouter,
    tools_conn: Conn,
    actor_conn: Conn,
    recorder: psycopg.Connection,
    now: datetime | None = None,
) -> RunResult:
    """Carry on a run that stopped partway because the program died."""
    checkpoints = CheckpointStore(recorder)
    saved = checkpoints.latest(run_id)
    if saved is None:
        raise ResumeError(f"Run {run_id} has no saved state.")
    state = saved.state
    if state.status == "ended":
        raise ResumeError(f"Run {run_id} has already finished.")
    if state.status == "paused":
        raise ResumeError(
            f"Run {run_id} is waiting for a person's decision on {state.approval_number}; "
            "approve or reject it to carry on."
        )
    if not is_stuck(saved, now):
        raise ResumeError(
            f"Run {run_id} saved a step at {saved.saved_at:%H:%M:%S} and may still be "
            "running. Try again after its time limit has passed."
        )

    ledger = RunLedger(recorder)
    # The crashed part never reached the ledger. Record what it had used by its last
    # checkpoint, so the month's spending stays right.
    ledger.record(
        RunResult(
            status="stopped",
            stop_reason="crashed",
            answer=None,
            turns=state.turns,
            tokens=state.tokens,
            cost_usd=state.cost_usd,
            run_id=state.run_id,
            part=state.part,
        ),
        threepl_id=saved.threepl_id,
        brand_id=saved.brand_id,
        agent=saved.agent,
        subject=saved.subject,
        model=saved.model,
        started_at=state.started_at,
    )
    budget = ledger.budget_for(saved.threepl_id, state.remaining_limits())
    return _carry_on(
        saved, model, tools_conn, actor_conn, recorder, budget, reason="crash", with_tools=True
    )


def is_stuck(saved: SavedRun, now: datetime | None = None) -> bool:
    """True if a "running" run has gone quiet for longer than it could still be working."""
    if saved.state.status != "running":
        return False
    now = now or datetime.now(UTC)
    quiet_for = now - saved.saved_at
    return quiet_for > timedelta(seconds=saved.state.limits.max_seconds) + STUCK_MARGIN


def answer_check(agent: AgentDefinition, conn: Conn, subject: str) -> AnswerCheck | None:
    """The agent's answer check, bound to its exception's record, as when the run started.
    Agents that work on a message or the whole warehouse have none."""
    if agent.check_answer is None or agent.works_on != "exception":
        return None
    return agent.answer_check(load_exception(conn, agent.exception_type, subject))


def _carry_on(
    saved: SavedRun,
    model: Model | ModelRouter,
    tools_conn: Conn,
    actor_conn: Conn,
    recorder: psycopg.Connection,
    budget: Budget,
    *,
    reason: str,
    with_tools: bool,
    answer: ToolResult | None = None,
    approval_number: str | None = None,
    decided_by: str | None = None,
) -> RunResult:
    agent = AGENTS.get(saved.agent)
    if agent is None:
        raise ResumeError(f"Unknown agent {saved.agent!r}.")
    # The scope comes from the exception (or message) record, as when the run started, and
    # must match
    try:
        scope = load_scope(agent, tools_conn, saved.subject)
    except LookupError as error:
        raise ResumeError(f"Run {saved.state.run_id}: {error}") from error
    if (scope.threepl_id, scope.brand_id) != (saved.threepl_id, saved.brand_id):
        raise ResumeError(f"Run {saved.state.run_id} does not match its subject's owner.")
    tools = all_tools(tools_conn, actor_conn).bind(scope, agent.tool_names) if with_tools else []

    # The new part's first checkpoint is saved before anything else happens. A second
    # resume of the same run would save the same part and step, and the database refuses
    # it, so only one can carry on.
    old = saved.state
    # Model routing (decision 0027): carry on on the model the run started on
    if isinstance(model, ModelRouter):
        model = model.for_resume(saved.agent, saved.model)
    model_name = str(getattr(model, "model", type(model).__name__))
    start = RunState(
        run_id=old.run_id,
        part=old.part + 1,
        step=1,
        status="running",
        started_at=datetime.now(UTC),
        system_prompt=old.system_prompt,
        task=old.task,
        conversation=[*old.conversation, *([answer] if answer else [])],
        limits=budget.limits,
        failures_in_row=old.failures_in_row,
        repairs_left=old.repairs_left,
        checks_left=old.checks_left,
        events_recorded=old.events_recorded + 1,  # the run_resumed event below
        sources=old.sources,  # checked citations: what the run was given (decision 0042)
    )
    checkpoints = CheckpointStore(recorder)
    owner = (saved.threepl_id, saved.brand_id, saved.agent, saved.subject, model_name)
    try:
        checkpoints.save(start, *owner)
    except psycopg.errors.UniqueViolation as error:
        raise ResumeError(f"Run {old.run_id} is already being resumed.") from error

    events = EventStream(run_id=old.run_id, recorded_before=old.events_recorded)
    events.sinks.append(EventStore(recorder).sink(saved.threepl_id, saved.brand_id))
    events.emit(
        "run_resumed",
        part=start.part,
        reason=reason,  # "approved", "rejected" or "crash"
        approval_number=approval_number,
        decided_by=decided_by,
        limits=asdict(budget.limits),
        **(capped(answer.output) if answer else {}),
    )
    if isinstance(model, RoutedModel):
        model.attach(events)

    approvals = ApprovalQueue(recorder)
    permissions = build_permissions(
        load_policy(), agent, scope, saved.subject, tools_conn, approvals, events
    )
    result = run_agent(
        model,
        agent.instructions,
        old.task,
        tools,
        # No new knowledge search: the saved system prompt already holds what was found
        context=ContextManager(summarize=model_summarizer(model)),
        budget=budget,
        permissions=permissions,
        events=events,
        checkpoint=checkpoints.saver(*owner),
        resume=start,
        check=answer_check(agent, tools_conn, saved.subject),
        check_sources=agent.checks_sources(),
    )
    RunLedger(recorder).record(
        result,
        threepl_id=saved.threepl_id,
        brand_id=saved.brand_id,
        agent=saved.agent,
        subject=saved.subject,
        model=model_name,
        started_at=start.started_at,
    )
    return result
