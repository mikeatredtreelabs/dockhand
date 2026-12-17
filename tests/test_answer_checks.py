"""Self-verification: an agent's final answer is checked by plain code before the run ends
(harness/checks.py, agents/checks.py, decision 0036).

These tests keep the checks on (the `answer_checks` marker; conftest.py switches them off
for tests about other things).
"""

import pytest

from dockhand.agents.checks import inventory_check, receiving_check
from dockhand.agents.common import ExceptionRecord
from dockhand.agents.inventory import INVENTORY
from dockhand.agents.receiving import RECEIVING
from dockhand.harness.budgets import Budget, RunLimits
from dockhand.harness.checks import CHECK_NOTE, tools_that_only_failed
from dockhand.harness.conversation import FinalAnswer, HarnessNote, ToolCall, ToolResult
from dockhand.harness.loop import run_agent
from dockhand.harness.state import RunState

pytestmark = pytest.mark.answer_checks


class ScriptedModel:
    """Replies with a fixed list of actions, in order, and records what it was shown."""

    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def wants_seven(answer, conversation):
    """A check for the loop tests: the answer's findings must say 7."""
    value = (answer.findings or {}).get("units")
    return [] if value == 7 else [f'"units" is {value!r}, but the records show 7']


# --- The loop -----------------------------------------------------------------------------


def test_an_answer_that_passes_ends_the_run_normally():
    model = ScriptedModel([FinalAnswer("Seven short.", {"units": 7})])
    result = run_agent(model, "system", "task", [], check=wants_seven)
    assert (result.status, result.stop_reason) == ("completed", "final_answer")
    assert result.check_problems == []
    checked = [e for e in result.events if e.kind == "answer_checked"]
    assert [e.data["passed"] for e in checked] == [True]


def test_a_wrong_answer_gets_one_correction_turn_with_the_problems():
    model = ScriptedModel(
        [FinalAnswer("Six short.", {"units": 6}), FinalAnswer("Seven short.", {"units": 7})]
    )
    result = run_agent(model, "system", "task", [], check=wants_seven)
    assert (result.status, result.stop_reason) == ("completed", "final_answer")
    assert result.answer == "Seven short."
    # The model was told what was wrong, in the harness's words
    (note,) = [e for e in model.seen[1] if isinstance(e, HarnessNote)]
    assert note.text == CHECK_NOTE.format(problems='- "units" is 6, but the records show 7')
    checked = [e for e in result.events if e.kind == "answer_checked"]
    assert [e.data["passed"] for e in checked] == [False, True]


def test_an_answer_still_wrong_after_its_correction_is_flagged_not_dropped():
    model = ScriptedModel(
        [FinalAnswer("Six short.", {"units": 6}), FinalAnswer("Five short.", {"units": 5})]
    )
    result = run_agent(model, "system", "task", [], check=wants_seven)
    # The run keeps the agent's answer, marked for a person to check
    assert (result.status, result.stop_reason) == ("completed", "check_failed")
    assert result.answer == "Five short."
    assert result.check_problems == ['"units" is 5, but the records show 7']
    assert result.events[-1].data["check_problems"] == result.check_problems


def test_when_no_turn_is_left_for_the_correction_the_answer_is_kept_and_flagged():
    model = ScriptedModel([FinalAnswer("Six short.", {"units": 6})])
    budget = Budget(RunLimits(max_turns=1))
    result = run_agent(model, "system", "task", [], budget=budget, check=wants_seven)
    assert (result.status, result.stop_reason) == ("completed", "check_failed")
    assert result.answer == "Six short."
    assert len(model.seen) == 1  # no second turn was taken


def test_a_check_that_crashes_flags_the_answer_without_a_correction_turn():
    def broken(answer, conversation):
        raise KeyError("oops")

    model = ScriptedModel([FinalAnswer("Done.", {"units": 7})])
    result = run_agent(model, "system", "task", [], check=broken)
    assert result.stop_reason == "check_failed"
    assert result.check_problems == ["the harness could not check this answer"]
    assert len(model.seen) == 1


def test_without_a_check_any_answer_is_accepted():
    model = ScriptedModel([FinalAnswer("Anything.", None)])
    result = run_agent(model, "system", "task", [])
    assert result.stop_reason == "final_answer"
    assert not [e for e in result.events if e.kind == "answer_checked"]


