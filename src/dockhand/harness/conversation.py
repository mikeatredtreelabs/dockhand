"""The harness's shared vocabulary: what a conversation is made of, and what a tool and a
model look like to the rest of the harness.

These used to live in loop.py. They moved here in Phase 2 because the context manager
(component 4) needs them too, and loop.py now uses the context manager; keeping them in
loop.py would make the two files import each other. loop.py still re-exports them, so
`from dockhand.harness.loop import ToolCall` keeps working.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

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


@dataclass(frozen=True)
class Summary:
    """A short account of earlier turns, written when the context manager (component 4) has
    to shrink a long conversation. Only ever in the copy sent to the model, never in the
    run's own record."""

    text: str


# What the model can reply with on each turn
Action = ToolCall | FinalAnswer

# One entry in the conversation the loop keeps and resends every turn
Entry = UserMessage | ToolCall | ToolResult | FinalAnswer | Summary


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
