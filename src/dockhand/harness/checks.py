"""Self-verification: plain code checks an agent's final answer before the run ends.

The model can misread a number or claim it read a document whose tool call failed. A person
reviewing the answer might not notice, so before the loop accepts a final answer it hands
the answer to the agent's check, if it has one. A check is ordinary code that compares the
answer's structured findings with records the harness trusts (for example the shortage the
warehouse system worked out when the delivery was received) and with what the tools
actually returned in this run. It never calls a model.

When a check finds problems, the loop gives the agent one correction turn, with the
problems in the harness's own words (CHECK_NOTE), like the repair turn for an unusable
reply (component 6). If the corrected answer still fails, or no turn is left, the run ends
with its answer and the stop reason "check_failed", so a person sees that the answer did
not match the records. A check never blocks a run or invents an answer.

What a check may compare is the agent's business, so each agent defines its own (see
agents/checks.py); the loop only knows the shape: answer and conversation in, a list of
problems out (empty means the answer passed).
"""

from collections.abc import Callable

from dockhand.harness.conversation import Entry, FinalAnswer, ToolResult

# Problems in plain words, one per item; an empty list means the answer passed
AnswerCheck = Callable[[FinalAnswer, list[Entry]], list[str]]

CHECK_NOTE = (
    "The harness checked your final answer against the records and found problems:\n"
    "{problems}\n"
    "Look again with your tools if you need to, then give your final answer again, with "
    "findings that match what the records and tools show."
)


def describe_problems(problems: list[str]) -> str:
    """The problems as a list a model (or a person reading the trace) can follow."""
    return "\n".join(f"- {problem}" for problem in problems)


def tools_that_only_failed(conversation: list[Entry]) -> set[str]:
    """Tools that were called in this run and returned an error every time.

    A check uses this to catch an answer that says a document was read when every attempt
    to read it failed. A tool that was never called is not in the set: not looking is not
    the same as claiming to have read it.
    """
    called: set[str] = set()
    succeeded: set[str] = set()
    for entry in conversation:
        if isinstance(entry, ToolResult):
            called.add(entry.tool)
            if not entry.is_error:
                succeeded.add(entry.tool)
    return called - succeeded
