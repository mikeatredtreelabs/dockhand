"""Component 4: the context manager.

The model remembers nothing between calls, so before every turn the harness hands it a
complete package to read. The context manager decides what goes in that package. It has
three jobs:

1. Assemble the system prompt: the agent's instructions, then knowledge retrieved for
   this run (the 3PL's procedures and the brand's rules). Retrieval happens once, at the
   start of the run, using the task as the search; every later turn reuses the result.
2. Keep the package under a token budget. Each turn it estimates the size, and if it is
   too big it shrinks the oldest, bulkiest parts first:
     a. replace old tool results with a short note (free: no model call);
     b. if that is not enough, replace the older turns with a summary (costs a model call).
3. Report what it did each turn, so a run can show how big its context was.

It only changes the copy the model reads. The loop keeps the full conversation, because
that is the run's record (the audit trail and saved runs are built from it later).

The harness does not know where knowledge comes from. It is given a `Retriever`, a function
from the task text to snippets that is already limited to the run's 3PL and brand. In
Dockhand that function searches the knowledge base (dockhand/knowledge), and the 3PL and
brand filter is part of the database query, not the prompt.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from dockhand.harness.conversation import (
    Entry,
    FinalAnswer,
    HarnessNote,
    Model,
    ModelError,
    Summary,
    Tool,
    ToolCall,
    ToolResult,
    UserMessage,
)

logger = logging.getLogger(__name__)

# Models count text in tokens, roughly three quarters of a word. There is no exact counter
# for Claude available through the subscription, so the harness estimates: about four
# characters per token for English. The budget leaves room for the estimate being off.
CHARS_PER_TOKEN = 4

# Roughly the formatting the model client adds around each entry ("TOOL RESULT from ...")
ENTRY_OVERHEAD_TOKENS = 10

# Default budget for one turn's package. Sonnet can read far more, but every token is
# resent every turn, so the budget is about cost as much as the model's limit.
DEFAULT_TOKEN_BUDGET = 24_000

TRIMMED_NOTE = (
    "[Removed to save space: this earlier result is no longer shown. "
    "Call the tool again if you need it.]"
)


def estimate_tokens(text: str) -> int:
    """A rough token count: characters divided by four, rounded up."""
    return -(-len(text) // CHARS_PER_TOKEN)


# --- Knowledge -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Snippet:
    """One piece of knowledge retrieved for a run.

    source: where it came from, for example "Kettle Ridge Coffee: handling rules > Shortages".
    """

    source: str
    text: str


# The task text in, the most relevant snippets out, already limited to the run's scope
Retriever = Callable[[str], list[Snippet]]

KNOWLEDGE_INTRO = """\
## Knowledge for this run

The excerpts below were chosen for this task from the 3PL's written procedures and this
brand's rules. They are written by the 3PL and are the rules to follow. When one of them
decides the outcome, name its source, copied exactly from its source="...". If they do not
cover something, say so instead of guessing.
"""


def knowledge_section(snippets: list[Snippet]) -> str:
    """The retrieved snippets as a section of the system prompt, each fenced in tags."""
    blocks = []
    for snippet in snippets:
        # A closing tag inside the text would end the fence early, so it is removed
        text = snippet.text.replace("</knowledge>", "")
        source = snippet.source.replace('"', "'")
        blocks.append(f'<knowledge source="{source}">\n{text}\n</knowledge>')
    return KNOWLEDGE_INTRO + "\n" + "\n\n".join(blocks)


# --- Summaries -----------------------------------------------------------------------------

# Earlier turns in, a short summary out
Summarizer = Callable[[list[Entry]], str]

SUMMARY_INSTRUCTIONS = """\
You are helping an agent that is part way through a task. Its conversation has grown too
long to send in full, so the earlier part is being replaced with a summary.

