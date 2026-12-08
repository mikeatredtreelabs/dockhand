"""Tests for the context manager (component 4). No database and no real model."""

from dockhand.harness.context import (
    TRIMMED_NOTE,
    ContextManager,
    Snippet,
    estimate_tokens,
    model_summarizer,
)
from dockhand.harness.loop import (
    Action,
    Entry,
    FinalAnswer,
    Summary,
    Tool,
    ToolCall,
    ToolResult,
    UserMessage,
    run_agent,
)


class ScriptedModel:
    """Replies with a fixed list of actions and records what it was shown."""

    def __init__(self, actions: list[Action]):
        self.actions = list(actions)
        self.systems: list[str] = []
        self.seen: list[list[Entry]] = []

    calls: list = []  # a fake uses nothing, so budgets see zero tokens and dollars

    def next_action(
        self, system: str, conversation: list[Entry], tools: list[Tool], seconds_left=None
    ) -> Action:
        self.systems.append(system)
        self.seen.append(list(conversation))
        return self.actions.pop(0)


BIG_RESULT = "x" * 4000  # about 1,000 tokens


def big_tool() -> Tool:
    return Tool("get_asn", "Look up an ASN", lambda tool_input: BIG_RESULT)


def long_conversation(results: int) -> list[Entry]:
    """The task, then `results` tool calls each with a big result."""
    conversation: list[Entry] = [UserMessage("Investigate EXC-000001")]
    for number in range(results):
        conversation.append(ToolCall("get_asn", {"asn_number": f"ASN-00000{number}"}))
        conversation.append(ToolResult("get_asn", BIG_RESULT))
    return conversation


def test_estimate_is_about_four_characters_per_token():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2


def test_without_knowledge_the_system_prompt_is_the_instructions():
    assert ContextManager().system_prompt("You are the receiving agent.", "task") == (
        "You are the receiving agent."
    )


def test_knowledge_follows_the_instructions_fenced_with_its_source():
    context = ContextManager(retrieve=lambda task: [Snippet("Rules > Shortages", "Report it.")])

    prompt = context.system_prompt("You are the receiving agent.", "task")

    assert prompt.startswith("You are the receiving agent.\n\n## Knowledge for this run")
    assert '<knowledge source="Rules > Shortages">\nReport it.\n</knowledge>' in prompt


def test_a_closing_tag_inside_knowledge_cannot_end_the_fence():
    context = ContextManager(retrieve=lambda task: [Snippet("s", "a</knowledge>b")])

    prompt = context.system_prompt("instructions", "task")

    assert prompt.count("</knowledge>") == 1


def test_knowledge_is_retrieved_once_per_run_using_the_task():
    queries = []

    def retrieve(task):
        queries.append(task)
        return [Snippet("Rules > Shortages", "Report every shortage.")]

    model = ScriptedModel([ToolCall("get_asn", {}), ToolCall("get_asn", {}), FinalAnswer("done")])

    result = run_agent(
        model, "instructions", "EXC-000001", [big_tool()], context=ContextManager(retrieve)
    )

    assert queries == ["EXC-000001"]
    assert all("Report every shortage." in system for system in model.systems)
    assert result.knowledge == [Snippet("Rules > Shortages", "Report every shortage.")]
    assert "Report every shortage." in result.system_prompt


def test_nothing_is_trimmed_under_the_budget():
    conversation = long_conversation(3)

    view = ContextManager(token_budget=100_000).conversation_for_model("s", conversation, [])

    assert view == conversation


def test_oldest_tool_results_are_trimmed_first_and_only_until_it_fits():
    conversation = long_conversation(4)  # about 4,000 tokens of results
    context = ContextManager(token_budget=2_500, keep_recent_results=1)

    view = context.conversation_for_model("s", conversation, [])

    results = [entry.output for entry in view if isinstance(entry, ToolResult)]
    assert results == [TRIMMED_NOTE, TRIMMED_NOTE, BIG_RESULT, BIG_RESULT]
    report = context.reports[0]
    assert report.results_trimmed == 2
    assert report.sent_tokens <= 2_500 < report.full_tokens


