"""Tests for component 7, hooks and permissions: the policy file, the decision for each
tier, and the hook in the agent loop. A scripted fake model; no real model is called."""

import pytest

from dockhand.agents.common import all_tools
from dockhand.harness.loop import FinalAnswer, Tool, ToolCall, run_agent
from dockhand.harness.permissions import (
    DEFAULT_POLICY_PATH,
    PermissionHook,
    Policy,
    PolicyError,
    Rule,
    Settings,
    decide,
    load_policy,
)
from dockhand.harness.tools import Field, RunScope, ToolRegistry, ToolSpec


class ScriptedModel:
    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


# A policy with one tool in each tier, for the decision tests
POLICY = Policy(
    version=1,
    rules={
        "look": Rule("look", "read", "Reads only."),
        "nudge": Rule("nudge", "act_within_limits", "Small and routine."),
        "adjust": Rule("adjust", "act_within_limits", "Routine when small.", "adjust_limit"),
        "credit": Rule("credit", "act_with_approval", "Money to a brand."),
        "wipe": Rule("wipe", "forbidden", "Never."),
    },
    source="test",
)
ON = Settings(frozenset({"nudge", "adjust"}), {"adjust_limit": 20_000})  # $200


def tool_named(name: str, runs: list) -> Tool:
    """A real tool from the tool system, so it has an input check."""
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name,
            "A test tool",
            [Field("sku", "string", "A SKU", max_length=20)],
            lambda scope, tool_input: runs.append(tool_input) or "done",
        )
    )
    return registry.bind(RunScope("red-clay", "kettle-ridge"))[0]


# --- The policy file ------------------------------------------------------------------------


def test_the_default_policy_gives_every_real_tool_a_tier():
    policy = load_policy()
    tool_names = {tool.name for tool in all_tools(None).bind(RunScope("red-clay"))}

    assert tool_names <= set(policy.rules)
    assert all(rule.reason for rule in policy.rules.values())
    # Only the acting tools may change anything; every other tool only reads
    acting = {name for name in tool_names if policy.rules[name].tier != "read"}
    assert acting == {
        "request_recount",
        "create_adjustment",
        "record_damage",
        "open_carrier_claim",
        "draft_credit",
        "escalate",
        "send_reply",
    }
    # A carrier claim asks an outside party for money, a credit gives the 3PL's money back,
    # and a reply speaks to a brand in the 3PL's name: always a person
    always_a_person = {"open_carrier_claim", "draft_credit", "send_reply"}
    assert {policy.rules[name].tier for name in always_a_person} == {"act_with_approval"}
    assert {policy.rules[name].tier for name in acting - always_a_person} == {"act_within_limits"}
    assert policy.rules["create_adjustment"].limit == "auto_adjust_limit"
    assert policy.rules["record_damage"].limit == "auto_adjust_limit"


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        ('tier = "read"', "needs a reason"),
        ('tier = "sometimes"\nreason = "x"', "tier must be one of"),
        ('tier = "read"\nreason = "x"\nlimit = "adjust_limit"', "only act_within_limits"),
        ('tier = "read"\nreason = "x"\ncolour = "red"', "unexpected keys"),
    ],
)
def test_a_mistake_in_the_policy_fails_when_it_is_loaded(tmp_path, entry, problem):
    path = tmp_path / "policy.toml"
    path.write_text(f"version = 1\n\n[tools.look]\n{entry}\n", encoding="utf-8")

    with pytest.raises(PolicyError, match=problem):
        load_policy(path)


def test_the_default_policy_file_is_in_the_repository():
    assert DEFAULT_POLICY_PATH.parent.name == "policies"
    assert DEFAULT_POLICY_PATH.exists()


# --- One decision per tier ------------------------------------------------------------------


def test_read_is_allowed_and_forbidden_is_blocked():
    assert decide(POLICY, ON, "look").outcome == "allow"
    assert decide(POLICY, ON, "wipe").outcome == "block"


def test_a_tool_not_in_the_policy_is_blocked():
    decision = decide(POLICY, ON, "brand_new_tool")

    assert (decision.outcome, decision.rule) == ("block", "not in the policy")


def test_act_with_approval_always_needs_a_person():
    assert decide(POLICY, ON, "credit", value_cents=1).outcome == "approval"


def test_an_action_the_3pl_has_not_switched_on_needs_a_person():
    decision = decide(POLICY, Settings(), "nudge")

    assert decision.outcome == "approval"
    assert "not switched this action on" in decision.reason


