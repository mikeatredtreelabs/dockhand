"""Component 5: stop conditions and budgets.

An agent keeps going until it decides it is done. A confused or stuck agent can loop, and
every turn costs money and time. This file holds the rules the harness enforces, in code,
for when a run has to stop whether the agent is finished or not.

A run has four limits: turns, tokens, dollars and time. Before every turn the loop asks the
budget where the run stands:

- go: plenty of room; the turn runs normally.
- wind down: close to a limit (the last allowed turn, or 80% of the tokens, dollars or
  time, or a conversation the context manager could not shrink enough). The model gets one
  last turn with no tools and is asked for its best answer.
- stop: a limit has been reached. No more model calls are made, and the harness writes a
  handoff summary for a person itself, so stopping costs nothing more.

The numbers come from the business: each 3PL's settings (Dockhand's `ai_budgets` table,
read by dockhand/runs). The harness only enforces whatever `RunLimits` it is given. That
keeps "who decides the limits" separate from "who enforces them".

Dollars are what each call would cost with an API key. On the subscription nothing is
billed, but the limits mean the same thing now as they will with real money.

A call's cost is only known after it returns, so a token or dollar limit can be overshot by
at most one model call (about $0.03 for the receiving agent). The wind-down at 80% usually
prevents that, but not when a limit is smaller than one call's cost plus the 20% margin.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from dockhand.harness.conversation import Entry, FinalAnswer, ModelCall, ToolCall, ToolResult

# Why a run ended
StopReason = Literal[
    "final_answer",  # the agent finished normally
    "wound_down",  # the agent answered on its last turn, under budget pressure
    "turn_limit",
    "token_limit",
    "cost_limit",
    "time_limit",
    "context_limit",  # the conversation could not be shrunk to fit, even on the last turn
    "monthly_budget",  # the 3PL's monthly AI budget is used up
    # Error handling (component 6, errors.py)
    "tool_failures",  # tools failed too many times in a row
    "model_error",  # the model could not be reached, or kept giving unusable replies
    # State and persistence (component 9, state.py)
    "awaiting_approval",  # paused: a tool call is waiting for a person's decision
    "interrupted",  # resumed after a crash that hit while an action was running
    "crashed",  # the program died partway; recorded when the run is resumed
    # Sub-agents (component 10)
    "handed_off",  # the agent handed the work to another agent or a person, which ends it
    # Self-verification (checks.py)
    "check_failed",  # the agent answered, but its findings did not match the records
]

# What the loop should do before the next turn
Decision = Literal["go", "wind_down", "stop"]

WIND_DOWN_NOTE = (
    "Your budget for this run is nearly used up. This is your last turn and no tools are "
    "available. Give your best final answer now from what you have found, and say clearly "
    "what is unfinished or unchecked."
)


@dataclass(frozen=True)
class RunLimits:
    """The most one run may use. Defaults are for the demo; each 3PL sets its own."""

    # 6 since decision 0037: the receiving agent's fourth lookup (get_history) left no turn
    # for a correction (self-verification) or a repair
    max_turns: int = 6
    # 90,000 tokens and $0.30 since decision 0032: a damage run that files a claim takes
    # 4 to 5 turns of about 17,000 tokens each (12 knowledge sections), so at 60,000 it
    # wound down before the claim
    max_tokens: int = 90_000
    max_cost_usd: float = 0.30
    max_seconds: float = 120
    # Share of a token, dollar or time limit at which the last turn begins
    wind_down_at: float = 0.8


@dataclass
class Budget:
    """Tracks one run's use against its limits. Create one per run.

    monthly_remaining_usd: what is left of the 3PL's monthly budget, if one applies. The run
        may not spend more than that, even if its own dollar limit is higher.
    """

    limits: RunLimits = field(default_factory=RunLimits)
    monthly_remaining_usd: float | None = None
    clock: Callable[[], float] = time.monotonic
    turns: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    started: float = 0.0
    stop_reason: StopReason | None = None

    def __post_init__(self) -> None:
        self.started = self.clock()

    @property
    def max_cost_usd(self) -> float:
        """The run's dollar limit, lowered to what is left of the month if that is less."""
        if self.monthly_remaining_usd is None:
            return self.limits.max_cost_usd
        return min(self.limits.max_cost_usd, self.monthly_remaining_usd)

    @property
    def seconds_used(self) -> float:
        return self.clock() - self.started

    @property
    def seconds_left(self) -> float:
        return max(0.0, self.limits.max_seconds - self.seconds_used)

    def record(self, calls: list[ModelCall]) -> None:
        """Add the model calls made during one turn (including any summary call)."""
        for call in calls:
            self.tokens += call.total_tokens
            self.cost_usd += call.api_equivalent_cost_usd

    def before_turn(self, context_over_budget: bool = False) -> Decision:
        """Decide whether the next turn runs normally, is the last one, or does not happen."""
        limits = self.limits
        if self.monthly_remaining_usd is not None and self.monthly_remaining_usd <= 0:
            return self._stop("monthly_budget")

        # Hard limits: reached already, so no more model calls
        if self.turns >= limits.max_turns:
            return self._stop("turn_limit")
        if self.exceeded():
            return "stop"

        # Soft limits: close enough that this should be the last turn
        near = limits.wind_down_at
        if (
            self.turns + 1 >= limits.max_turns
            or self.tokens >= near * limits.max_tokens
            or self.cost_usd >= near * self.max_cost_usd
            or self.seconds_used >= near * limits.max_seconds
            or context_over_budget
        ):
            return "wind_down"
        return "go"

    def exceeded(self) -> bool:
        """True if tokens, dollars or time are used up (and records which)."""
        if self.tokens >= self.limits.max_tokens:
            self.stop_reason = "token_limit"
        elif self.cost_usd >= self.max_cost_usd:
            self.stop_reason = "cost_limit"
        elif self.seconds_used >= self.limits.max_seconds:
            self.stop_reason = "time_limit"
        else:
            return False
        return True

    def wind_down_reason(self, context_over_budget: bool = False) -> StopReason:
        """Which limit caused a wind-down; used if the agent still does not answer."""
        limits, near = self.limits, self.limits.wind_down_at
        if self.cost_usd >= near * self.max_cost_usd:
            return "cost_limit"
        if self.tokens >= near * limits.max_tokens:
            return "token_limit"
        if self.seconds_used >= near * limits.max_seconds:
            return "time_limit"
        if context_over_budget:
            return "context_limit"
        return "turn_limit"

    def _stop(self, reason: StopReason) -> Decision:
        self.stop_reason = reason
        return "stop"


