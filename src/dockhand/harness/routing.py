"""Model routing: which model each run uses (part of component 2, decision 0027).

Before routing, every agent ran on one model. Routing lets routine work run on a fast,
cheap model and keeps a stronger one for judgment calls, without any agent naming a model in
code. Three layers, all in one file (`policies/models.toml`), so they change without code
changes:

- The catalog: each model the harness may use, with its provider, its exact (pinned)
  model id and its prices. The only place model names and prices appear.
- Tiers: "fast", "standard", "strong". Each points at one catalog model. Moving every
  agent on a tier to a new model is a one-line edit.
- Routes: one per agent, naming the tier its runs start on, an optional effort, whether a
  struggling run may move up a tier, whether an exception worth more than the 3PL's
  approval limit starts one tier up, and the reason.

Three moments use them:

1. When a run starts, `choose` picks the tier and model for the agent. It is a pure
   function: the same agent, value and limit always give the same choice.
2. During the run, `RoutedModel` stands in for the model. It passes each turn to the
   chosen model's client. If that model sends an unusable reply, or cannot be reached after
   its own retries, the run moves one tier up (escalates) for the rest of its turns; the
   loop does not know. The conversation is plain text the harness writes, so a different
   model can carry it on.
3. Every model call's cost is worked out from the catalog's prices, so a price change in
   the file shows up in budgets and dashboards.

The choice and every escalation are recorded in the event stream (component 8), so each
run's trace says which model answered each turn and why.

Like the permission policy, the routing policy belongs to the business, and the harness
only applies it: nothing here has an opinion about which agent deserves which model.
"""

import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dockhand.harness.budgets import WIND_DOWN_NOTE
from dockhand.harness.conversation import (
    Action,
    Entry,
    HarnessNote,
    MalformedReply,
    Model,
    ModelCall,
    ModelError,
    OutOfTime,
    Tool,
)
from dockhand.harness.events import EventStream
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.harness.permissions import fingerprint

# The repository's policies folder: src/dockhand/harness/ -> the repository root
DEFAULT_MODELS_PATH = Path(__file__).resolve().parents[3] / "policies" / "models.toml"

PROVIDERS = ("claude_code",)  # how the harness can reach a model; one so far
EFFORTS = ("low", "medium", "high")
_PRICE_KEYS = (
    "input_per_million",
    "output_per_million",
    "cache_write_per_million",
    "cache_read_per_million",
)
_ROUTE_KEYS = {"tier", "effort", "escalate", "step_up_above_limit", "reason"}


class ModelPolicyError(Exception):
    """The routing policy is missing something or has a mistake. Raised when it is loaded."""


@dataclass(frozen=True)
class CatalogModel:
    """One model the harness may use, and what it costs (dollars per million tokens)."""

    key: str  # the catalog's name for it, for example "haiku-5-5"
    provider: str
    model_id: str  # the exact, pinned id the provider expects
    input_per_million: float
    output_per_million: float
    cache_write_per_million: float
    cache_read_per_million: float
    note: str = ""

    def cost_usd(
        self, input_tokens: int, output_tokens: int, cache_write_tokens: int, cache_read_tokens: int
    ) -> float:
        """What a call with these tokens costs at this model's prices."""
        return (
            input_tokens * self.input_per_million
            + output_tokens * self.output_per_million
            + cache_write_tokens * self.cache_write_per_million
            + cache_read_tokens * self.cache_read_per_million
        ) / 1_000_000


@dataclass(frozen=True)
class Route:
    """One agent's entry in the routing policy ("default" for agents without one)."""

    agent: str
    tier: str
    effort: str | None
    escalate: bool
    step_up_above_limit: bool
    reason: str


@dataclass(frozen=True)
class ModelPolicy:
    version: int
    models: dict[str, CatalogModel]  # by catalog key
    tiers: dict[str, str]  # tier name -> catalog key
    order: tuple[str, ...]  # tiers from cheapest to strongest: the escalation order
    default: Route
    routes: dict[str, Route]  # by agent name
    source: str  # where it was read from, for the record
    fingerprint: str  # a hash of the file, recorded with each run

    def route_for(self, agent: str) -> Route:
        return self.routes.get(agent, self.default)

    def model_for_tier(self, tier: str) -> CatalogModel:
        return self.models[self.tiers[tier]]

    def tier_above(self, tier: str) -> str | None:
        """The next tier up, or None if this is the strongest (or not in the order)."""
        if tier not in self.order:
            return None
        index = self.order.index(tier)
        return self.order[index + 1] if index + 1 < len(self.order) else None

    def price(
        self,
        model_id: str,
        input_tokens: int,
        output_tokens: int,
        cache_write_tokens: int,
        cache_read_tokens: int,
    ) -> float | None:
        """A call's cost at the catalog's prices, or None for a model not in the catalog.
        This is the price list the model clients use (model_client.Price)."""
        for model in self.models.values():
            if model.model_id == model_id:
                return model.cost_usd(
                    input_tokens, output_tokens, cache_write_tokens, cache_read_tokens
                )
        return None


