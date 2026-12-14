"""Tests for model routing (decision 0027): the routing policy file, choosing a model for a
run, escalating a struggling run, pricing calls from the catalog, and the shared runner
recording the choice. Scripted fake models and a fake claude command; no real model."""

import json
import subprocess

import pytest

from dockhand.harness import model_client
from dockhand.harness.budgets import WIND_DOWN_NOTE
from dockhand.harness.conversation import (
    FinalAnswer,
    HarnessNote,
    MalformedReply,
    ModelCall,
    ModelError,
    UserMessage,
)
from dockhand.harness.events import EventStream
from dockhand.harness.loop import run_agent
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.harness.routing import (
    DEFAULT_MODELS_PATH,
    ModelPolicyError,
    ModelRouter,
    RoutedModel,
    build_client,
    choose,
    exception_value_cents,
    load_model_policy,
    pick_model,
)

POLICY = load_model_policy()


def write_policy(tmp_path, text: str):
    path = tmp_path / "models.toml"
    path.write_text(text, encoding="utf-8")
    return path


GOOD = """
version = 1

[models.small]
provider = "claude_code"
model_id = "small-1"
input_per_million = 1.0
output_per_million = 2.0
cache_write_per_million = 2.0
cache_read_per_million = 0.1

[models.big]
provider = "claude_code"
model_id = "big-1"
input_per_million = 10.0
output_per_million = 20.0
cache_write_per_million = 20.0
cache_read_per_million = 1.0

[tiers]
fast = "small"
strong = "big"

[escalation]
order = ["fast", "strong"]

[default]
tier = "strong"
escalate = false
step_up_above_limit = false
reason = "Safe default."

[routes.clerk]
tier = "fast"
effort = "low"
escalate = true
step_up_above_limit = true
reason = "Routine."
"""


# --- The policy file ------------------------------------------------------------------------


def test_the_repository_policy_loads_and_every_tier_and_route_is_known():
    assert DEFAULT_MODELS_PATH.name == "models.toml"
    assert set(POLICY.order) == set(POLICY.tiers)
    for tier in POLICY.tiers:
        model = POLICY.model_for_tier(tier)
        assert model.input_per_million >= 0 and model.output_per_million > 0
    for route in POLICY.routes.values():
        assert route.tier in POLICY.tiers and route.reason


def test_every_agent_has_a_route():
    from dockhand.agents.briefing import BRIEFING
    from dockhand.agents.registry import ALL_AGENTS
    from dockhand.agents.supervisor import NAME as SUPERVISOR

    for name in [*ALL_AGENTS, BRIEFING.name, SUPERVISOR]:
        assert name in POLICY.routes, f"{name} has no route in policies/models.toml"


def test_model_ids_are_pinned_versions_not_aliases():
    for model in POLICY.models.values():
        assert model.model_id not in ("haiku", "sonnet", "opus")
        assert model.model_id.startswith("claude-")


def test_a_small_policy_loads(tmp_path):
    policy = load_model_policy(write_policy(tmp_path, GOOD))
    assert policy.route_for("clerk").effort == "low"
    assert policy.route_for("someone_else") is policy.default
    assert policy.tier_above("fast") == "strong"
    assert policy.tier_above("strong") is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (('tier = "fast"', 'tier = "medium"'), "tier must be one of"),
        (('fast = "small"', 'fast = "tiny"'), "not in the catalog"),
        (("output_per_million = 2.0", 'output_per_million = "two"'), "output_per_million"),
        (('reason = "Routine."', 'reason = ""'), "needs a reason"),
        (('effort = "low"', 'effort = "extreme"'), "effort must be one of"),
        (('order = ["fast", "strong"]', 'order = ["fast"]'), "every tier once"),
        (('provider = "claude_code"', 'provider = "mystery"'), "provider must be one of"),
        (("escalate = true", 'escalate = "yes"'), "escalate must be true or false"),
        (('model_id = "big-1"', 'model_id = "small-1"'), "same model_id"),
    ],
)
def test_a_mistake_in_the_policy_fails_when_it_is_loaded(tmp_path, change, message):
    old, new = change
    assert old in GOOD
    with pytest.raises(ModelPolicyError, match=message):
        load_model_policy(write_policy(tmp_path, GOOD.replace(old, new, 1)))


