"""Tests for the agent loop, using a scripted fake model. No real model is called."""

from dockhand.harness.loop import (
    Action,
    Entry,
    FinalAnswer,
    Tool,
    ToolCall,
    ToolResult,
    UserMessage,
    run_agent,
)


class ScriptedModel:
    """Replies with a fixed list of actions, in order, and records what it was shown."""

    def __init__(self, actions: list[Action]):
        self.actions = list(actions)
        self.seen: list[list[Entry]] = []

    def next_action(self, system: str, conversation: list[Entry], tools: list[Tool]) -> Action:
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def echo_tool(calls: list[dict]) -> Tool:
    def run(tool_input: dict) -> str:
        calls.append(tool_input)
        return f"ASN {tool_input['asn_number']}: 120 expected"

    return Tool("get_asn", "Look up an ASN", run)


def test_final_answer_on_first_turn_ends_the_run():
    model = ScriptedModel([FinalAnswer("Nothing to do.")])

    result = run_agent(model, "system", "task", tools=[])

    assert result.status == "completed"
    assert result.answer == "Nothing to do."
    assert result.turns == 1
    assert result.conversation == [UserMessage("task"), FinalAnswer("Nothing to do.")]


def test_tool_request_is_run_and_its_result_sent_back():
    calls: list[dict] = []
    model = ScriptedModel(
        [ToolCall("get_asn", {"asn_number": "ASN-000007"}), FinalAnswer("6 units short.")]
    )

    result = run_agent(model, "system", "Investigate EXC-000003", tools=[echo_tool(calls)])

    assert calls == [{"asn_number": "ASN-000007"}]
    assert result.status == "completed"
    assert result.turns == 2
    # On its second turn the model sees the task, its own request and the tool's result
    assert model.seen[1] == [
        UserMessage("Investigate EXC-000003"),
        ToolCall("get_asn", {"asn_number": "ASN-000007"}),
        ToolResult("get_asn", "ASN ASN-000007: 120 expected"),
    ]


def test_model_is_sent_the_whole_conversation_every_turn():
    calls: list[dict] = []
    model = ScriptedModel(
        [
            ToolCall("get_asn", {"asn_number": "A"}),
            ToolCall("get_asn", {"asn_number": "B"}),
            FinalAnswer("done"),
        ]
    )

    run_agent(model, "system", "task", tools=[echo_tool(calls)])

    assert [len(seen) for seen in model.seen] == [1, 3, 5]


def test_unknown_tool_is_not_run_and_the_model_is_told():
    model = ScriptedModel([ToolCall("delete_everything", {}), FinalAnswer("ok")])

    result = run_agent(model, "system", "task", tools=[])

    assert result.conversation[2] == ToolResult(
        "delete_everything", "No tool named 'delete_everything' is available.", is_error=True
    )
    assert result.status == "completed"


def test_run_stops_at_the_turn_limit():
    calls: list[dict] = []
    model = ScriptedModel([ToolCall("get_asn", {"asn_number": "A"})] * 5)

    result = run_agent(model, "system", "task", tools=[echo_tool(calls)], max_turns=3)

    assert result.status == "max_turns"
    assert result.answer is None
    assert result.turns == 3
    assert len(calls) == 3
