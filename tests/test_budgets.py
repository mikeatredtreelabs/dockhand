"""Tests for stop conditions and budgets (component 5). No database and no real model."""

from dockhand.harness.budgets import WIND_DOWN_NOTE, Budget, RunLimits, handoff_summary
from dockhand.harness.context import ContextManager
from dockhand.harness.conversation import ModelCall, OutOfTime
from dockhand.harness.loop import (
    Action,
    Entry,
    FinalAnswer,
    HarnessNote,
    Tool,
    ToolCall,
    UserMessage,
    run_agent,
)

LIMITS = RunLimits(max_turns=6, max_tokens=1_000, max_cost_usd=1.00, max_seconds=100)


def call(cost=0.0, tokens=0) -> ModelCall:
    return ModelCall(tokens, 0, 0, 0, cost, 1000)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class CostlyModel:
    """A scripted model that reports a cost and token use for every call it makes."""

    def __init__(self, actions: list[Action], cost=0.0, tokens=0, clock=None, step=0.0):
        self.actions = list(actions)
        self.cost, self.tokens = cost, tokens
        self.clock, self.step = clock, step
        self.calls: list[ModelCall] = []
        self.tools_offered: list[list[str]] = []
        self.seen: list[list[Entry]] = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.calls.append(call(self.cost, self.tokens))
        self.tools_offered.append([tool.name for tool in tools])
        self.seen.append(list(conversation))
        if self.clock:
            self.clock.now += self.step
        return self.actions.pop(0)


def counting_tool(runs: list) -> Tool:
    return Tool("get_asn", "Look up an ASN", lambda tool_input: runs.append(1) or "ok")


# --- The budget on its own -----------------------------------------------------------------


def test_plenty_of_room_means_go():
    assert Budget(LIMITS).before_turn() == "go"


def test_the_last_allowed_turn_is_a_wind_down():
    budget = Budget(LIMITS, turns=5)

    assert budget.before_turn() == "wind_down"


def test_no_turns_left_means_stop():
    budget = Budget(LIMITS, turns=6)

    assert budget.before_turn() == "stop"
    assert budget.stop_reason == "turn_limit"


def test_eighty_percent_of_the_dollars_starts_the_wind_down_and_all_of_it_stops():
    budget = Budget(LIMITS)
    budget.record([call(cost=0.80)])
    assert budget.before_turn() == "wind_down"

    budget.record([call(cost=0.20)])
    assert budget.before_turn() == "stop"
    assert budget.stop_reason == "cost_limit"


def test_tokens_count_every_kind_including_cached():
    budget = Budget(LIMITS)
    budget.record([ModelCall(400, 100, 400, 100, 0.0, 1)])

    assert budget.tokens == 1_000
    assert budget.before_turn() == "stop"
    assert budget.stop_reason == "token_limit"


def test_time_is_measured_from_the_start_of_the_run():
    clock = FakeClock()
    budget = Budget(LIMITS, clock=clock)

    clock.now = 85
    assert budget.before_turn() == "wind_down"
    assert budget.seconds_left == 15
    clock.now = 100
    assert budget.before_turn() == "stop"
    assert budget.stop_reason == "time_limit"


def test_a_context_that_could_not_be_shrunk_starts_the_wind_down():
    budget = Budget(LIMITS)

    assert budget.before_turn(context_over_budget=True) == "wind_down"
    assert budget.wind_down_reason(context_over_budget=True) == "context_limit"


def test_what_is_left_of_the_month_lowers_the_runs_dollar_limit():
    budget = Budget(LIMITS, monthly_remaining_usd=0.10)

    assert budget.max_cost_usd == 0.10
    budget.record([call(cost=0.10)])
    assert budget.before_turn() == "stop"
    assert budget.stop_reason == "cost_limit"


def test_a_used_up_month_stops_before_the_first_turn():
    budget = Budget(LIMITS, monthly_remaining_usd=0.0)

    assert budget.before_turn() == "stop"
    assert budget.stop_reason == "monthly_budget"


