"""Component 1: the agent loop.

The loop is the heart of the harness. It gives the model a task, asks it what to do next,
runs the tool it asks for, adds the result to the conversation, and asks again, until the
model gives a final answer or the run reaches one of its limits.

Three ideas shape the code:

- The model has no memory. Every turn, the loop sends it the conversation so far.
- The model only suggests. It returns an action (a tool request or a final answer); the
  loop decides whether and how to carry it out.
- The loop does not know which model it talks to. It depends on the small `Model`
  interface (conversation.py), so the Claude Code client, an API client, or a scripted fake
  for tests all plug in the same way.

Two components shape each turn:

- The context manager (component 4, context.py) decides what the model reads: the agent's
  instructions plus knowledge retrieved for this run, and a copy of the conversation
  trimmed to fit a budget. The loop's own conversation stays complete: it is the record.
- The budget (component 5, budgets.py) decides whether the turn happens at all: normally,
  as a last turn with no tools, or not, in which case the run stops and the harness writes
  a handoff summary for a person.

- Error handling (component 6, errors.py) makes sure no failure crashes the run. A failing
  tool is retried if the failure may pass, and otherwise the model gets an error result. An
  unusable model reply gets one repair turn. Tools failing again and again, or a model that
  cannot be reached, stop the run with a handoff, so the run is still recorded.

Before each tool call, the permission hook (component 7) decides whether it may run.

Every step is emitted to the event stream (component 8, events.py) as it happens: the
knowledge retrieved, each model call, each tool request, permission decision and result,
harness notes, and how the run ended. The stream is the run's audit trail.

A tool marked `ends_run` finishes the run when it succeeds: that is how an agent hands its
work to another agent or a person (component 10, sub-agents).

Before a final answer is accepted, the agent's own check (checks.py), if it has one,
compares the answer's findings with trusted records, and for an agent given knowledge the
harness checks that every source it cites was one of the excerpts it was given (checked
citations, decision 0042). A mismatch gets one correction turn; an answer that still fails
ends the run as "check_failed", so a person knows to look.

After every step the run's state is saved (component 9, state.py), so a run can pause when
a tool call is held for a person and carry on after their decision, or carry on after a
crash. The loop always looks at the last entry of the conversation to decide what to do: a
tool call with no result yet means "run that tool", anything else means "ask the model".
That is what lets a resumed run pick up exactly where it stopped.
"""

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from dockhand.harness.budgets import WIND_DOWN_NOTE, Budget, StopReason, handoff_summary
from dockhand.harness.checks import (
    CHECK_NOTE,
    AnswerCheck,
    citation_problems,
    describe_problems,
)
from dockhand.harness.context import ContextManager, ContextReport, Snippet
from dockhand.harness.conversation import (
    Action,
    Entry,
    FinalAnswer,
    HarnessNote,
    MalformedReply,
    Model,
    ModelCall,
    ModelError,
    OutOfTime,
    Summary,
    Tool,
    ToolCall,
    ToolInputError,
    ToolResult,
    UserMessage,
)
from dockhand.harness.errors import REPAIR_NOTE, ErrorPolicy, run_tool
from dockhand.harness.events import Event, EventStream, capped
from dockhand.harness.permissions import Decision, PermissionHook, load_policy
from dockhand.harness.state import Checkpoint, RunState, RunStatus

logger = logging.getLogger(__name__)

# The conversation types moved to conversation.py; these names are re-exported so existing
# imports from dockhand.harness.loop keep working.
__all__ = [
    "Action",
    "Entry",
    "FinalAnswer",
    "HarnessNote",
    "Model",
    "RunResult",
    "Summary",
    "Tool",
    "ToolCall",
    "ToolInputError",
    "ToolResult",
    "UserMessage",
    "run_agent",
]


# --- The run and its result ----------------------------------------------------------------