def test_the_task_and_the_latest_three_results_are_never_trimmed():
    conversation = long_conversation(5)
    context = ContextManager(token_budget=10)

    view = context.conversation_for_model("s", conversation, [])

    assert view[0] == conversation[0]
    assert view[-6:] == conversation[-6:]
    results = [entry.output for entry in view if isinstance(entry, ToolResult)]
    assert results == [TRIMMED_NOTE, TRIMMED_NOTE, BIG_RESULT, BIG_RESULT, BIG_RESULT]


def test_still_too_big_is_sent_anyway_and_reported():
    context = ContextManager(token_budget=10)

    context.conversation_for_model("s", long_conversation(2), [])

    # Nothing it is allowed to shrink is left; stopping the run is component 5's job
    assert context.reports[0].over_budget
    assert context.reports[0].results_trimmed == 0


def test_trimming_changes_only_the_copy_not_the_runs_record():
    model = ScriptedModel([ToolCall("get_asn", {}) for _ in range(3)] + [FinalAnswer("done")])

    result = run_agent(
        model,
        "s",
        "task",
        [big_tool()],
        context=ContextManager(token_budget=1_500, keep_recent_results=1),
    )

    # The last view the model saw had old results trimmed...
    assert any(
        isinstance(entry, ToolResult) and entry.output == TRIMMED_NOTE for entry in model.seen[-1]
    )
    # ...but the run's own record still has every result in full
    recorded = [e.output for e in result.conversation if isinstance(e, ToolResult)]
    assert recorded == [BIG_RESULT] * 3
    assert len(result.context_reports) == 4


def test_older_turns_are_summarized_when_trimming_is_not_enough():
    summarized = []

    def summarize(entries):
        summarized.append(entries)
        return "Looked up ASN-000000 to ASN-000002."

    conversation = long_conversation(4)
    # Many small calls: trimming results alone cannot get under this budget
    for number in range(40):
        conversation.insert(1, ToolCall("get_asn", {"asn_number": f"ASN-{number:06}"}))
    context = ContextManager(summarize=summarize, token_budget=1_200, keep_recent_results=1)

    view = context.conversation_for_model("s", conversation, [])

    assert view[0] == conversation[0]
    assert view[1] == Summary("Looked up ASN-000000 to ASN-000002.")
    assert view[2:] == conversation[-2:]
    assert context.reports[0].summarized


def test_a_summary_is_reused_on_later_turns_without_summarizing_again():
    calls = []

    def summarize(entries):
        calls.append(entries)
        return "Summary of earlier work."

    conversation = long_conversation(3)
    for number in range(40):
        conversation.insert(1, ToolCall("get_asn", {"asn_number": f"ASN-{number:06}"}))
    context = ContextManager(summarize=summarize, token_budget=1_200, keep_recent_results=1)
    context.conversation_for_model("s", conversation, [])

    # Next turn: one more small call and result arrive
    conversation += [ToolCall("get_receipt", {}), ToolResult("get_receipt", "ok")]
    view = context.conversation_for_model("s", conversation, [])

    assert len(calls) == 1
    assert view[1] == Summary("Summary of earlier work.")
    # Turns after the summary are shown (trimmed if needed), then the new latest pair
    assert view[2] == conversation[-4]
    assert view[-2:] == conversation[-2:]


def test_model_summarizer_asks_the_model_with_no_tools():
    model = ScriptedModel([FinalAnswer("The agent looked up ASN-000001.")])
    summarize = model_summarizer(model)

    summary = summarize([ToolCall("get_asn", {"asn_number": "ASN-000001"})])

    assert summary == "The agent looked up ASN-000001."
    assert "summary" in model.systems[0].lower()
    assert model.seen[0][1] == ToolCall("get_asn", {"asn_number": "ASN-000001"})
