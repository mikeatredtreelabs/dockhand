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
Later components hook in here too: the event
stream (8).
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from dockhand.harness.budgets import WIND_DOWN_NOTE, Budget, StopReason, handoff_summary
from dockhand.harness.context import ContextManager, ContextReport, Snippet
from dockhand.harness.conversation import (
    Action,
    Entry,
    FinalAnswer,
    HarnessNote,
    MalformedReply,
    Model,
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
from dockhand.harness.permissions import Decision, PermissionHook, load_policy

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
        the run.
    stop_reason: why it ended. "wound_down" means the agent answered on a last turn forced
        by its budget, so the answer may be incomplete and should be reviewed.
    findings: the structured facts the agent gave with its answer, if any (evals check
        them).
    handoff: for a stopped run, the harness's summary for the person taking over.
    conversation: the full record, never trimmed.
    system_prompt: the instructions the model actually read, including retrieved knowledge.
    knowledge: the snippets retrieved for this run (for the audit trail in Phase 3).
    knowledge_failed: the knowledge search failed and the run went ahead without it.
    context_reports: one per turn, saying how big the context was and what was shrunk.
    tokens, cost_usd, seconds: what the run used (dollars are API-equivalent).
    """

    status: Literal["completed", "stopped"]
    stop_reason: StopReason
    answer: str | None
    turns: int
    findings: dict[str, Any] | None = None
    handoff: str | None = None
    conversation: list[Entry] = field(default_factory=list)
    system_prompt: str = ""
    knowledge: list[Snippet] = field(default_factory=list)
    knowledge_failed: bool = False
    context_reports: list[ContextReport] = field(default_factory=list)
    tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    decisions: list[Decision] = field(default_factory=list)  # component 7, one per tool call


def run_agent(
    model: Model,
    system: str,
    task: str,
    tools: list[Tool],
    context: ContextManager | None = None,
    budget: Budget | None = None,
    errors: ErrorPolicy | None = None,
    permissions: PermissionHook | None = None,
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
    """
    context = context or ContextManager()
    budget = budget or Budget()
    errors = errors or ErrorPolicy()
    permissions = permissions or PermissionHook(load_policy())
    failures_in_row = 0  # tool error results since the last success
    repairs_left = errors.repair_attempts
    tools_by_name = {tool.name: tool for tool in tools}
    conversation: list[Entry] = [UserMessage(task)]

    # Once per run: retrieve knowledge for this task and build the system prompt
    system_prompt = context.system_prompt(system, task)

    def finish(
        answer: str | None = None,
        detail: str | None = None,
        findings: dict[str, Any] | None = None,
    ) -> RunResult:
        stopped = answer is None
        return RunResult(
            status="stopped" if stopped else "completed",
            stop_reason=budget.stop_reason or "final_answer",
            answer=answer,
            turns=budget.turns,
            findings=findings,
            handoff=handoff_summary(task, conversation, budget, detail) if stopped else None,
            conversation=conversation,
            system_prompt=system_prompt,
            knowledge=list(context.snippets),
            knowledge_failed=context.retrieval_failed,
            context_reports=list(context.reports),
            tokens=budget.tokens,
            cost_usd=budget.cost_usd,
            seconds=budget.seconds_used,
            decisions=list(permissions.decisions),
        )

    while True:
        # The model remembers nothing, so it gets the conversation every turn: a copy, which
        # the context manager may trim or summarize. Any summary is a model call too, so it
        # counts against the budget.
        calls_before = len(model.calls)
        view = context.conversation_for_model(system_prompt, conversation, tools)
        budget.record(model.calls[calls_before:])
        over_context = context.reports[-1].over_budget

        # Component 5: is there room for this turn?
        decision = budget.before_turn(over_context)
        if decision == "stop":
            return finish()
        turn_tools = tools
        if decision == "wind_down":
            # Last turn: no tools, so the only thing the model can do is answer
            note = HarnessNote(WIND_DOWN_NOTE)
            conversation.append(note)
            view = [*view, note]
            turn_tools = []

        calls_before = len(model.calls)
        try:
            action = model.next_action(
                system_prompt, view, turn_tools, seconds_left=budget.seconds_left
            )
        except OutOfTime:
            budget.record(model.calls[calls_before:])
            budget.stop_reason = "time_limit"
            return finish()
        except MalformedReply as error:
            # The model replied, and was paid for, but not with a usable action
            budget.turns += 1
            budget.record(model.calls[calls_before:])
            if repairs_left > 0:
                # A repair turn: tell it what was wrong (in the harness's own words) and
                # ask again. The budget still decides whether that turn can happen.
                repairs_left -= 1
                conversation.append(HarnessNote(REPAIR_NOTE.format(problem=error)))
                continue
            budget.stop_reason = "model_error"
            return finish(detail=f"unusable reply: {error}")
        except ModelError as error:
            # Claude Code failed on every try (the model client already retried, with
            # pauses). Stop with a handoff instead of crashing, so the run is recorded.
            budget.record(model.calls[calls_before:])
            budget.stop_reason = "model_error"
            return finish(detail=str(error))
        budget.turns += 1
        budget.record(model.calls[calls_before:])
        conversation.append(action)

        if isinstance(action, FinalAnswer):
            if decision == "wind_down":
                budget.stop_reason = "wound_down"
            return finish(action.text, findings=action.findings)

        if decision == "wind_down":
            # Asked for a tool on its last turn: nothing runs and the run stops
            budget.stop_reason = budget.wind_down_reason(over_context)
            return finish()
        if budget.exceeded():
            # That call used up a limit; the tool is not run, since nothing would follow it
            return finish()

        # Component 7: the pre-tool hook decides before any tool code runs. A blocked or
        # held call gets the hook's message instead of running.
        result = permissions.before_tool(action, tools_by_name.get(action.tool))
        if result is None:
            # Component 6: run the tool. Failures come back as error results, never exceptions.
            result = run_tool(
                action, tools_by_name, errors, seconds_left=lambda: budget.seconds_left
            )
            permissions.after_tool(action, result)
        conversation.append(result)
        failures_in_row = failures_in_row + 1 if result.is_error else 0
        if failures_in_row >= errors.max_tool_failures_in_row:
            # The agent is stuck on failing tools; more turns would only spend money
            budget.stop_reason = "tool_failures"
            return finish(detail=f"{failures_in_row} tool errors in a row")
