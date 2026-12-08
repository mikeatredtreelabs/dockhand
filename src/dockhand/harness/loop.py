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

Later components hook in here: error handling (6), permission checks before each tool call
(7) and the event stream (8).
"""

from dataclasses import dataclass, field
from typing import Literal

from dockhand.harness.budgets import WIND_DOWN_NOTE, Budget, StopReason, handoff_summary
from dockhand.harness.context import ContextManager, ContextReport, Snippet
from dockhand.harness.conversation import (
    Action,
    Entry,
    FinalAnswer,
    HarnessNote,
    Model,
    OutOfTime,
    Summary,
    Tool,
    ToolCall,
    ToolInputError,
    ToolResult,
    UserMessage,
)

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

    status: "completed" if the agent gave an answer, "stopped" if a limit ended the run.
    stop_reason: why it ended. "wound_down" means the agent answered on a last turn forced
        by its budget, so the answer may be incomplete and should be reviewed.
    handoff: for a stopped run, the harness's summary for the person taking over.
    conversation: the full record, never trimmed.
    system_prompt: the instructions the model actually read, including retrieved knowledge.
    knowledge: the snippets retrieved for this run (for the audit trail in Phase 3).
    context_reports: one per turn, saying how big the context was and what was shrunk.
    tokens, cost_usd, seconds: what the run used (dollars are API-equivalent).
    """

    status: Literal["completed", "stopped"]
    stop_reason: StopReason
    answer: str | None
    turns: int
    handoff: str | None = None
    conversation: list[Entry] = field(default_factory=list)
    system_prompt: str = ""
    knowledge: list[Snippet] = field(default_factory=list)
    context_reports: list[ContextReport] = field(default_factory=list)
    tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


def run_agent(
    model: Model,
    system: str,
    task: str,
    tools: list[Tool],
    context: ContextManager | None = None,
    budget: Budget | None = None,
) -> RunResult:
    """Run one agent from a task to a final answer, or until a limit stops it.

    system: the agent's instructions (who it is, how to work).
    task: what this run is about, for example one exception to investigate.
    context: decides what the model reads each turn (component 4). The default retrieves
        no knowledge and only trims if the conversation outgrows the default budget.
    budget: the run's limits (component 5). The default uses the demo limits.
    """
    context = context or ContextManager()
    budget = budget or Budget()
    tools_by_name = {tool.name: tool for tool in tools}
    conversation: list[Entry] = [UserMessage(task)]

    # Once per run: retrieve knowledge for this task and build the system prompt
    system_prompt = context.system_prompt(system, task)

    def finish(answer: str | None = None) -> RunResult:
        stopped = answer is None
        return RunResult(
            status="stopped" if stopped else "completed",
            stop_reason=budget.stop_reason or "final_answer",
            answer=answer,
            turns=budget.turns,
            handoff=handoff_summary(task, conversation, budget) if stopped else None,
            conversation=conversation,
            system_prompt=system_prompt,
            knowledge=list(context.snippets),
            context_reports=list(context.reports),
            tokens=budget.tokens,
            cost_usd=budget.cost_usd,
            seconds=budget.seconds_used,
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
        budget.turns += 1
        budget.record(model.calls[calls_before:])
        conversation.append(action)

        if isinstance(action, FinalAnswer):
            if decision == "wind_down":
                budget.stop_reason = "wound_down"
            return finish(action.text)

        if decision == "wind_down":
            # Asked for a tool on its last turn: nothing runs and the run stops
            budget.stop_reason = budget.wind_down_reason(over_context)
            return finish()
        if budget.exceeded():
            # That call used up a limit; the tool is not run, since nothing would follow it
            return finish()

        conversation.append(_run_tool(action, tools_by_name))


def _run_tool(call: ToolCall, tools_by_name: dict[str, Tool]) -> ToolResult:
    tool = tools_by_name.get(call.tool)
    if tool is None:
        # The model asked for something it was never given. Nothing runs; the model is told
        # so it can correct itself. (Component 7 makes "unknown means forbidden" a policy.)
        return ToolResult(call.tool, f"No tool named '{call.tool}' is available.", is_error=True)
    try:
        return ToolResult(call.tool, tool.run(call.input))
    except ToolInputError as error:
        # The input was refused before the tool did anything; the model can fix and retry
        return ToolResult(call.tool, f"Invalid input: {error}", is_error=True)