Read the earlier conversation and give a final answer containing only the summary: what the
agent has looked up so far and the facts and numbers it found (document numbers, SKUs,
quantities, costs, rules). Keep every number exactly as it appeared. Do not add advice,
conclusions or anything that is not in the conversation. Keep it under 200 words.
"""


def model_summarizer(model: Model) -> Summarizer:
    """Make a summarizer that asks a model (with no tools) for the summary."""

    def summarize(entries: list[Entry]) -> str:
        request = UserMessage("Summarize the earlier conversation that follows.")
        action = model.next_action(SUMMARY_INSTRUCTIONS, [request, *entries], [])
        if not isinstance(action, FinalAnswer):
            raise ValueError("The summarizer asked for a tool instead of giving a summary.")
        return action.text

    return summarize


# --- Measuring -----------------------------------------------------------------------------


def _entry_text(entry: Entry) -> str:
    match entry:
        case (
            UserMessage(text=text)
            | FinalAnswer(text=text)
            | Summary(text=text)
            | HarnessNote(text=text)
        ):
            return text
        case ToolCall(tool=tool, input=tool_input):
            return f"{tool} {json.dumps(tool_input)}"
        case ToolResult(tool=tool, output=output):
            return f"{tool} {output}"
    return ""


def conversation_tokens(conversation: list[Entry]) -> int:
    return sum(estimate_tokens(_entry_text(e)) + ENTRY_OVERHEAD_TOKENS for e in conversation)


def tools_tokens(tools: list[Tool]) -> int:
    """The tool list also goes to the model every turn, so it counts against the budget."""
    return sum(
        estimate_tokens(f"{t.name} {t.description} {json.dumps(t.input_schema)}") for t in tools
    )


# --- The context manager -------------------------------------------------------------------


@dataclass(frozen=True)
class ContextReport:
    """What the context manager did on one turn. Sizes are estimates, in tokens."""

    turn: int
    full_tokens: int  # the system prompt, tools and the whole conversation
    sent_tokens: int  # what was actually sent after shrinking
    results_trimmed: int  # old tool results replaced by a note (on this turn's copy)
    summarized: bool  # older turns are covered by a summary
    over_budget: bool  # still too big after shrinking everything it was allowed to


@dataclass
class ContextManager:
    """Builds what the model reads on each turn of one run. Create one per run.

    retrieve: finds knowledge for the task; None means the agent gets no knowledge section.
    summarize: shortens older turns when trimming is not enough; None means never summarize.
    token_budget: the most the package should be, estimated in tokens.
    keep_recent_results: how many of the latest tool calls and results are never shrunk.
        The agent is usually still working with them. Trimming a result the agent still
        needs makes it call the tool again, which can repeat until the run's turn limit.
    """

    retrieve: Retriever | None = None
    summarize: Summarizer | None = None
    token_budget: int = DEFAULT_TOKEN_BUDGET
    keep_recent_results: int = 3
    snippets: list[Snippet] = field(default_factory=list)
    reports: list[ContextReport] = field(default_factory=list)
    # True if the knowledge search failed and the run went ahead without knowledge
    retrieval_failed: bool = False
    # Once older turns are summarized, the summary is kept and reused on later turns:
    # (number of conversation entries it covers, starting after the task; the summary)
    _summary: tuple[int, str] | None = None

    def system_prompt(self, instructions: str, task: str) -> str:
        """Job 1, once per run: retrieve knowledge for the task and assemble the prompt."""
        if self.retrieve is not None:
            try:
                self.snippets = self.retrieve(task)
            except Exception:
                # Component 6: a failed search (for example the database is down) must not
                # crash the run. The agent works without the knowledge section; its
                # instructions still apply, and the tools may still answer. The error is
                # logged for a person and never shown to the model.
                logger.exception("Knowledge search failed; running without knowledge")
                self.retrieval_failed = True
        if not self.snippets:
            return instructions
        return f"{instructions}\n\n{knowledge_section(self.snippets)}"

    def conversation_for_model(
        self, system_prompt: str, conversation: list[Entry], tools: list[Tool]
    ) -> list[Entry]:
        """Job 2, every turn: a copy of the conversation that fits the budget, if it can.

        Never shrunk: the task (the first entry) and the latest `keep_recent_results` tool
        calls with their results. If the package is still too big after shrinking
        everything else, it is sent anyway and the report says so; stopping a run that is
        over its limits is the job of budgets (component 5).
        """
        fixed = estimate_tokens(system_prompt) + tools_tokens(tools)
        full = fixed + conversation_tokens(conversation)

        def fits(entries: list[Entry]) -> bool:
            return fixed + conversation_tokens(entries) <= self.token_budget

        # The loop adds a call and its result together, so the latest N pairs are the last
        # 2N entries. They are the same in the conversation and in the copy.
        recent = min(2 * self.keep_recent_results, len(conversation) - 1)

        view = self._apply_summary(conversation)
        protected = len(view) - recent  # entries from here on are never shrunk
        trimmed = 0
        # Step a: replace old tool results with a note, oldest first, only until it fits
        for index in range(1, protected):
            if fits(view):
                break
            entry = view[index]
            if isinstance(entry, ToolResult) and entry.output != TRIMMED_NOTE:
                view[index] = ToolResult(entry.tool, TRIMMED_NOTE, entry.is_error)
                trimmed += 1

        # Step b: still too big, so replace everything between the task and the recent
        # entries with one summary. The summary is kept for later turns.
        if not fits(view) and self.summarize:
            older = view[1:protected]
            # Nothing to do if there is nothing older, or only the existing summary
            only_summary = len(older) == 1 and isinstance(older[0], Summary)
            if older and not only_summary:
                covered = len(conversation) - 1 - recent
                try:
                    self._summary = (covered, self.summarize(older))
                    view = self._apply_summary(conversation)
                except (ModelError, ValueError):
                    # Component 6: the summary is an extra model call that can fail too.
                    # Without it the context stays over budget, and the budget turns the
                    # next turn into the last one (component 5).
                    logger.exception("Summarizing earlier turns failed")

        self.reports.append(
            ContextReport(
                turn=len(self.reports) + 1,
                full_tokens=full,
                sent_tokens=fixed + conversation_tokens(view),
                results_trimmed=trimmed,
                summarized=self._summary is not None,
                over_budget=not fits(view),
            )
        )
        return view

    def _apply_summary(self, conversation: list[Entry]) -> list[Entry]:
        """The conversation with any earlier summary in place of the turns it covers."""
        if self._summary is None:
            return list(conversation)
        covered, text = self._summary
        return [conversation[0], Summary(text), *conversation[1 + covered :]]
