"""Component 8: the event stream.

An event is a small record of one step of a run: a model call, a tool request, a
permission decision, a tool result, the run ending. The harness emits one at each step, in
order, as it happens. Together they are the run's audit trail (what the agent saw, asked
for, was allowed to do and did) and the raw material for traces and cost reports.

The harness only emits events; where they go is plugged in from outside as "sinks", the way
the model client is. Every stream keeps its events in memory (tests and the terminal read
them from the run's result). The agents add a sink that saves each event in the database
as it happens (dockhand/events/store.py), so the steps of a run that goes wrong are already
saved.

Three rules:
- Only harness code emits events. What the model writes appears only as the content of its
  own request or answer.
- Raw error messages are never put in an event (they can contain SQL or data): a failure is
  recorded by its kind. The full details go to the log, as before (component 6).
- A sink that fails never stops a run. The event stays in memory and the failure is logged.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

logger = logging.getLogger(__name__)

EventKind = Literal[
    "run_started",
    "knowledge_retrieved",
    "model_call",
    "harness_note",
    "tool_requested",
    "permission_decision",
    "tool_retry",
    "tool_result",
    "approval_requested",
    "run_paused",  # component 9: waiting for a person's decision
    "run_resumed",  # component 9: carried on after a decision or a crash
    "run_ended",
    "message_routed",  # component 10: the harness sent the message to a person
    "handed_off",  # component 10: the specialist's run that took the message
    "handoff_refused",  # component 10: the chosen exception failed the second check
    "model_routed",  # model routing: which model the run starts on, and the rule that chose it
    "model_escalated",  # model routing: the run moved up a tier, and why
    "answer_checked",  # self-verification: the final answer checked against the records
]

# The most characters of a tool's result an event keeps (decision 0012). Enough for every
# current tool's result; a longer one is cut and marked.
RESULT_LIMIT = 4000


@dataclass(frozen=True)
class Event:
    """One step of one run."""

    run_id: str
    seq: int  # 1, 2, 3... in the order the steps happened
    kind: EventKind
    at: datetime
    data: dict[str, Any]


# Somewhere events go, for example a database table. Called once per event, in order.
Sink = Callable[[Event], None]


def new_run_id() -> str:
    """A short id for a run, for example R-3f9a1c2e7b04. 48 random bits: unique enough for
    one 3PL's runs, and the database refuses a repeat."""
    return f"R-{uuid.uuid4().hex[:12]}"


@dataclass
class EventStream:
    """The events of one run, and where they go.

    run_id: the run's id, shared by its events, its ledger row and its approval requests.
    sinks: where each event goes besides memory.
    recorded_before: for a resumed run (component 9), how many events its earlier parts
        recorded, so numbering carries on from there. `events` holds this part's only.
    """

    run_id: str = field(default_factory=new_run_id)
    sinks: list[Sink] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    recorded_before: int = 0

    @property
    def recorded(self) -> int:
        """Events recorded in the whole run so far, earlier parts included."""
        return self.recorded_before + len(self.events)

    def emit(self, kind: EventKind, **data: Any) -> Event:
        event = Event(self.run_id, self.recorded + 1, kind, datetime.now(UTC), data)
        self.events.append(event)
        for sink in self.sinks:
            try:
                sink(event)
            except Exception:
                # Recording must never stop the work it records
                logger.exception(
                    "Could not save event %d (%s) of run %s", event.seq, kind, self.run_id
                )
        return event

    def of_kind(self, kind: EventKind) -> list[Event]:
        return [event for event in self.events if event.kind == kind]


def capped(text: str, limit: int = RESULT_LIMIT) -> dict[str, Any]:
    """A tool result as an event keeps it: the text up to `limit` characters, and whether it
    was cut."""
    return {"output": text[:limit], "truncated": len(text) > limit, "length": len(text)}