@dataclass
class RunResult:
    """How a run ended and everything that happened in it.

    status: "completed" if the agent gave an answer, "stopped" if a limit or a failure ended
        the run, "paused" if a tool call is waiting for a person's decision (component 9).
    stop_reason: why it ended. "wound_down" means the agent answered on a last turn forced
        by its budget, so the answer may be incomplete and should be reviewed.
    findings: the structured facts the agent gave with its answer, if any (evals check
        them).
    handoff: for a stopped run, the harness's summary for the person taking over.
    conversation: the full record, never trimmed.
    system_prompt: the instructions the model actually read, including retrieved knowledge.
    knowledge: the snippets retrieved for this run (for the audit trail in Phase 3). Empty
        for a resumed part, which searches nothing.
    knowledge_sources: the labels of the excerpts the run was given, for every part, kept
        in the run's saved state (checked citations, decision 0042). None for a run saved
        before that, whose sources were not kept.
    knowledge_failed: the knowledge search failed and the run went ahead without it.
    context_reports: one per turn, saying how big the context was and what was shrunk.
    tokens, cost_usd, seconds: what the run used (dollars are API-equivalent).
    decisions: the permission hook's decision for each tool call (component 7).
    run_id, events: the run's id and every step it took, in order (component 8). For a
        resumed run, the events are this part's only.
    part: which part of the run this was: 1, then one more each time it resumes.
    check_problems: what the agent's check found wrong with the answer it ended with (empty
        if it passed or there is no check). Not empty means stop reason "check_failed".
    approval_number: for a paused run, the approval request it is waiting for.
    turns, tokens, cost_usd, seconds: for this part of the run.
    """

    status: Literal["completed", "stopped", "paused"]
    stop_reason: StopReason
    answer: str | None
    turns: int
    findings: dict[str, Any] | None = None
    handoff: str | None = None
    conversation: list[Entry] = field(default_factory=list)
    system_prompt: str = ""
    knowledge: list[Snippet] = field(default_factory=list)
    knowledge_sources: list[str] | None = None
    knowledge_failed: bool = False
    context_reports: list[ContextReport] = field(default_factory=list)
    tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    decisions: list[Decision] = field(default_factory=list)  # component 7, one per tool call
    run_id: str = ""
    events: list[Event] = field(default_factory=list)  # component 8
    part: int = 1  # component 9
    approval_number: str | None = None
    check_problems: list[str] = field(default_factory=list)