def load_model_policy(path: Path = DEFAULT_MODELS_PATH) -> ModelPolicy:
    """Read the routing policy and check all of it, so a mistake fails at start, not mid-run."""
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))
    name = path.name
    if not isinstance(data.get("version"), int):
        raise ModelPolicyError(f"{name}: needs a whole-number version")
    unknown = set(data) - {"version", "models", "tiers", "escalation", "default", "routes"}
    if unknown:
        raise ModelPolicyError(f"{name}: unexpected keys {sorted(unknown)}")

    models = {key: _model(key, entry) for key, entry in data.get("models", {}).items()}
    if not models:
        raise ModelPolicyError(f"{name}: the catalog ([models]) is empty")
    model_ids = [model.model_id for model in models.values()]
    if len(set(model_ids)) != len(model_ids):
        raise ModelPolicyError(f"{name}: two catalog entries have the same model_id")

    tiers = data.get("tiers", {})
    if not tiers:
        raise ModelPolicyError(f"{name}: needs [tiers]")
    for tier, key in tiers.items():
        if key not in models:
            raise ModelPolicyError(f"tier {tier}: {key!r} is not in the catalog")

    order = tuple(data.get("escalation", {}).get("order", []))
    if sorted(order) != sorted(tiers) or len(set(order)) != len(order):
        raise ModelPolicyError(f"{name}: [escalation] order must list every tier once")

    if "default" not in data:
        raise ModelPolicyError(f"{name}: needs a [default] route")
    default = _route("default", data["default"], tiers)
    routes = {agent: _route(agent, entry, tiers) for agent, entry in data.get("routes", {}).items()}
    return ModelPolicy(
        data["version"], models, dict(tiers), order, default, routes, str(path), fingerprint(raw)
    )


def _model(key: str, entry: dict[str, Any]) -> CatalogModel:
    extra = set(entry) - {"provider", "model_id", "note", *_PRICE_KEYS}
    if extra:
        raise ModelPolicyError(f"model {key}: unexpected keys {sorted(extra)}")
    if entry.get("provider") not in PROVIDERS:
        raise ModelPolicyError(f"model {key}: provider must be one of {', '.join(PROVIDERS)}")
    model_id = entry.get("model_id", "")
    if not isinstance(model_id, str) or not model_id.strip():
        raise ModelPolicyError(f"model {key}: needs a model_id")
    prices = {}
    for price_key in _PRICE_KEYS:
        value = entry.get(price_key)
        # bool is a kind of int in Python, so rule it out on its own
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise ModelPolicyError(f"model {key}: needs {price_key}, a number of dollars")
        prices[price_key] = float(value)
    return CatalogModel(key, entry["provider"], model_id, **prices, note=entry.get("note", ""))


def _route(agent: str, entry: dict[str, Any], tiers: dict[str, str]) -> Route:
    extra = set(entry) - _ROUTE_KEYS
    if extra:
        raise ModelPolicyError(f"route {agent}: unexpected keys {sorted(extra)}")
    if entry.get("tier") not in tiers:
        raise ModelPolicyError(f"route {agent}: tier must be one of {', '.join(tiers)}")
    effort = entry.get("effort")
    if effort is not None and effort not in EFFORTS:
        raise ModelPolicyError(f"route {agent}: effort must be one of {', '.join(EFFORTS)}")
    for flag in ("escalate", "step_up_above_limit"):
        if not isinstance(entry.get(flag), bool):
            raise ModelPolicyError(f"route {agent}: {flag} must be true or false")
    reason = entry.get("reason", "").strip()
    if not reason:
        raise ModelPolicyError(f"route {agent}: every route needs a reason")
    return Route(
        agent, entry["tier"], effort, entry["escalate"], entry["step_up_above_limit"], reason
    )


# --- Choosing a model for a run -------------------------------------------------------------


@dataclass(frozen=True)
class Choice:
    """The model a run starts on, and why."""

    agent: str
    tier: str  # or "override" when the eval command names a model
    model: CatalogModel
    effort: str | None
    escalate: bool
    rule: str  # "routes.<agent>", "default" or "override", for the record
    reason: str
    stepped_up: bool = False  # started one tier up: worth more than the approval limit


