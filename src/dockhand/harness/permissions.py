"""Component 7: hooks and permissions.

The model only suggests tool calls; this is where the harness decides whether one may run.
A hook is code the harness runs at a fixed point. The pre-tool hook runs before every tool
call and looks the tool up in the policy file (`policies/default.toml`):

- read: run it.
- act_within_limits: run it if the 3PL has switched the action on and its value is under
  the 3PL's limit; otherwise hold it for a person's approval.
- act_with_approval: hold it for a person's approval.
- forbidden, or not in the policy at all: block it.

Three things are kept apart on purpose:
- The policy (which tier each tool is in, and why) belongs to the business. It is a file,
  so it changes without code changes.
- The 3PL's settings (which actions are on, the dollar limits) are the numbers. The same
  policy serves every 3PL with different numbers.
- The hook belongs to the harness. It only enforces; it has no opinion about which tools
  are risky.

The after-tool hook records what happened, so every decision is kept with the run: the
tool, the rule that matched, the outcome. The event stream (component 8) stores them as the
audit trail.

Nothing here depends on the model: it can ask for anything, and the hook decides before any
tool code runs.
"""

import hashlib
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from dockhand.harness.conversation import Tool, ToolCall, ToolResult

# The repository's policies folder: src/dockhand/harness/ -> the repository root
DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[3] / "policies" / "default.toml"

Tier = Literal["read", "act_within_limits", "act_with_approval", "forbidden"]
TIERS: tuple[Tier, ...] = ("read", "act_within_limits", "act_with_approval", "forbidden")
Outcome = Literal["allow", "block", "approval"]


@dataclass(frozen=True)
class Rule:
    """One tool's entry in the policy."""

    tool: str
    tier: Tier
    reason: str
    limit: str | None = None  # act_within_limits: the 3PL setting that caps its value


@dataclass(frozen=True)
class Policy:
    version: int
    rules: dict[str, Rule]
    source: str  # where it was read from, for the record
    fingerprint: str = ""  # a hash of the file, recorded with each run (component 8)


@dataclass(frozen=True)
class Settings:
    """One 3PL's numbers for the policy: which actions are on, and the dollar limits.

    The defaults switch every action off, so a 3PL that has not chosen gets read-only agents.
    """

    enabled_actions: frozenset[str] = frozenset()
    limits_cents: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    """What the pre-tool hook decided about one tool call, and what happened after."""

    tool: str
    outcome: Outcome
    rule: str  # the rule that matched, for example "get_order: read"
    reason: str  # why, in words a person (and the model) can read
    value_cents: int | None = None  # what the action is worth, when the rule has a limit
    tool_failed: bool | None = None  # set by the after-tool hook; None if it did not run


def fingerprint(content: bytes | str) -> str:
    """A short hash of some text: the same text always gives the same 12 characters, and any
    change gives different ones. Used to record which policy and instructions a run used."""
    if isinstance(content, str):
        content = content.encode("utf-8")
    return hashlib.sha256(content).hexdigest()[:12]


class PolicyError(Exception):
    """The policy file is missing something or has a mistake. Raised when it is loaded."""


def load_policy(path: Path = DEFAULT_POLICY_PATH) -> Policy:
    """Read a policy file and check every rule, so a mistake fails at start, not mid-run."""
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))
    if not isinstance(data.get("version"), int):
        raise PolicyError(f"{path.name}: needs a whole-number version")
    unknown = set(data) - {"version", "tools"}
    if unknown:
        raise PolicyError(f"{path.name}: unexpected keys {sorted(unknown)}")

    rules = {}
    for tool, entry in data.get("tools", {}).items():
        extra = set(entry) - {"tier", "reason", "limit"}
        if extra:
            raise PolicyError(f"{tool}: unexpected keys {sorted(extra)}")
        tier = entry.get("tier")
        if tier not in TIERS:
            raise PolicyError(f"{tool}: tier must be one of {', '.join(TIERS)}")
        reason = entry.get("reason", "").strip()
        if not reason:
            raise PolicyError(f"{tool}: every rule needs a reason")
        limit = entry.get("limit")
        if limit is not None and tier != "act_within_limits":
            raise PolicyError(f"{tool}: only act_within_limits rules take a limit")
        rules[tool] = Rule(tool, tier, reason, limit)
    return Policy(data["version"], rules, str(path), fingerprint(raw))


