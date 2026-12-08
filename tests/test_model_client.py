"""Tests for the Claude Code model client. A fake runner stands in for the claude command,
so no real model is called."""

import json
import subprocess
import time

import pytest

from dockhand.harness import model_client
from dockhand.harness.conversation import HarnessNote, OutOfTime
from dockhand.harness.loop import FinalAnswer, Summary, Tool, ToolCall, ToolResult, UserMessage
from dockhand.harness.model_client import (
    ClaudeCodeModel,
    ModelError,
    parse_action,
    render_conversation,
)

GET_ASN = Tool("get_asn", "Look up an ASN by number", lambda tool_input: "")


def claude_output(structured, **extra) -> str:
    output = {
        "is_error": False,
        "structured_output": structured,
        "total_cost_usd": 0.01,
        "duration_ms": 1500,
        "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 5},
    }
    output.update(extra)
    return json.dumps(output)


class FakeRunner:
    """Plays the claude command: returns queued results and records each call."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        returncode, stdout = result
        return subprocess.CompletedProcess(command, returncode, stdout, "stderr text")


@pytest.fixture(autouse=True)
def claude_on_path(monkeypatch):
    monkeypatch.setattr(model_client.shutil, "which", lambda name: "/usr/bin/claude")


def test_tool_request_is_parsed_and_usage_recorded():
    runner = FakeRunner(
        (0, claude_output({"action": "call_tool", "tool": "get_asn", "input": {"n": "A"}}))
    )
    model = ClaudeCodeModel(runner=runner)

    action = model.next_action("You are a receiving agent.", [UserMessage("task")], [GET_ASN])

    assert action == ToolCall("get_asn", {"n": "A"})
    assert model.calls[0].output_tokens == 20
    assert model.calls[0].api_equivalent_cost_usd == 0.01


def test_command_switches_off_tools_and_never_passes_an_api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-used")
    runner = FakeRunner((0, claude_output({"action": "final_answer", "answer": "done"})))

    ClaudeCodeModel(runner=runner).next_action("instructions", [UserMessage("t")], [GET_ASN])

    command, kwargs = runner.calls[0]
    assert command[command.index("--tools") + 1] == ""
    assert command[command.index("--model") + 1] == "sonnet"
    assert "--json-schema" in command
    assert "get_asn: Look up an ASN by number" in command[command.index("--system-prompt") + 1]
    assert "ANTHROPIC_API_KEY" not in kwargs["env"]
    assert kwargs["input"].startswith("TASK:\nt")


def test_failed_process_is_retried_then_succeeds():
    runner = FakeRunner(
        (1, ""),
        subprocess.TimeoutExpired("claude", 180),
        (0, claude_output({"action": "final_answer", "answer": "done"})),
    )

    action = ClaudeCodeModel(runner=runner).next_action("s", [UserMessage("t")], [])

    assert action == FinalAnswer("done")
    assert len(runner.calls) == 3


def test_gives_up_after_max_attempts():
    runner = FakeRunner((1, ""), (1, ""), (1, ""))

    with pytest.raises(ModelError, match="failed 3 times"):
        ClaudeCodeModel(runner=runner).next_action("s", [UserMessage("t")], [])


def test_malformed_reply_is_refused_not_retried():
    runner = FakeRunner((0, claude_output({"action": "call_tool"})))

    with pytest.raises(ModelError, match="without a tool name"):
        ClaudeCodeModel(runner=runner).next_action("s", [UserMessage("t")], [])
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    "structured",
    [
        None,
        {"action": "dance"},
        {"action": "final_answer", "answer": "  "},
        {"action": "call_tool", "tool": "get_asn", "input": "not an object"},
    ],
)
def test_parse_action_refuses_bad_replies(structured):
    with pytest.raises(ModelError):
        parse_action({"structured_output": structured})


def test_conversation_is_rendered_with_results_fenced_as_data():
    text = render_conversation(
        [
            UserMessage("Investigate EXC-000003"),
            ToolCall("get_asn", {"asn_number": "ASN-000007"}),
            ToolResult("get_asn", "120 expected"),
            ToolCall("get_receipt", {}),
            ToolResult("get_receipt", "No such receipt", is_error=True),
        ]
    )

    assert 'YOU CALLED: get_asn {"asn_number": "ASN-000007"}' in text
    assert "TOOL RESULT from get_asn:\n<result>\n120 expected\n</result>" in text
    assert "TOOL ERROR from get_receipt" in text
    assert text.endswith("Reply with your next action.")


def test_a_summary_from_the_context_manager_is_labelled_as_one():
    text = render_conversation([UserMessage("Investigate EXC-000003"), Summary("Looked up ASN.")])

    assert "SUMMARY OF YOUR EARLIER WORK (earlier turns, shortened):\nLooked up ASN." in text


def test_each_attempt_gets_only_the_time_the_run_has_left():
    runner = FakeRunner((0, claude_output({"action": "final_answer", "answer": "done"})))

    ClaudeCodeModel(runner=runner).next_action("s", [UserMessage("t")], [], seconds_left=30)

    assert runner.calls[0][1]["timeout"] <= 30


def test_running_out_of_the_runs_time_is_not_retried():
    attempts = []

    def slow_runner(command, **kwargs):
        # Plays a claude process that is still running when its timeout expires
        attempts.append(kwargs["timeout"])
        time.sleep(kwargs["timeout"])
        raise subprocess.TimeoutExpired("claude", kwargs["timeout"])

    with pytest.raises(OutOfTime):
        ClaudeCodeModel(runner=slow_runner).next_action(
            "s", [UserMessage("t")], [], seconds_left=0.05
        )

    assert len(attempts) == 1


def test_a_harness_note_is_labelled_as_one():
    text = render_conversation([UserMessage("t"), HarnessNote("Budget nearly used.")])

    assert "NOTE FROM THE HARNESS:\nBudget nearly used." in text