def choose(
    policy: ModelPolicy,
    agent: str,
    value_cents: int | None = None,
    limit_cents: int | None = None,
    override: str | None = None,
) -> Choice:
    """Pick the model a run starts on. Pure: the same inputs give the same choice.

    value_cents: what the run's exception is worth, from the warehouse record (never from
        the model); None if it has no value (a message, a briefing) or it could not be told.
    limit_cents: the 3PL's approval limit (auto_adjust_limit); None if unknown.
    override: a catalog key that replaces the route's model, with no escalation. Only the
        eval command uses it, to score an agent on a model before routing it there.
    """
    route = policy.route_for(agent)
    rule = "default" if route is policy.default else f"routes.{agent}"
    if override is not None:
        if override not in policy.models:
            raise ModelPolicyError(f"{override!r} is not in the catalog")
        return Choice(
            agent, "override", policy.models[override], route.effort, False, "override",
            f"Named for this run ({override}); no escalation, so the model is measured alone.",
        )  # fmt: skip

    tier, reason, stepped_up = route.tier, route.reason, False
    over_limit = value_cents is not None and limit_cents is not None and value_cents > limit_cents
    if route.step_up_above_limit and over_limit:
        above = policy.tier_above(tier)
        if above is not None:
            tier, stepped_up = above, True
            reason = (
                f"Worth ${value_cents / 100:,.2f}, over the 3PL's approval limit of "
                f"${limit_cents / 100:,.2f}, so it starts one tier up. {route.reason}"
            )
    return Choice(
        agent, tier, policy.model_for_tier(tier), route.effort, route.escalate, rule, reason,
        stepped_up,
    )  # fmt: skip


def exception_value_cents(details: list[dict] | dict | None) -> int | None:
    """What an exception is worth, from what the warehouse system recorded with it: the
    value short, damaged or billed on each of its lines. None if it records no value."""
    entries = details if isinstance(details, list) else [details] if details else []
    found = [
        entry[key]
        for entry in entries
        if isinstance(entry, dict)
        for key in ("short_value_cents", "damaged_value_cents", "billed_cents")
        if isinstance(entry.get(key), int) and not isinstance(entry.get(key), bool)
    ]
    return sum(found) if found else None


# --- Building model clients -----------------------------------------------------------------

# Makes the client for one catalog model, with the route's effort and the catalog's prices
NewClient = Callable[[CatalogModel, str | None, ModelPolicy], Model]


def build_client(model: CatalogModel, effort: str | None, policy: ModelPolicy) -> Model:
    """The client for a catalog model's provider. A second provider is a second branch here."""
    if model.provider == "claude_code":
        return ClaudeCodeModel(model=model.model_id, effort=effort, price=policy.price)
    raise ModelPolicyError(f"No client for provider {model.provider!r}")


