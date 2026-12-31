"""Component 9: state and persistence.

A run's state is everything the loop needs to carry on from where it was: the conversation
so far, the instructions the model read, what this part of the run has used, and the error
counters. The loop saves it after every step (a checkpoint), through a function it is
given, the same way it hands events to sinks. This file defines the state and how it turns
into JSON and back; where it is stored is not the harness's business (dockhand/runs).

Resuming is simpler than it sounds because the model remembers nothing between calls: the
loop already sends the whole conversation every turn. To continue a run, load the saved
conversation and ask the model again. There is no session to restore anywhere else.

A run can be continued in two cases:

- It paused: the permission hook held a tool call for a person (component 7). A person's
  decision resumes it, with the decision as the answer to that tool call.
- It crashed: the program died partway. Its last checkpoint is still there.

Each stretch of a run between pauses is a part (1, 2, ...), with its own budget.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Any, Literal

from dockhand.harness.budgets import RunLimits
from dockhand.harness.conversation import (
    Entry,
    FinalAnswer,
    HarnessNote,
    ToolCall,
    ToolResult,
    UserMessage,
)

# running: the loop is working on it (or crashed while it was)
# paused: waiting for a person's decision on a held tool call
# ended: finished, however it ended; nothing more will happen
RunStatus = Literal["running", "paused", "ended"]


@dataclass
class RunState:
    """Everything needed to continue a run, as of one checkpoint.

    part: which stretch of the run this is: 1, then one more each time it is resumed.
    step: the checkpoint's number within the part, so two resumes of the same run cannot
        both start (the store refuses a second step 1 for the same part).
    started_at: when this part started.
    system_prompt: exactly what the model read, including the knowledge retrieved at the
        start, so a resumed run sees the same instructions, not today's.
    turns, tokens, cost_usd, seconds: what this part has used, against `limits`.
    failures_in_row, repairs_left: error handling's counters (component 6).
    checks_left: correction turns left for an answer that fails its check (checks.py).
    events_recorded: events emitted so far in the whole run, so a resumed part's events
        carry on numbering where the last part stopped.
    approval_number: for a paused run, the request it waits for.
    sources: the labels of the knowledge excerpts in the system prompt, so a resumed run
        checks citations against what the run was given (decision 0042). None in a state
        saved before they were kept.
    """

    run_id: str
    part: int
    step: int
    status: RunStatus
    started_at: datetime
    system_prompt: str
    task: str
    conversation: list[Entry]
    limits: RunLimits = field(default_factory=RunLimits)
    turns: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    failures_in_row: int = 0
    repairs_left: int = 1
    checks_left: int = 1
    events_recorded: int = 0
    approval_number: str | None = None
    sources: list[str] | None = None

    @property
    def unanswered_call(self) -> ToolCall | None:
        """The tool call the run stopped on, if its last entry is one with no result yet.

        A paused run always has one (the held call). A crashed run has one if it died
        between asking for a tool and recording what the tool returned.
        """
        last = self.conversation[-1] if self.conversation else None
        return last if isinstance(last, ToolCall) else None

    def remaining_limits(self) -> RunLimits:
        """What is left of this part's limits: the budget for carrying on after a crash."""
        return RunLimits(
            max_turns=max(0, self.limits.max_turns - self.turns),
            max_tokens=max(0, self.limits.max_tokens - self.tokens),
            max_cost_usd=max(0.0, self.limits.max_cost_usd - self.cost_usd),
            max_seconds=max(0.0, self.limits.max_seconds - self.seconds),
            wind_down_at=self.limits.wind_down_at,
        )

    def to_json(self) -> dict[str, Any]:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["started_at"] = self.started_at.isoformat()
        data["conversation"] = [entry_to_json(entry) for entry in self.conversation]
        data["limits"] = asdict(self.limits)
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "RunState":
        values = dict(data)
        values["started_at"] = datetime.fromisoformat(data["started_at"])
        values["conversation"] = [entry_from_json(entry) for entry in data["conversation"]]
        values["limits"] = RunLimits(**data["limits"])
        return cls(**values)


# Where the loop saves the state after every step, for example a database table
Checkpoint = Callable[[RunState], None]


# --- Conversation entries as JSON ----------------------------------------------------------

# Each kind of entry the run's record can hold, by the name saved with it. A Summary is
# never in the record (only in the copy sent to the model), so it is not here.
ENTRY_TYPES: dict[str, type] = {
    "user_message": UserMessage,
    "tool_call": ToolCall,
    "tool_result": ToolResult,
    "final_answer": FinalAnswer,
    "harness_note": HarnessNote,
}
_TYPE_NAMES = {entry_type: name for name, entry_type in ENTRY_TYPES.items()}


def entry_to_json(entry: Entry) -> dict[str, Any]:
    """One conversation entry as JSON: its kind, then its fields."""
    name = _TYPE_NAMES.get(type(entry))
    if name is None:
        raise TypeError(f"A {type(entry).__name__} is not part of a run's record")
    return {"type": name, **asdict(entry)}


def entry_from_json(data: dict[str, Any]) -> Entry:
    """Turn saved JSON back into the entry it was. Unknown kinds are refused."""
    entry_type = ENTRY_TYPES.get(data.get("type", ""))
    if entry_type is None:
        raise ValueError(f"Unknown conversation entry type: {data.get('type')!r}")
    return entry_type(**{key: value for key, value in data.items() if key != "type"})
