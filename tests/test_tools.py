"""Tests for the tool system: validation, scope from the harness, result formatting."""

from datetime import date

import pytest

from dockhand.harness.loop import FinalAnswer, ToolCall, ToolResult, run_agent
from dockhand.harness.tools import (
    Field,
    RunScope,
    ToolRegistry,
    ToolSpec,
    format_result,
    validate_input,
)

ASN_FIELD = Field("asn_number", "string", "The ASN number", max_length=20, pattern=r"ASN-\d{6}")
SCOPE = RunScope(threepl_id="red-clay", brand_id="kettle-ridge")


def recording_spec(seen: list) -> ToolSpec:
    def handler(scope: RunScope, tool_input: dict):
        seen.append((scope, tool_input))
        return {"asn_number": tool_input["asn_number"], "expected": 120}

    return ToolSpec("get_asn", "Look up an ASN", [ASN_FIELD], handler)


def test_bound_tool_runs_with_the_harness_scope_and_returns_json():
    seen: list = []
    registry = ToolRegistry()
    registry.register(recording_spec(seen))

    [tool] = registry.bind(SCOPE)
    output = tool.run({"asn_number": "ASN-000007"})

    assert seen == [(SCOPE, {"asn_number": "ASN-000007"})]
    assert output == '{"asn_number": "ASN-000007", "expected": 120}'


def test_input_schema_is_shown_to_the_model():
    registry = ToolRegistry()
    registry.register(recording_spec([]))

    [tool] = registry.bind(SCOPE)

    assert tool.input_schema == {
        "type": "object",
        "properties": {
            "asn_number": {
                "type": "string",
                "description": "The ASN number",
                "maxLength": 20,
                "pattern": r"ASN-\d{6}",
            }
        },
        "required": ["asn_number"],
        "additionalProperties": False,
    }


@pytest.mark.parametrize(
    ("tool_input", "problem"),
    [
        ({}, "missing required field 'asn_number'"),
        ({"asn_number": 7}, "'asn_number' must be of type string"),
        ({"asn_number": "ASN-1"}, "'asn_number' is not in the expected format"),
        ({"asn_number": "A" * 21}, "'asn_number' is longer than 20 characters"),
        ({"asn_number": "ASN-000007", "brand_id": "switchgrass"}, "unexpected field 'brand_id'"),
    ],
)
def test_bad_input_is_refused(tool_input, problem):
    assert validate_input([ASN_FIELD], tool_input) == [problem]


def test_booleans_do_not_count_as_numbers():
    qty = Field("qty", "integer", "Units")

    assert validate_input([qty], {"qty": True}) == ["'qty' must be of type integer"]
    assert validate_input([qty], {"qty": 3}) == []


def test_optional_field_may_be_left_out():
    note = Field("note", "string", "Optional note", required=False)

    assert validate_input([note], {}) == []


def test_tool_may_not_take_scope_from_the_model():
    sneaky = ToolSpec(
        "get_orders", "List orders", [Field("brand_id", "string", "Brand")], lambda s, i: []
    )

    with pytest.raises(ValueError, match="harness supplies the run's scope"):
        ToolRegistry().register(sneaky)


def test_duplicate_tool_names_are_refused():
    registry = ToolRegistry()
    registry.register(recording_spec([]))

    with pytest.raises(ValueError, match="already registered"):
        registry.register(recording_spec([]))


def test_bind_can_pick_a_subset_of_tools():
    registry = ToolRegistry()
    registry.register(recording_spec([]))
    registry.register(ToolSpec("get_receipt", "Look up a receipt", [], lambda s, i: {}))

    assert [tool.name for tool in registry.bind(SCOPE, ["get_receipt"])] == ["get_receipt"]


def test_format_result_handles_text_and_dates():
    assert format_result("plain text") == "plain text"
    assert format_result({"b": 1, "a": date(2026, 12, 7)}) == '{"a": "2026-12-07", "b": 1}'


class ScriptedModel:
    def __init__(self, actions):
        self.actions = list(actions)

    calls: list = []  # a fake uses nothing, so budgets see zero tokens and dollars

    def next_action(self, system, conversation, tools, seconds_left=None):
        return self.actions.pop(0)


def test_loop_reports_invalid_input_to_the_model_and_carries_on():
    seen: list = []
    registry = ToolRegistry()
    registry.register(recording_spec(seen))
    model = ScriptedModel(
        [
            ToolCall("get_asn", {"asn_number": "ASN-000007", "brand_id": "switchgrass"}),
            FinalAnswer("ok"),
        ]
    )

    result = run_agent(model, "system", "task", registry.bind(SCOPE))

    assert seen == []  # the tool never ran
    assert result.conversation[2] == ToolResult(
        "get_asn", "Invalid input: unexpected field 'brand_id'", is_error=True
    )
    assert result.status == "completed"