def run_agent(
    model: Model,
    system: str,
    task: str,
    tools: list[Tool],
    context: ContextManager | None = None,
    budget: Budget | None = None,
    errors: ErrorPolicy | None = None,
    permissions: PermissionHook | None = None,
    events: EventStream | None = None,
    checkpoint: Checkpoint | None = None,
    resume: RunState | None = None,
    check: AnswerCheck | None = None,
    check_sources: bool = False,
) -> RunResult:
    """Run one agent from a task to a final answer, or until a limit stops it.

    system: the agent's instructions (who it is, how to work).
    task: what this run is about, for example one exception to investigate.
    context: decides what the model reads each turn (component 4). The default retrieves
        no knowledge and only trims if the conversation outgrows the default budget.
    budget: the run's limits (component 5). The default uses the demo limits.
    errors: how hard to try before giving up on a failure (component 6).
    permissions: the permission hooks (component 7). The default applies the default
        policy with every action switched off. There is no way to run without a policy.
    events: where the run's steps are recorded (component 8). The default keeps them in
        memory only.
    checkpoint: where the run's state is saved after every step (component 9). Without it,
        nothing is saved and the run cannot pause: a call held for a person is only
        described to the model, as before.
    resume: a saved state to carry on from instead of starting (component 9). Its system
        prompt and conversation are used as saved; `system` and `task` are ignored. The
        caller gives this part its own budget and adds the answer to a held call first.
    check: the agent's check of its final answer against trusted records (checks.py). The
        default accepts any answer.
    check_sources: check that every source the final answer cites was among the knowledge
        excerpts this run was given (checked citations, decision 0042). Its problems join
        the agent's own check's, with the same one correction turn.
    """
    context = context or ContextManager()
    budget = budget or Budget()
    errors = errors or ErrorPolicy()
    permissions = permissions or PermissionHook(load_policy())
    events = events or EventStream()
    tools_by_name = {tool.name: tool for tool in tools}

    if resume is None:
        part, step, started_at = 1, 0, datetime.now(UTC)
        conversation: list[Entry] = [UserMessage(task)]
        failures_in_row = 0  # tool error results since the last success
        repairs_left = errors.repair_attempts
        checks_left = 1  # correction turns for an answer that fails its check
        # Once per run: retrieve knowledge for this task and build the system prompt
        system_prompt = context.system_prompt(system, task)
        sources: list[str] | None = [snippet.source for snippet in context.snippets]
        events.emit(
            "knowledge_retrieved",
            sources=[snippet.source for snippet in context.snippets],
            failed=context.retrieval_failed,
        )
    else:
        # Component 9: carry on from where the run was, exactly as it was
        part, step, started_at = resume.part, resume.step, resume.started_at
        conversation = list(resume.conversation)
        failures_in_row = resume.failures_in_row
        repairs_left = resume.repairs_left
        checks_left = resume.checks_left
        task, system_prompt = resume.task, resume.system_prompt
        sources = resume.sources

    def record_calls(calls: list[ModelCall], purpose: str) -> None:
        """Count model calls against the budget, and record each one as an event."""
        budget.record(calls)
        for call in calls:
            events.emit(
                "model_call",
                purpose=purpose,  # "turn", or "context" for a summary of earlier turns
                turn=budget.turns,
                input_tokens=call.input_tokens,
                output_tokens=call.output_tokens,
                cache_read_tokens=call.cache_read_tokens,
                cache_write_tokens=call.cache_write_tokens,
                total_tokens=call.total_tokens,
                cost_usd=call.api_equivalent_cost_usd,
                duration_ms=call.duration_ms,
                # Model routing (decision 0027): which model answered, and the client's own
                # cost figure beside ours
                model=call.model or None,
                reported_cost_usd=call.reported_cost_usd,
            )

    def note(text: str, why: str) -> HarnessNote:
        events.emit("harness_note", why=why, text=text)
        return HarnessNote(text)

    def save(status: RunStatus, approval_number: str | None = None) -> None:
        """Component 9: save everything needed to carry on from here (a checkpoint)."""
        nonlocal step
        if checkpoint is None:
            return
        step += 1
        state = RunState(
            run_id=events.run_id,
            part=part,
            step=step,
            status=status,
            started_at=started_at,
            system_prompt=system_prompt,
            task=task,
            conversation=list(conversation),
            limits=budget.limits,
            turns=budget.turns,
            tokens=budget.tokens,
            cost_usd=budget.cost_usd,
            seconds=budget.seconds_used,
            failures_in_row=failures_in_row,
            repairs_left=repairs_left,
            checks_left=checks_left,
            events_recorded=events.recorded,
            approval_number=approval_number,
            sources=sources,
        )
        try:
            checkpoint(state)
        except Exception:
            # Like a failed event: logged, and the run goes on. The run just cannot be
            # resumed from this step.
            logger.exception("Could not save step %d of run %s", step, events.run_id)

    def result(**values: Any) -> RunResult:
        return RunResult(
            turns=budget.turns,
            conversation=conversation,
            system_prompt=system_prompt,
            knowledge=list(context.snippets),
            knowledge_sources=list(sources) if sources is not None else None,
            knowledge_failed=context.retrieval_failed,
            context_reports=list(context.reports),
            tokens=budget.tokens,
            cost_usd=budget.cost_usd,
            seconds=budget.seconds_used,
            decisions=list(permissions.decisions),
            run_id=events.run_id,
            events=list(events.events),
            part=part,
            **values,
        )

    check_problems: list[str] = []
    # Checked citations (decision 0042): the excerpts the answer's sources are checked
    # against. None means no citation check: not asked for, or a run saved before the
    # sources were kept in its state, which can't be checked fairly.
    cited_from = sources if check_sources else None

    def finish(
        answer: str | None = None,
        detail: str | None = None,
        findings: dict[str, Any] | None = None,
    ) -> RunResult:
        nonlocal check_problems
        if answer is None:
            # An answer that failed its check stays in the conversation while the agent gets
            # its correction turn. If that turn never brings an answer (a limit, a failure),
            # the run ends with the failed one, flagged. The conversation is saved after
            # every step, so this holds even if the run paused and resumed in between.
            earlier = last_answer(conversation)
            if earlier is not None:
                answer, findings = earlier.text, earlier.findings
                budget.stop_reason = "check_failed"
                if not check_problems:  # found in an earlier part of the run
                    check_problems = recheck(check, earlier, conversation, cited_from)
        stopped = answer is None
        stop_reason = budget.stop_reason or "final_answer"
        events.emit(
            "run_ended",
            status="stopped" if stopped else "completed",
            stop_reason=stop_reason,
            turns=budget.turns,
            tokens=budget.tokens,
            cost_usd=budget.cost_usd,
            seconds=round(budget.seconds_used, 3),
            answer=answer,
            findings=findings,
            detail=detail,
            check_problems=check_problems or None,
        )
        save("ended")
        return result(
            status="stopped" if stopped else "completed",
            stop_reason=stop_reason,
            answer=answer,
            findings=findings,
            handoff=handoff_summary(task, conversation, budget, detail) if stopped else None,
            check_problems=list(check_problems),
        )

    def pause(approval_number: str, tool: str) -> RunResult:
        """Component 9: stop here until a person decides on the held call. The held call
        stays the last entry, unanswered; the decision will be its answer."""
        events.emit(
            "run_paused",
            approval_number=approval_number,
            tool=tool,
            turns=budget.turns,
            tokens=budget.tokens,
            cost_usd=budget.cost_usd,
            seconds=round(budget.seconds_used, 3),
        )
        save("paused", approval_number)
        return result(
            status="paused",
            stop_reason="awaiting_approval",
            answer=None,
            approval_number=approval_number,
        )

    if resume is None:
        save("running")
    else:
        # A crashed run may have stopped between asking for a tool and recording its
        # result. A read is safe to do again. An action may or may not have happened, so
        # it is never redone: a person checks.
        pending = conversation[-1] if isinstance(conversation[-1], ToolCall) else None
        if pending is not None and permissions.tier(pending.tool) != "read":
            budget.stop_reason = "interrupted"
            return finish(detail=f"stopped while {pending.tool} was running")

    while True:
        # The conversation itself says where the run is. If its last entry is a tool call
        # with no result yet, run that tool. Otherwise ask the model what to do next.
        if isinstance(conversation[-1], ToolCall):
            call = conversation[-1]
            # Component 7: the pre-tool hook decides before any tool code runs. A blocked
            # call gets the hook's message instead of running.
            decided_before = len(permissions.decisions)
            started = time.monotonic()
            tool_result = permissions.before_tool(call, tools_by_name.get(call.tool))
            if len(permissions.decisions) > decided_before:
                made = permissions.decisions[-1]
                events.emit(
                    "permission_decision",
                    tool=made.tool,
                    outcome=made.outcome,
                    rule=made.rule,
                    reason=made.reason,
                    value_cents=made.value_cents,
                )
            if permissions.held is not None and checkpoint is not None:
                # Saved as an approval request: the run pauses until a person decides
                return pause(permissions.held, call.tool)
            ran = tool_result is None
            if tool_result is None:
                # Component 6: run the tool. Failures come back as error results.
                tool_result = run_tool(
                    call,
                    tools_by_name,
                    errors,
                    seconds_left=lambda: budget.seconds_left,
                    on_retry=lambda attempt, kind, tool=call.tool: events.emit(
                        "tool_retry", tool=tool, attempt=attempt, error_kind=kind
                    ),
                )
                permissions.after_tool(call, tool_result)
            events.emit(
                "tool_result",
                tool=call.tool,
                ran=ran,  # false: the permission hook gave this result instead
                is_error=tool_result.is_error,
                duration_ms=round((time.monotonic() - started) * 1000),
                **capped(tool_result.output),
            )
            conversation.append(tool_result)
            failures_in_row = failures_in_row + 1 if tool_result.is_error else 0
            save("running")
            if failures_in_row >= errors.max_tool_failures_in_row:
                # The agent is stuck on failing tools; more turns would only spend money
                budget.stop_reason = "tool_failures"
                return finish(detail=f"{failures_in_row} tool errors in a row")
            tool = tools_by_name.get(call.tool)
            if ran and not tool_result.is_error and tool is not None and tool.ends_run:
                # Component 10: the work was handed on, so this run is done. The tool's
                # result (what was handed to whom) is its answer.
                budget.stop_reason = "handed_off"
                return finish(tool_result.output)
            continue

        # The model remembers nothing, so it gets the conversation every turn: a copy, which
        # the context manager may trim or summarize. Any summary is a model call too, so it
        # counts against the budget.
        calls_before = len(model.calls)
        view = context.conversation_for_model(system_prompt, conversation, tools)
        record_calls(model.calls[calls_before:], "context")
        over_context = context.reports[-1].over_budget

        # Component 5: is there room for this turn?
        decision = budget.before_turn(over_context)
        if decision == "stop":
            return finish()
        turn_tools = tools
        if decision == "wind_down":
            # Last turn: no tools, so the only thing the model can do is answer
            last_turn = note(WIND_DOWN_NOTE, "wind_down")
            conversation.append(last_turn)
            view = [*view, last_turn]
            turn_tools = []

        calls_before = len(model.calls)
        try:
            action = model.next_action(
                system_prompt, view, turn_tools, seconds_left=budget.seconds_left
            )
        except OutOfTime:
            record_calls(model.calls[calls_before:], "turn")
            budget.stop_reason = "time_limit"
            return finish()
        except MalformedReply as error:
            # The model replied, and was paid for, but not with a usable action
            budget.turns += 1
            record_calls(model.calls[calls_before:], "turn")
            if repairs_left > 0:
                # A repair turn: tell it what was wrong (in the harness's own words) and
                # ask again. The budget still decides whether that turn can happen.
                repairs_left -= 1
                conversation.append(note(REPAIR_NOTE.format(problem=error), "repair"))
                save("running")
                continue
            budget.stop_reason = "model_error"
            return finish(detail=f"unusable reply: {error}")
        except ModelError as error:
            # Claude Code failed on every try (the model client already retried, with
            # pauses). Stop with a handoff instead of crashing, so the run is recorded.
            record_calls(model.calls[calls_before:], "turn")
            budget.stop_reason = "model_error"
            return finish(detail=str(error))
        budget.turns += 1
        record_calls(model.calls[calls_before:], "turn")
        conversation.append(action)
        save("running")

        if isinstance(action, FinalAnswer):
            # Self-verification: plain code compares the answer with trusted records
            check_problems, correctable = run_check(check, action, conversation, events, cited_from)
            if check_problems and correctable and checks_left > 0 and decision != "wind_down":
                # One correction turn, with the problems in the harness's own words. The
                # budget still decides whether that turn can happen.
                checks_left -= 1
                problems = describe_problems(check_problems)
                conversation.append(note(CHECK_NOTE.format(problems=problems), "check"))
                save("running")
                continue
            if check_problems:
                budget.stop_reason = "check_failed"
            elif decision == "wind_down":
                budget.stop_reason = "wound_down"
            return finish(action.text, findings=action.findings)

        events.emit("tool_requested", turn=budget.turns, tool=action.tool, input=action.input)
        if decision == "wind_down":
            # Asked for a tool on its last turn: nothing runs and the run stops
            budget.stop_reason = budget.wind_down_reason(over_context)
            return finish()
        if budget.exceeded():
            # That call used up a limit; the tool is not run, since nothing would follow it
            return finish()
        # The next time round, the loop runs the tool the model asked for