def test_a_missing_price_fails(tmp_path):
    text = GOOD.replace("cache_read_per_million = 0.1\n", "", 1)
    with pytest.raises(ModelPolicyError, match="cache_read_per_million"):
        load_model_policy(write_policy(tmp_path, text))


# --- Choosing a model -----------------------------------------------------------------------


@pytest.fixture
def small(tmp_path):
    return load_model_policy(write_policy(tmp_path, GOOD))


def test_a_route_picks_its_tier_and_effort(small):
    choice = choose(small, "clerk")
    assert (choice.tier, choice.model.model_id, choice.effort) == ("fast", "small-1", "low")
    assert choice.rule == "routes.clerk" and not choice.stepped_up


def test_an_agent_without_a_route_gets_the_default(small):
    choice = choose(small, "unknown_agent")
    assert (choice.tier, choice.rule) == ("strong", "default")


def test_an_exception_over_the_approval_limit_starts_one_tier_up(small):
    choice = choose(small, "clerk", value_cents=30_000, limit_cents=20_000)
    assert choice.tier == "strong" and choice.stepped_up
    assert "$300.00" in choice.reason and "$200.00" in choice.reason


def test_at_or_under_the_limit_or_unknown_value_stays_put(small):
    assert choose(small, "clerk", value_cents=20_000, limit_cents=20_000).tier == "fast"
    assert choose(small, "clerk", value_cents=None, limit_cents=20_000).tier == "fast"
    assert choose(small, "clerk", value_cents=90_000, limit_cents=None).tier == "fast"


def test_an_override_names_the_model_and_switches_off_escalation(small):
    choice = choose(small, "clerk", value_cents=90_000, limit_cents=1, override="big")
    assert (choice.model.model_id, choice.rule, choice.escalate) == ("big-1", "override", False)
    with pytest.raises(ModelPolicyError):
        choose(small, "clerk", override="nope")


def test_the_value_of_an_exception_comes_from_its_record():
    assert exception_value_cents([{"short_value_cents": 300}, {"short_value_cents": 450}]) == 750
    assert exception_value_cents([{"damaged_value_cents": 6300}]) == 6300
    assert exception_value_cents({"billed_cents": 1100}) == 1100
    assert exception_value_cents([{"sku": "X"}]) is None
    assert exception_value_cents([{"short_value_cents": True}]) is None
    assert exception_value_cents(None) is None


# --- Escalation -----------------------------------------------------------------------------


class Scripted:
    """A model client that plays back actions, or raises, in order."""

    def __init__(self, name, steps):
        self.name, self.steps, self.calls = name, list(steps), []

    def next_action(self, system, conversation, tools, seconds_left=None):
        step = self.steps.pop(0)
        self.calls.append(ModelCall(10, 5, 0, 0, 0.001, 100, model=self.name))
        if isinstance(step, Exception):
            raise step
        return step


def scripted_clients(plan):
    """A NewClient that hands out a scripted client per model id, recording the order."""
    made = []

    def new_client(model, effort, policy):
        made.append((model.model_id, effort))
        return Scripted(model.model_id, plan[model.model_id])

    return new_client, made


def test_an_unusable_reply_moves_the_repair_turn_up_a_tier(small):
    new_client, made = scripted_clients(
        {"small-1": [MalformedReply("no action")], "big-1": [FinalAnswer("done")]}
    )
    routed = RoutedModel(small, choose(small, "clerk"), new_client)
    events = EventStream()
    routed.attach(events)

    result = run_agent(routed, "instructions", "task", [], events=events)

    assert result.status == "completed"
    assert made == [("small-1", "low"), ("big-1", "low")]
    assert routed.model == "big-1"
    escalated = events.of_kind("model_escalated")[0].data
    assert (escalated["from_model"], escalated["to_model"], escalated["why"]) == (
        "small-1",
        "big-1",
        "unusable_reply",
    )
    # Both calls were counted, each with the model that made it
    assert [e.data["model"] for e in events.of_kind("model_call")] == ["small-1", "big-1"]


