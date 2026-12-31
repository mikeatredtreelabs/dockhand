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

One check is the harness's own, for every agent that searches the knowledge base: checked
citations (decision 0042, citation_problems below). Each source the answer cites must be
an excerpt the run was actually given. The loop adds its problems to the agent's own, so
they share the one correction turn.
"""

from collections.abc import Callable
from typing import Any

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


# --- Checked citations (decision 0042) -----------------------------------------------------


def same_source(label: str) -> str:
    """A source label in the form two labels are compared in: capital letters and runs of
    spaces don't count, so "kettle ridge coffee: handling rules >  Storage" still matches."""
    return " ".join(label.split()).casefold()


def citation_problems(findings: Any, retrieved: list[str]) -> list[str]:
    """Every source the answer cites must be one the run was given (decision 0042).

    findings: the final answer's structured findings, whose "sources" lists the labels of
        the knowledge excerpts that decided the outcome, copied from their source="..."
    retrieved: the labels of the excerpts the harness put in this run's system prompt

    This proves the agent cited something it was really shown, not that the excerpt
    supports its conclusion: that would take a judge model, and is not built. A run given
    no knowledge passes with no "sources" or an empty list; one given knowledge must say
    which excerpts it relied on (an empty list is allowed: nothing may have applied).
    """
    if not isinstance(findings, dict):
        return ['the answer has no "findings"'] if retrieved else []
    if "sources" not in findings:
        if not retrieved:
            return []
        return ['"sources" is missing: list the source labels of the excerpts you relied on']
    cited = findings["sources"]
    if not isinstance(cited, list) or not all(isinstance(label, str) for label in cited):
        return ['"sources" must be a list of source labels']
    given = {same_source(label) for label in retrieved}
    problems = [
        f'"sources" cites "{cut(label)}", which was not among the knowledge excerpts given to '
        'you in this run; copy each label exactly from an excerpt\'s source="..."'
        for label in cited
        if same_source(label) not in given
    ]
    return problems


def cut(text: str) -> str:
    """Text the model wrote, cut short for a problem message if it is long."""
    return text if len(text) <= 80 else text[:77] + "..."