def test_an_action_under_the_limit_runs_and_over_it_needs_a_person():
    under = decide(POLICY, ON, "adjust", value_cents=19_999)
    over = decide(POLICY, ON, "adjust", value_cents=106_800)

    assert under.outcome == "allow"
    assert over.outcome == "approval"
    assert over.reason == "$1,068.00 is over this 3PL's adjust_limit of $200.00."


def test_an_unknown_value_is_never_assumed_to_be_small():
    assert decide(POLICY, ON, "adjust", value_cents=None).outcome == "approval"
    no_limit_set = Settings(frozenset({"adjust"}))
    assert decide(POLICY, no_limit_set, "adjust", value_cents=1).outcome == "approval"


# --- The hook in the loop -------------------------------------------------------------------


def run_one_call(tool: Tool, hook: PermissionHook, tool_input=None):
    model = ScriptedModel(
        [ToolCall(tool.name, tool_input or {"sku": "KRC-DECAF-12"}), FinalAnswer("done")]
    )
    result = run_agent(model, "system", "task", tools=[tool], permissions=hook)
    return result, model.seen[1][-1]  # the run, and what the model was told about the call


def test_an_allowed_call_runs_and_its_decision_is_kept():
    runs: list = []

    result, told = run_one_call(tool_named("look", runs), PermissionHook(POLICY, ON))

    assert runs == [{"sku": "KRC-DECAF-12"}]
    assert told.output == "done"
    (decision,) = result.decisions
    assert (decision.outcome, decision.rule, decision.tool_failed) == (
        "allow",
        "look: read",
        False,
    )


def test_a_tool_the_agent_has_but_the_policy_does_not_list_never_runs():
    runs: list = []

    result, told = run_one_call(tool_named("brand_new_tool", runs), PermissionHook(POLICY, ON))

    assert runs == []
    assert told.is_error
    assert "does not let agents use 'brand_new_tool'" in told.output
    assert result.decisions[0].outcome == "block"


def test_a_held_call_never_runs_and_the_model_is_told_to_propose_it():
    runs: list = []

    result, told = run_one_call(tool_named("credit", runs), PermissionHook(POLICY, ON))

    assert runs == []
    assert not told.is_error  # not a failure: the agent did nothing wrong
    assert "needs a person's approval" in told.output
    assert result.decisions[0].outcome == "approval"


def test_a_held_call_goes_to_the_approval_queue_when_there_is_one():
    runs: list = []
    queued: list = []

    def request_approval(call, decision):
        queued.append((call.tool, decision.reason))
        return "APR-000001"

    hook = PermissionHook(POLICY, ON, request_approval=request_approval)
    _, told = run_one_call(tool_named("credit", runs), hook)

    assert runs == []
    assert queued == [("credit", "Money to a brand.")]
    assert hook.held == "APR-000001"  # without a checkpoint the run goes on, and is told
    assert told.output.startswith("Held for a person's approval as APR-000001: Money")


def test_the_value_is_measured_by_the_harness_for_rules_with_a_limit():
    runs: list = []
    hook = PermissionHook(POLICY, ON, measures={"adjust": lambda call: 106_800})

    result, _ = run_one_call(tool_named("adjust", runs), hook)

    assert runs == []
    assert (result.decisions[0].outcome, result.decisions[0].value_cents) == ("approval", 106_800)


def test_bad_input_is_refused_by_the_tool_system_before_the_policy_is_asked():
    runs: list = []
    hook = PermissionHook(POLICY, ON)

    result, told = run_one_call(tool_named("look", runs), hook, {"sku": 7})

    assert runs == []
    assert told.output.startswith("Invalid input:")
    assert result.decisions == []


def test_a_tool_that_fails_is_recorded_as_failed():
    def broken(tool_input):
        raise RuntimeError("database gone")

    tool = Tool("look", "A test tool", broken)

    result, told = run_one_call(tool, PermissionHook(POLICY, ON))

    assert told.is_error
    assert result.decisions[0].tool_failed is True


def test_every_run_has_a_policy_even_when_none_is_passed():
    runs: list = []
    model = ScriptedModel([ToolCall("brand_new_tool", {"sku": "X"}), FinalAnswer("done")])

    result = run_agent(model, "system", "task", tools=[tool_named("brand_new_tool", runs)])

    assert runs == []
    assert result.decisions[0].rule == "not in the policy"