# --- The handoff -------------------------------------------------------------------------

REASON_TEXT: dict[str, str] = {
    "turn_limit": "turn limit ({max_turns} turns) reached",
    "token_limit": "token limit ({max_tokens:,} tokens) reached",
    "cost_limit": "dollar limit (${max_cost:.2f}) reached",
    "time_limit": "time limit ({max_seconds:.0f} s) reached",
    "context_limit": "the conversation could not be shrunk to fit its context budget",
    "monthly_budget": "the 3PL's monthly AI budget is used up",
    "tool_failures": "tools failed too many times in a row",
    "model_error": "the model could not be used",
    "interrupted": (
        "the run was interrupted while an action was running, so the harness cannot tell "
        "whether it took effect; check the warehouse before doing it again"
    ),
    "crashed": "the program stopped partway through the run",
}


def handoff_summary(
    task: str, conversation: list[Entry], budget: Budget, detail: str | None = None
) -> str:
    """A summary for the person taking over a stopped run, written by the harness itself.

    No model call: the budget may already be spent, or the model may be unreachable, and
    this must never fail.
    detail: more about why the run stopped, for a person (for example the model client's
        error). Goes in the handoff only, never to the model.
    """
    reason = REASON_TEXT[budget.stop_reason or "turn_limit"].format(
        max_turns=budget.limits.max_turns,
        max_tokens=budget.limits.max_tokens,
        max_cost=budget.max_cost_usd,
        max_seconds=budget.limits.max_seconds,
    )
    if budget.stop_reason == "cost_limit" and budget.max_cost_usd < budget.limits.max_cost_usd:
        reason += ", all that was left of the 3PL's monthly budget"
    if detail:
        reason += f" ({detail[:300]})"
    done = [
        f"{entry.tool}({', '.join(str(v) for v in entry.input.values())})"
        for entry in conversation
        if isinstance(entry, ToolCall)
    ]
    errors = sum(1 for e in conversation if isinstance(e, ToolResult) and e.is_error)
    answered = any(isinstance(entry, FinalAnswer) for entry in conversation)
    lines = [
        f"Stopped: {reason} after {budget.turns} turns, {budget.seconds_used:.0f} s, "
        f"${budget.cost_usd:.2f} API-equivalent.",
        f"Task: {task}",
        "Done so far: " + (", ".join(done) if done else "no tools were called."),
    ]
    if errors:
        lines.append(f"Tool errors: {errors}.")
    lines.append("Not done: " + ("see the agent's answer." if answered else "no proposal."))
    lines.append("Needs: a person to review this exception.")
    return "\n".join(lines)
