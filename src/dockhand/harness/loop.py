"""Component 1: the agent loop.

The loop is the heart of the harness. It gives the model a task, asks it what to do next,
runs the tool it asks for, adds the result to the conversation, and asks again, until the
model gives a final answer or the run hits its turn limit.

Three ideas shape the code:

- The model has no memory. Every turn, the loop sends it the whole conversation so far.
- The model only suggests. It returns an action (a tool request or a final answer); the
  loop decides whether and how to carry it out.
- The loop does not know which model it talks to. It depends on the small `Model`
  interface below, so the Claude Code client, an API client, or a scripted fake for tests
  all plug in the same way.

Later components hook in here: tool input validation (3, built: see ToolInputError), turn
and cost budgets (5),
error handling (6), permission checks before each tool call (7) and the event stream (8).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

# --- What goes into the conversation ------------------------------------------------------


@dataclass(frozen=True)
class UserMessage:
    """The task the run was started with."""

    text: str


@dataclass(frozen=True)
class ToolCall:
    """The model asking for a tool to be run. Only a request until the loop acts on it."""

    tool: str
    input: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    """What a tool returned, or why it could not run. Sent back to the model as data."""

    tool: str
    output: str
    is_error: bool = False


@dataclass(frozen=True)
class FinalAnswer:
    """The model saying it is done, with its conclusion."""

    text: str


# What the model can reply with on each turn
Action = ToolCall | FinalAnswer

# One entry in the conversation the loop keeps and resends every turn
Entry = UserMessage | ToolCall | ToolResult | FinalAnswer


# --- Tools and the model, as the loop sees them -------------------------------------------


@dataclass(frozen=True)
class Tool:
    """A function the model may ask the loop to run.

    The model sees the name, description and input schema (a JSON Schema describing the
    input). `run` takes the model's input and returns text. If the input is not acceptable,
    `run` raises ToolInputError and the model is told why. The tool system (component 3,
    tools.py) builds these from tool specs, with validation and the run's scope built in.
    """

    name: str
    description: str
    run: Callable[[dict[str, Any]], str]
    input_schema: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )


class ToolInputError(Exception):
    """Raised by a tool when the model's input is not acceptable. Nothing has run."""


class Model(Protocol):
    """Anything that can decide the next action from the conversation so far."""

    def next_action(self, system: str, conversation: list[Entry], tools: list[Tool]) -> Action:
        """Return the next action. Must not change `conversation`."""
        ...


# --- The run and its result ----------------------------------------------------------------


@dataclass
class RunResult:
    """How a run ended and everything that happened in it."""

    status: Literal["completed", "max_turns"]
    answer: str | None
    turns: int
    conversation: list[Entry] = field(default_factory=list)


def run_agent(
    model: Model,
    system: str,
    task: str,
    tools: list[Tool],
    max_turns: int = 10,
) -> RunResult:
    """Run one agent from a task to a final answer.

    system: the agent's instructions (who it is, how to work).
    task: what this run is about, for example one exception to investigate.
    max_turns: a safety cap on model calls, so a confused model cannot loop forever.
        Component 5 replaces this with full turn, token and cost budgets.
    """
    tools_by_name = {tool.name: tool for tool in tools}
    conversation: list[Entry] = [UserMessage(task)]

    for turn in range(1, max_turns + 1):
        # The model sees everything so far; it remembers nothing between calls
        action = model.next_action(system, list(conversation), tools)
        conversation.append(action)

        if isinstance(action, FinalAnswer):
            return RunResult("completed", action.text, turn, conversation)

        conversation.append(_run_tool(action, tools_by_name))

    return RunResult("max_turns", None, max_turns, conversation)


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
