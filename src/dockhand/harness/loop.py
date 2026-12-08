"""Component 1: the agent loop.

The loop is the heart of the harness. It gives the model a task, asks it what to do next,
runs the tool it asks for, adds the result to the conversation, and asks again, until the
model gives a final answer or the run hits its turn limit.

Three ideas shape the code:

- The model has no memory. Every turn, the loop sends it the conversation so far.
- The model only suggests. It returns an action (a tool request or a final answer); the
  loop decides whether and how to carry it out.
- The loop does not know which model it talks to. It depends on the small `Model`
  interface (conversation.py), so the Claude Code client, an API client, or a scripted fake
  for tests all plug in the same way.

The loop keeps the full conversation as the run's record. What the model reads each turn
is decided by the context manager (component 4, context.py): the agent's instructions plus
knowledge retrieved for this run, and a copy of the conversation trimmed to fit a budget.

Later components hook in here: turn and cost budgets (5), error handling (6), permission
checks before each tool call (7) and the event stream (8).
"""

from dataclasses import dataclass, field
from typing import Literal

from dockhand.harness.context import ContextManager, ContextReport, Snippet
from dockhand.harness.conversation import (
    Action,
    Entry,
    FinalAnswer,
    Model,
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

    conversation: the full record, never trimmed.
    system_prompt: the instructions the model actually read, including retrieved knowledge.
    knowledge: the snippets retrieved for this run (for the audit trail in Phase 3).
    context_reports: one per turn, saying how big the context was and what was shrunk.
    """

    status: Literal["completed", "max_turns"]
    answer: str | None
    turns: int
    conversation: list[Entry] = field(default_factory=list)
    system_prompt: str = ""
    knowledge: list[Snippet] = field(default_factory=list)
    context_reports: list[ContextReport] = field(default_factory=list)


def run_agent(
    model: Model,
    system: str,
    task: str,
    tools: list[Tool],
    max_turns: int = 10,
    context: ContextManager | None = None,
) -> RunResult:
    """Run one agent from a task to a final answer.

    system: the agent's instructions (who it is, how to work).
    task: what this run is about, for example one exception to investigate.
    max_turns: a safety cap on model calls, so a confused model cannot loop forever.
        Component 5 replaces this with full turn, token and cost budgets.
    context: decides what the model reads each turn (component 4). The default retrieves
        no knowledge and only trims if the conversation outgrows the default budget.
    """
    context = context or ContextManager()
    tools_by_name = {tool.name: tool for tool in tools}
    conversation: list[Entry] = [UserMessage(task)]

    # Once per run: retrieve knowledge for this task and build the system prompt
    system_prompt = context.system_prompt(system, task)

    def result(status: Literal["completed", "max_turns"], answer: str | None, turns: int):
        return RunResult(
            status,
            answer,
            turns,
            conversation,
            system_prompt,
            list(context.snippets),
            list(context.reports),
        )

    for turn in range(1, max_turns + 1):
        # The model remembers nothing, so it gets the conversation every turn: a copy, which
        # the context manager may trim. The loop's own record stays complete.
        view = context.conversation_for_model(system_prompt, conversation, tools)
        action = model.next_action(system_prompt, view, tools)
        conversation.append(action)

        if isinstance(action, FinalAnswer):
            return result("completed", action.text, turn)

        conversation.append(_run_tool(action, tools_by_name))

    return result("max_turns", None, max_turns)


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