def test_the_handoff_says_why_it_stopped_and_what_was_done():
    budget = Budget(LIMITS, turns=4, stop_reason="cost_limit")
    budget.record([call(cost=1.00)])
    conversation = [UserMessage("task"), ToolCall("get_asn", {"asn_number": "ASN-000004"})]

    text = handoff_summary("Investigate EXC-000002", conversation, budget)

    assert text.startswith("Stopped: dollar limit ($1.00) reached after 4 turns")
    assert "Task: Investigate EXC-000002" in text
    assert "Done so far: get_asn(ASN-000004)" in text
    assert "Not done: no proposal." in text


# --- The budget inside the loop ------------------------------------------------------------


def test_a_run_over_its_dollar_limit_stops_and_does_not_run_the_tool():
    runs: list = []
    model = CostlyModel([ToolCall("get_asn", {})] * 5, cost=0.60)

    result = run_agent(model, "s", "task", [counting_tool(runs)], budget=Budget(LIMITS))

    # Turn 1 costs $0.60 (under the $0.80 wind-down point), so its tool runs and turn 2 is
    # normal. Turn 2 brings the run to $1.20, over the $1.00 limit, so its tool is not run.
    assert result.status == "stopped"
    assert result.stop_reason == "cost_limit"
    assert len(runs) == 1
    assert result.turns == 2
    assert round(result.cost_usd, 2) == 1.20
    assert "dollar limit" in result.handoff


def test_wind_down_turn_has_no_tools_and_tells_the_model_why():
    model = CostlyModel([ToolCall("get_asn", {}), FinalAnswer("best effort")], cost=0.85)

    result = run_agent(model, "s", "task", [counting_tool([])], budget=Budget(LIMITS))

    assert model.tools_offered == [["get_asn"], []]
    assert model.seen[1][-1] == HarnessNote(WIND_DOWN_NOTE)
    assert result.status == "completed"
    assert result.stop_reason == "wound_down"
    assert result.answer == "best effort"
    assert HarnessNote(WIND_DOWN_NOTE) in result.conversation


def test_asking_for_a_tool_on_the_last_turn_stops_the_run():
    runs: list = []
    model = CostlyModel([ToolCall("get_asn", {})] * 3, cost=0.85)

    result = run_agent(model, "s", "task", [counting_tool(runs)], budget=Budget(LIMITS))

    assert result.status == "stopped"
    assert result.stop_reason == "cost_limit"
    assert len(runs) == 1  # only turn 1's request ran


def test_running_out_of_time_during_a_model_call_stops_the_run():
    class SlowModel:
        calls: list = []

        def next_action(self, system, conversation, tools, seconds_left=None):
            raise OutOfTime("too slow")

    result = run_agent(SlowModel(), "s", "task", [], budget=Budget(LIMITS))

    assert result.status == "stopped"
    assert result.stop_reason == "time_limit"
    assert result.turns == 0


def test_the_model_is_told_how_much_time_the_run_has_left():
    clock = FakeClock()
    model = CostlyModel([ToolCall("get_asn", {}), FinalAnswer("done")], clock=clock, step=30)
    seen_seconds = []
    original = model.next_action

    def recording(system, conversation, tools, seconds_left=None):
        seen_seconds.append(seconds_left)
        return original(system, conversation, tools, seconds_left)

    model.next_action = recording

    run_agent(model, "s", "task", [counting_tool([])], budget=Budget(LIMITS, clock=clock))

    assert seen_seconds == [100, 70]


def test_a_summary_call_counts_against_the_budget():
    model = CostlyModel(
        [ToolCall("get_asn", {}), FinalAnswer("summary"), FinalAnswer("done")], cost=0.30
    )

    def summarize(entries):
        return model.next_action("summarize", entries, []).text

    # A small context budget: turn 1 fits, but on turn 2 the earlier turn must be summarized
    context = ContextManager(summarize=summarize, token_budget=30, keep_recent_results=0)
    result = run_agent(
        model, "s", "task", [counting_tool([])], context=context, budget=Budget(LIMITS)
    )

    assert len(model.calls) == 3  # turn 1, the summary, turn 2
    assert round(result.cost_usd, 2) == 0.90


def test_the_handoff_says_when_the_monthly_budget_set_the_dollar_limit():
    budget = Budget(LIMITS, monthly_remaining_usd=0.05, stop_reason="cost_limit")

    text = handoff_summary("task", [UserMessage("task")], budget)

    assert "dollar limit ($0.05) reached, all that was left of the 3PL's monthly budget" in text