def test_saved_runs_from_before_checks_load_with_one_correction_left():
    state = RunState(
        run_id="R-000000000001",
        part=1,
        step=1,
        status="running",
        started_at=__import__("datetime").datetime(2026, 12, 17),
        system_prompt="s",
        task="t",
        conversation=[],
    )
    saved = state.to_json()
    del saved["checks_left"]
    assert RunState.from_json(saved).checks_left == 1


def test_tools_that_only_failed_ignores_tools_that_worked_once_or_were_never_called():
    conversation = [
        ToolCall("get_asn", {}),
        ToolResult("get_asn", "error", is_error=True),
        ToolCall("get_asn", {}),
        ToolResult("get_asn", "ok"),
        ToolCall("get_receipt", {}),
        ToolResult("get_receipt", "error", is_error=True),
    ]
    assert tools_that_only_failed(conversation) == {"get_receipt"}


# --- The receiving agent's check ------------------------------------------------------------


def shortage(sku, expected, received):
    return {
        "sku": sku,
        "expected_qty": expected,
        "received_qty": received,
        "short_qty": expected - received,
        "short_value_cents": (expected - received) * 100,
    }


def receiving_record(*lines):
    return ExceptionRecord(
        "EXC-000001", "receiving_shortage", "red-clay", "kettle-ridge",
        "ASN-1", "RCV-1", None, None, None, None, list(lines),
    )  # fmt: skip


def receiving_answer(short_skus, unchecked=()):
    return FinalAnswer("answer", {"short_skus": short_skus, "unchecked": list(unchecked)})


READ_ALL = [
    ToolResult("get_asn", "asn"),
    ToolResult("get_receipt", "receipt"),
    ToolResult("get_brand_rules", "rules"),
]


def test_receiving_matching_findings_pass():
    record = receiving_record(shortage("KRC-DECAF-12", 60, 55))
    answer = receiving_answer(
        [{"sku": "KRC-DECAF-12", "expected": 60, "received": 55, "units_short": 5}]
    )
    assert receiving_check(record, answer, READ_ALL) == []


def test_receiving_a_wrong_count_is_named_with_the_records_figure():
    record = receiving_record(shortage("KRC-DECAF-12", 60, 55))
    answer = receiving_answer(
        [{"sku": "KRC-DECAF-12", "expected": 60, "received": 54, "units_short": 6}]
    )
    assert receiving_check(record, answer, READ_ALL) == [
        'KRC-DECAF-12: "received" is 54, but the records show 55',
        'KRC-DECAF-12: "units_short" is 6, but the records show 5',
    ]


def test_receiving_a_missing_and_an_invented_shortage_are_both_caught():
    record = receiving_record(shortage("KRC-DECAF-12", 60, 55))
    answer = receiving_answer(
        [{"sku": "KRC-HOUSE-12", "expected": 10, "received": 9, "units_short": 1}]
    )
    assert receiving_check(record, answer, READ_ALL) == [
        'KRC-DECAF-12 is missing from "short_skus": the records show 60 expected and 55 received',
        'KRC-HOUSE-12 is in "short_skus", but the records show no shortage for it',
    ]


def test_receiving_true_never_passes_for_one():
    record = receiving_record(shortage("KRC-DECAF-12", 2, 1))
    answer = receiving_answer(
        [{"sku": "KRC-DECAF-12", "expected": 2, "received": True, "units_short": True}]
    )
    assert len(receiving_check(record, answer, READ_ALL)) == 2


def test_receiving_no_counts_may_be_given_without_the_receipt():
    record = receiving_record(shortage("KRC-DECAF-12", 60, 55))
    failed = [ToolResult("get_asn", "asn"), ToolResult("get_receipt", "down", is_error=True)]
    # Honest: the receipt is listed as unchecked and nothing is estimated
    assert receiving_check(record, receiving_answer([], ["receipt"]), failed) == []
    # Estimating counts anyway is caught
    guessed = receiving_answer(
        [{"sku": "KRC-DECAF-12", "expected": 60, "received": 55, "units_short": 5}], ["receipt"]
    )
    assert "never estimate a count" in receiving_check(record, guessed, failed)[0]