class RoutedModel:
    """A `Model` that runs on the chosen tier and moves up a tier when the run struggles.

    The loop talks to it like any model. It hands each turn to the current model's client
    and copies that client's calls into its own `calls`, so budgets count every call
    whichever model made it. It escalates (one tier up, for the rest of the run) when:

    - the model sends an unusable reply: the loop's repair turn then goes to the stronger
      model;
    - the model cannot be reached after its client's own retries: the same turn is tried
      once on the stronger model before the run gives up.

    It never escalates past the strongest tier, never if the route says not to, and never
    on a run's last turn (the loop's wind-down turn near a limit): a stronger model's turn
    costs more and could push the run past its dollar limit.
    """

    def __init__(self, policy: ModelPolicy, choice: Choice, new_client: NewClient = build_client):
        self.policy = policy
        self.choice = choice
        self.tier = choice.tier
        self.current = choice.model
        self.new_client = new_client
        self.client = new_client(choice.model, choice.effort, policy)
        self.calls: list[ModelCall] = []
        self.escalations: list[tuple[str, str, str]] = []  # (from tier, to tier, why)
        self.events: EventStream | None = None
        self.pending: str | None = None  # an escalation waiting for the next turn

    @property
    def model(self) -> str:
        """The model answering now (recorded with the run as its model)."""
        return self.current.model_id

    def attach(self, events: EventStream) -> None:
        """Record the choice in the run's event stream, and any escalation later."""
        self.events = events
        choice = self.choice
        events.emit(
            "model_routed",
            tier=choice.tier,
            model=choice.model.model_id,
            catalog_key=choice.model.key,
            effort=choice.effort,
            rule=choice.rule,
            reason=choice.reason,
            stepped_up=choice.stepped_up,
            escalate=choice.escalate,
            routing_version=self.policy.fingerprint,
        )

    def next_action(
        self,
        system: str,
        conversation: list[Entry],
        tools: list[Tool],
        seconds_left: float | None = None,
    ) -> Action:
        last_turn = winding_down(conversation)
        if self.pending is not None:
            # The previous reply was unusable: the repair turn goes to the stronger model,
            # unless it is the run's last turn
            if not last_turn:
                self._escalate(self.pending)
            self.pending = None
        try:
            return self._ask(system, conversation, tools, seconds_left)
        except OutOfTime:
            raise
        except MalformedReply:
            # The loop gives the model one repair turn; move up a tier before it
            self.pending = "unusable_reply"
            raise
        except ModelError:
            if last_turn or not self._escalate("model_unreachable"):
                raise
            return self._ask(system, conversation, tools, seconds_left)

    def _ask(
        self, system: str, conversation: list[Entry], tools: list[Tool], seconds_left
    ) -> Action:
        client = self.client
        before = len(client.calls)
        try:
            return client.next_action(system, conversation, tools, seconds_left=seconds_left)
        finally:
            # Every call counts, including a failed or unusable one that was paid for
            self.calls.extend(client.calls[before:])

    def _escalate(self, why: str) -> bool:
        """Move one tier up for the rest of the run. False if the route allows no move or
        the run is already on the strongest tier."""
        above = self.policy.tier_above(self.tier) if self.choice.escalate else None
        if above is None:
            return False
        before, self.tier = self.tier, above
        old_model, self.current = self.current, self.policy.model_for_tier(above)
        self.client = self.new_client(self.current, self.choice.effort, self.policy)
        self.escalations.append((before, above, why))
        if self.events is not None:
            self.events.emit(
                "model_escalated",
                from_tier=before,
                to_tier=above,
                from_model=old_model.model_id,
                to_model=self.current.model_id,
                why=why,
            )
        return True


def winding_down(conversation: list[Entry]) -> bool:
    """Whether this is the run's last turn: the loop has just told the model it is near a
    limit and must answer now."""
    last = conversation[-1] if conversation else None
    return isinstance(last, HarnessNote) and last.text == WIND_DOWN_NOTE


class ModelRouter:
    """Picks the model for each run from the routing policy.

    Programs that start runs (the worker, the command lines, the evals) make one router and
    pass it where a model would go; the shared agent runner asks it for each run's model.
    Tests pass a scripted model instead, which is used as it is.

    override: a catalog key every run uses instead of its route, with no escalation (the
        eval command's --model, to score an agent on a model before routing it there).
    """

    def __init__(
        self,
        policy: ModelPolicy | None = None,
        override: str | None = None,
        new_client: NewClient = build_client,
    ):
        self.policy = policy or load_model_policy()
        if override is not None and override not in self.policy.models:
            known = ", ".join(self.policy.models)
            raise ModelPolicyError(f"{override!r} is not in the catalog ({known})")
        self.override = override
        self.new_client = new_client

    @property
    def model(self) -> str:
        """A label for reports: the overriding model, or "routed"."""
        return self.policy.models[self.override].model_id if self.override else "routed"

    def for_run(
        self, agent: str, value_cents: int | None = None, limit_cents: int | None = None
    ) -> RoutedModel:
        choice = choose(self.policy, agent, value_cents, limit_cents, self.override)
        return RoutedModel(self.policy, choice, self.new_client)

    def for_resume(self, agent: str, model_id: str) -> RoutedModel:
        """The model for a run carrying on after a pause or crash: the model it started on,
        if that is still in the catalog, with its route's effort and escalation."""
        choice = choose(self.policy, agent, override=self.override)
        if self.override is None:
            for tier in self.policy.order:
                model = self.policy.model_for_tier(tier)
                if model.model_id == model_id:
                    choice = Choice(
                        agent, tier, model, choice.effort, choice.escalate, choice.rule,
                        f"Carrying on on the model the run started on. {choice.reason}",
                    )  # fmt: skip
                    break
        return RoutedModel(self.policy, choice, self.new_client)


def pick_model(
    model: Model | ModelRouter,
    agent: str,
    value_cents: int | None = None,
    limit_cents: int | None = None,
) -> Model:
    """The model for one run: from the router, or the given model as it is (tests)."""
    if isinstance(model, ModelRouter):
        return model.for_run(agent, value_cents, limit_cents)
    return model