def run_check(
    check: AnswerCheck | None,
    answer: FinalAnswer,
    conversation: list[Entry],
    events: EventStream,
    cited_from: list[str] | None = None,
) -> tuple[list[str], bool]:
    """Self-verification: the agent's own check of a final answer, and checked citations.

    cited_from: the sources the run was given, if its citations are checked (decision
        0042); None checks none.

    Returns the problems found, and whether the agent could correct them. A check that
    crashes is a bug in our code, not the agent's mistake, so the agent gets no correction
    turn for it, but the answer is still flagged for a person.
    """
    if check is None and cited_from is None:
        return [], False
    try:
        problems, correctable = all_problems(check, answer, conversation, cited_from), True
    except Exception:
        logger.exception("The answer check failed to run")
        problems, correctable = ["the harness could not check this answer"], False
    events.emit("answer_checked", passed=not problems, problems=problems)
    return problems, correctable


def all_problems(
    check: AnswerCheck | None,
    answer: FinalAnswer,
    conversation: list[Entry],
    cited_from: list[str] | None,
) -> list[str]:
    """The agent's check's problems, then the citation check's, each said once."""
    problems = list(check(answer, conversation)) if check else []
    if cited_from is not None:
        problems += citation_problems(answer.findings, cited_from)
    return list(dict.fromkeys(problems))  # the same problem from both checks counts once


def last_answer(conversation: list[Entry]) -> FinalAnswer | None:
    """The latest final answer in the conversation, if any. A final answer only stays in a
    run's conversation when it failed its check, since a passing one ends the run."""
    for entry in reversed(conversation):
        if isinstance(entry, FinalAnswer):
            return entry
    return None


def recheck(
    check: AnswerCheck | None,
    answer: FinalAnswer,
    conversation: list[Entry],
    cited_from: list[str] | None = None,
) -> list[str]:
    """The problems with an answer checked in an earlier part of the run (checks are plain
    code, so checking again gives the same result). Without a check, the reason is generic."""
    try:
        problems = all_problems(check, answer, conversation, cited_from)
    except Exception:
        logger.exception("The answer check failed to run")
        problems = []
    return problems or ["the answer failed its check earlier in the run"]