def test_an_unreachable_model_is_tried_once_on_the_next_tier(small):
    new_client, made = scripted_clients(
        {"small-1": [ModelError("down")], "big-1": [FinalAnswer("done")]}
    )
    routed = RoutedModel(small, choose(small, "clerk"), new_client)

    result = run_agent(routed, "instructions", "task", [])

    assert result.status == "completed" and result.answer == "done"
    assert routed.escalations == [("fast", "strong", "model_unreachable")]


def test_no_escalation_on_a_runs_last_turn(small):
    """Near a limit the loop gives one last turn with no tools; a stronger model's turn
    could push the run past its dollar limit, so the model stays where it is."""
    last_turn = [HarnessNote(WIND_DOWN_NOTE)]

    new_client, made = scripted_clients({"small-1": [ModelError("down")]})
    routed = RoutedModel(small, choose(small, "clerk"), new_client)
    with pytest.raises(ModelError):
        routed.next_action("instructions", last_turn, [])
    assert routed.escalations == [] and made == [("small-1", "low")]

    # An unusable reply just before the last turn: the repair stays on the same model
    new_client, made = scripted_clients(
        {"small-1": [MalformedReply("no action"), FinalAnswer("done")]}
    )
    routed = RoutedModel(small, choose(small, "clerk"), new_client)
    with pytest.raises(MalformedReply):
        routed.next_action("instructions", [], [])
    assert routed.next_action("instructions", last_turn, []) == FinalAnswer("done")
    assert routed.escalations == [] and routed.model == "small-1"


def test_no_escalation_past_the_strongest_tier_or_when_the_route_says_no(small):
    new_client, _ = scripted_clients({"big-1": [ModelError("down")]})
    routed = RoutedModel(small, choose(small, "unknown_agent"), new_client)  # default: no

    result = run_agent(routed, "instructions", "task", [])

    assert result.status == "stopped" and result.stop_reason == "model_error"
    assert routed.escalations == []


def test_the_choice_is_recorded_in_the_event_stream(small):
    new_client, _ = scripted_clients({"big-1": [FinalAnswer("ok")]})
    routed = RoutedModel(
        small, choose(small, "clerk", value_cents=500_00, limit_cents=200_00), new_client
    )
    events = EventStream()
    routed.attach(events)
    routed_event = events.of_kind("model_routed")[0].data
    assert routed_event["model"] == "big-1" and routed_event["stepped_up"] is True
    assert routed_event["rule"] == "routes.clerk"
    assert routed_event["routing_version"] == small.fingerprint


def test_pick_model_uses_a_test_model_as_it_is_and_routes_with_a_router(small):
    fake = Scripted("fake", [])
    assert pick_model(fake, "clerk") is fake
    new_client, _ = scripted_clients({"small-1": []})
    router = ModelRouter(small, new_client=new_client)
    routed = pick_model(router, "clerk")
    assert isinstance(routed, RoutedModel) and routed.model == "small-1"


def test_a_resumed_run_carries_on_on_the_model_it_started_on(small):
    new_client, _ = scripted_clients({"big-1": [], "small-1": []})
    router = ModelRouter(small, new_client=new_client)
    assert router.for_resume("clerk", "big-1").model == "big-1"
    assert router.for_resume("clerk", "retired-model").model == "small-1"


def test_the_router_refuses_an_unknown_override(small):
    with pytest.raises(ModelPolicyError, match="not in the catalog"):
        ModelRouter(small, override="nope")
    assert ModelRouter(small, override="big").model == "big-1"


# --- The Claude Code client: model id, effort and prices ------------------------------------


class FakeRunner:
    def __init__(self, output):
        self.output, self.commands = output, []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        return subprocess.CompletedProcess(command, 0, json.dumps(self.output), "")


