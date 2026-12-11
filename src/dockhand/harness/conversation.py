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
    """The model saying it is done, with its conclusion.

    text: the conclusion, written for a person.
    findings: optional structured facts behind the conclusion, in a shape the agent's
        instructions describe (for the receiving agent: which SKUs are short, whether the
        brand must be told). Code can check them, which is how evals score an answer.
    """

    text: str
    findings: dict[str, Any] | None = None


@dataclass(frozen=True)
class Summary:
    """A short account of earlier turns, written when the context manager (component 4) has
    to shrink a long conversation. Only ever in the copy sent to the model, never in the
    run's own record."""

    text: str


@dataclass(frozen=True)
class HarnessNote:
    """A message from the harness itself, for example that the budget is nearly used up.
    Kept in the run's record, so it shows what the model was told and when."""

    text: str


# What the model can reply with on each turn
Action = ToolCall | FinalAnswer

# One entry in the conversation the loop keeps and resends every turn
Entry = UserMessage | ToolCall | ToolResult | FinalAnswer | Summary | HarnessNote


# --- Tools and the model, as the loop sees them -------------------------------------------


@dataclass(frozen=True)
class Tool:
    """A function the model may ask the loop to run.

    The model sees the name, description and input schema (a JSON Schema describing the
    input). `run` takes the model's input and returns text. If the input is not acceptable,
    `run` raises ToolInputError and the model is told why. The tool system (component 3,
    tools.py) builds these from tool specs, with validation and the run's scope built in.
    `check`, when given, returns the input's problems without running anything, so the
    permission hook (component 7) only ever judges well-formed requests.
    `ends_run`: a successful call finishes the run, with the tool's result as the answer.
    A hand-off to another agent works this way (component 10): once the work is handed
    on, this agent has nothing left to do.
    """

    name: str
    description: str
    run: Callable[[dict[str, Any]], str]
    input_schema: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    check: Callable[[dict[str, Any]], list[str]] | None = None
    ends_run: bool = False


class ToolInputError(Exception):
    """Raised by a tool when the model's input is not acceptable. Nothing has run."""


class TemporaryToolError(Exception):
    """Raised by a tool when the system behind it failed in a way that may pass, such as a
    lost database connection or a query that took too long. The harness retries the tool
    (component 6, errors.py). The message is for logs only; the model never sees it."""


class ModelError(Exception):
    """The model could not be called, or its reply could not be used."""


class MalformedReply(ModelError):
    """The model replied, but not with a usable action (for example "use a tool" without
    naming one). The call was made and paid for. The message says what was wrong in the
    harness's own words, so it is safe to show the model when asking it to try again."""


@dataclass(frozen=True)
class ModelCall:
    """What one model call used. Budgets (component 5) add these up; the event stream (8)
    will record them."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    # What the call would have cost on an API key. On the subscription nothing is billed.
    # With model routing, worked out from the routing policy's price list (decision 0027).
    api_equivalent_cost_usd: float
    duration_ms: int
    model: str = ""  # the model that answered, for example "claude-haiku-5-5"
    # The client's own figure for the same call, kept beside ours as a check; None if the
    # client reports none
    reported_cost_usd: float | None = None

    @property
    def total_tokens(self) -> int:
        """Every token the model read or wrote in this call, cached or not."""
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )


class OutOfTime(Exception):
    """Raised by a model when the run's time ran out before it could reply."""


class Model(Protocol):
    """Anything that can decide the next action from the conversation so far.

    calls: every call it has made, with what it used, so the harness can enforce budgets.
        A model that reports nothing here would make cost limits meaningless, so it is
        part of the interface, not an optional extra.
    """

    calls: list[ModelCall]

    def next_action(
        self,
        system: str,
        conversation: list[Entry],
        tools: list[Tool],
        seconds_left: float | None = None,
    ) -> Action:
        """Return the next action. Must not change `conversation`.

        seconds_left: how long the run has left; give up with OutOfTime after that.
        """
        ...