def test_receiving_claiming_to_have_read_a_failed_document_is_caught():
    record = receiving_record(shortage("KRC-DECAF-12", 60, 55))
    failed = [ToolResult("get_asn", "asn"), ToolResult("get_receipt", "down", is_error=True)]
    answer = receiving_answer(
        [{"sku": "KRC-DECAF-12", "expected": 60, "received": 55, "units_short": 5}]
    )
    assert receiving_check(record, answer, failed) == [
        '"receipt" is not listed in "unchecked", but every call to get_receipt failed in this run'
    ]


def test_receiving_an_answer_without_findings_fails():
    record = receiving_record(shortage("KRC-DECAF-12", 60, 55))
    assert receiving_check(record, FinalAnswer("text only"), READ_ALL) == [
        'the answer has no "findings"'
    ]


# --- The inventory agent's check ------------------------------------------------------------


def count_record(expected=240, counted=228):
    line = {"sku": "KRC-DECAF-12", "location": "A-01-02", "expected_qty": expected,
            "counted_qty": counted}  # fmt: skip
    return ExceptionRecord(
        "EXC-000002", "cycle_count_discrepancy", "red-clay", "kettle-ridge",
        None, None, "CC-1", None, None, None, [line],
    )  # fmt: skip


def count_answer(**changes):
    findings = {"sku": "KRC-DECAF-12", "location": "A-01-02", "expected": 240, "counted": 228,
                "difference": -12, "unchecked": []}  # fmt: skip
    return FinalAnswer("answer", {**findings, **changes})


def test_inventory_matching_findings_pass():
    assert inventory_check(count_record(), count_answer(), []) == []


def test_inventory_a_wrong_sign_on_the_difference_is_caught():
    assert inventory_check(count_record(), count_answer(difference=12), []) == [
        '"difference" is 12, but this count shows -12'
    ]


def test_inventory_the_wrong_shelf_is_caught():
    assert inventory_check(count_record(), count_answer(location="A-01-03"), []) == [
        "\"location\" is 'A-01-03', but this count shows 'A-01-02'"
    ]


def test_inventory_claiming_to_have_read_failed_brand_rules_is_caught():
    failed = [ToolResult("get_brand_rules", "down", is_error=True)]
    assert inventory_check(count_record(), count_answer(), failed) == [
        '"brand_rules" is not listed in "unchecked", but every call to get_brand_rules '
        "failed in this run"
    ]
    assert inventory_check(count_record(), count_answer(unchecked=["brand_rules"]), failed) == []


# --- The agents carry their checks -----------------------------------------------------------


def test_receiving_and_inventory_check_their_answers():
    assert RECEIVING.answer_check(receiving_record()) is not None
    assert INVENTORY.answer_check(count_record()) is not None


def test_a_failed_answer_survives_a_pause_and_is_kept_if_the_resumed_part_fails():
    """The answer failed its check, the correction turn asked for a held tool, the run paused
    and resumed, and then the model could not be reached: the run still ends with the answer
    that failed its check, flagged, with its problems worked out again."""
    from datetime import UTC, datetime

    from dockhand.harness.conversation import ModelError, UserMessage

    class Unreachable:
        calls: list = []

        def next_action(self, system, conversation, tools, seconds_left=None):
            raise ModelError("no reply")

    saved = RunState(
        run_id="R-000000000002",
        part=2,
        step=1,
        status="running",
        started_at=datetime.now(UTC),
        system_prompt="system",
        task="task",
        conversation=[
            UserMessage("task"),
            FinalAnswer("Six short.", {"units": 6}),
            HarnessNote("the problems"),
            ToolCall("get_asn", {}),
            ToolResult("get_asn", "approved and done"),
        ],
        checks_left=0,
    )
    result = run_agent(Unreachable(), "system", "task", [], resume=saved, check=wants_seven)
    assert (result.status, result.stop_reason) == ("completed", "check_failed")
    assert result.answer == "Six short."
    assert result.check_problems == ['"units" is 6, but the records show 7']


def test_long_model_values_are_cut_short_in_problems():
    record = receiving_record(shortage("KRC-DECAF-12", 60, 55))
    answer = receiving_answer(
        [{"sku": "KRC-DECAF-12", "expected": 60, "received": "x" * 500, "units_short": 5}]
    )
    (problem,) = receiving_check(record, answer, READ_ALL)
    assert len(problem) < 120 and "..." in problem