def decide(
    policy: Policy, settings: Settings, tool: str, value_cents: int | None = None
) -> Decision:
    """The pre-tool decision for one call. Pure: the same inputs give the same decision."""
    rule = policy.rules.get(tool)
    if rule is None:
        return Decision(tool, "block", "not in the policy", "No rule allows this tool.")
    label = f"{tool}: {rule.tier}"
    if rule.tier == "read":
        return Decision(tool, "allow", label, rule.reason)
    if rule.tier == "forbidden":
        return Decision(tool, "block", label, rule.reason)
    if rule.tier == "act_with_approval":
        return Decision(tool, "approval", label, rule.reason, value_cents)

    # act_within_limits: on for this 3PL, and under its limit, or a person decides
    if tool not in settings.enabled_actions:
        reason = "This 3PL has not switched this action on, so a person must approve it."
        return Decision(tool, "approval", label, reason, value_cents)
    if rule.limit is not None:
        limit_cents = settings.limits_cents.get(rule.limit)
        if limit_cents is None or value_cents is None:
            # No limit set, or no value worked out: never assume it is small
            reason = f"Its value could not be checked against {rule.limit}."
            return Decision(tool, "approval", label, reason, value_cents)
        if value_cents > limit_cents:
            reason = (
                f"${value_cents / 100:,.2f} is over this 3PL's {rule.limit} of "
                f"${limit_cents / 100:,.2f}."
            )
            return Decision(tool, "approval", label, reason, value_cents)
    return Decision(tool, "allow", label, rule.reason, value_cents)


# Works out what a call is worth in cents, from the database, never from the model's word.
# Returns None if it cannot tell.
Measure = Callable[[ToolCall], int | None]

# Records a call that needs a person's approval; returns the request's number.
RequestApproval = Callable[[ToolCall, Decision], str]

BLOCKED = "Not allowed: the harness's policy does not let agents use '{tool}'. {reason}"
HELD = "Held for a person's approval as {number}: {reason} Nothing was changed."
NO_APPROVALS = (
    "Not run: '{tool}' needs a person's approval ({reason}), and approvals are not set up "
    "for this run. Include it in your proposal instead."
)


class PermissionHook:
    """The pre- and after-tool hooks for one run.

    measures: for tools whose rule has a limit, how to work out a call's value.
    request_approval: records a call that needs approval. Without it, such calls are
        not run and the model is told to propose them instead.

    After `before_tool`, `held` is the approval request's number if the call was just held
    for a person. The loop then pauses the run there (component 9).
    """

    def __init__(
        self,
        policy: Policy,
        settings: Settings | None = None,
        measures: dict[str, Measure] | None = None,
        request_approval: RequestApproval | None = None,
    ):
        self.policy = policy
        self.settings = settings or Settings()
        self.measures = measures or {}
        self.request_approval = request_approval
        self.decisions: list[Decision] = []
        self._pending: int | None = None  # the decision for the call now running
        self.held: str | None = None  # the request number of the call just held

    def tier(self, tool: str) -> Tier:
        """The tool's tier in the policy; a tool the policy does not list is forbidden."""
        rule = self.policy.rules.get(tool)
        return rule.tier if rule else "forbidden"

    def before_tool(self, call: ToolCall, tool: Tool | None) -> ToolResult | None:
        """Decide about a call. Returns None to let it run, or the result to give instead.

        A call the tool system would refuse anyway (a tool this agent was not given, or
        input that does not fit the tool) is left to it: nothing would run, so there is
        nothing to permit, and the model gets the tool system's message as before.
        """
        self._pending = None
        self.held = None
        if tool is None or (tool.check is not None and tool.check(call.input)):
            return None
        measure = self.measures.get(call.tool)
        value = measure(call) if measure else None
        decision = decide(self.policy, self.settings, call.tool, value)
        self.decisions.append(decision)
        if decision.outcome == "allow":
            self._pending = len(self.decisions) - 1
            return None
        if decision.outcome == "block":
            message = BLOCKED.format(tool=call.tool, reason=decision.reason)
        elif self.request_approval is None:
            message = NO_APPROVALS.format(tool=call.tool, reason=decision.reason)
        else:
            self.held = self.request_approval(call, decision)
            message = HELD.format(number=self.held, reason=decision.reason)
        return ToolResult(call.tool, message, is_error=decision.outcome == "block")

    def after_tool(self, call: ToolCall, result: ToolResult) -> None:
        """Record whether the call the hook just allowed worked."""
        if self._pending is not None:
            index, self._pending = self._pending, None
            self.decisions[index] = replace(self.decisions[index], tool_failed=result.is_error)