REPLY = {
    "is_error": False,
    "structured_output": {"action": "final_answer", "answer": "ok"},
    "total_cost_usd": 0.5,
    "duration_ms": 900,
    "usage": {
        "input_tokens": 1000,
        "output_tokens": 100,
        "cache_creation_input_tokens": 2000,
        "cache_read_input_tokens": 10_000,
    },
}


@pytest.fixture
def claude_on_path(monkeypatch):
    monkeypatch.setattr(model_client.shutil, "which", lambda name: "/usr/bin/claude")


def test_the_client_gets_the_pinned_model_and_effort(small, claude_on_path):
    client = build_client(small.models["small"], "low", small)
    runner = FakeRunner(REPLY)
    client.runner = runner
    client.next_action("instructions", [UserMessage("t")], [])
    command = runner.commands[0]
    assert command[command.index("--model") + 1] == "small-1"
    assert command[command.index("--effort") + 1] == "low"


def test_no_effort_flag_when_the_route_leaves_it_to_the_model(claude_on_path):
    runner = FakeRunner(REPLY)
    ClaudeCodeModel(model="m", runner=runner).next_action("i", [UserMessage("t")], [])
    assert "--effort" not in runner.commands[0]


def test_a_call_is_priced_from_the_catalog_and_the_reported_figure_is_kept(small, claude_on_path):
    runner = FakeRunner(REPLY)
    client = ClaudeCodeModel(model="small-1", price=small.price, runner=runner)
    client.next_action("i", [UserMessage("t")], [])
    call = client.calls[0]
    # 1,000 x $1 + 100 x $2 + 2,000 x $2 + 10,000 x $0.10, per million
    assert call.api_equivalent_cost_usd == pytest.approx(0.0062)
    assert call.reported_cost_usd == 0.5
    assert call.model == "small-1"


def test_each_model_claude_code_used_is_priced_and_an_unknown_one_keeps_its_figure(
    small, claude_on_path
):
    reply = dict(REPLY)
    reply["modelUsage"] = {
        "big-1": {"inputTokens": 1000, "outputTokens": 0, "costUSD": 9.0},
        "helper-x": {"inputTokens": 50, "outputTokens": 5, "costUSD": 0.002},
    }
    runner = FakeRunner(reply)
    client = ClaudeCodeModel(model="big-1", price=small.price, runner=runner)
    client.next_action("i", [UserMessage("t")], [])
    assert client.calls[0].api_equivalent_cost_usd == pytest.approx(0.01 + 0.002)


def test_a_price_change_in_the_file_changes_the_cost(tmp_path, claude_on_path):
    cheaper = load_model_policy(
        write_policy(tmp_path, GOOD.replace("input_per_million = 1.0", "input_per_million = 0.5"))
    )
    runner = FakeRunner(REPLY)
    client = ClaudeCodeModel(model="small-1", price=cheaper.price, runner=runner)
    client.next_action("i", [UserMessage("t")], [])
    assert client.calls[0].api_equivalent_cost_usd == pytest.approx(0.0057)


# --- The shared agent runner ----------------------------------------------------------------


def test_the_shared_runner_routes_each_run_and_records_it(monkeypatch, small):
    """A briefing-style run through run_warehouse_agent with a router: the run_started event
    names the chosen model, and model_routed follows it."""
    from dockhand.agents import common
    from dockhand.agents.common import AgentDefinition, run_warehouse_agent

    new_client, made = scripted_clients({"big-1": [FinalAnswer("all quiet")]})
    router = ModelRouter(small, new_client=new_client)
    agent = AgentDefinition(
        name="unknown_agent",
        exception_type=None,
        instructions="Explain the day.",
        tool_names=[],
        describe_task=lambda threepl: f"Brief {threepl}.",
        works_on="warehouse",
    )

    class NoTools:
        def bind(self, scope, names):
            return []

    monkeypatch.setattr(common, "all_tools", lambda conn, actor=None: NoTools())
    result = run_warehouse_agent(agent, "red-clay", router, tools_conn=None)

    assert result.answer == "all quiet"
    kinds = [event.kind for event in result.events]
    assert kinds[:2] == ["run_started", "model_routed"]
    assert result.events[0].data["model"] == "big-1"
    assert made == [("big-1", None)]
