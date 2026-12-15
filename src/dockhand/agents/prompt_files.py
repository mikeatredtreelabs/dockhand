"""Agents' instructions, kept in prompt files rather than in code (decision 0029).

Each agent's instructions (its job description, the text Claude reads first) live in their
own Markdown file, `agents/prompts/<agent>.md`. The agent's Python file only loads it:

    INSTRUCTIONS = load_prompt("fulfillment")

Why a separate file: the instructions are prose that people review and change for reasons
that have nothing to do with the code (wording, a procedure, a mistake the evals found).
Kept apart, a prompt change is a change to one text file that anyone can read and diff, the
code around it stays untouched, and the evals are the test for it. Prompt files are loaded
once, when the agent's module is imported, so a missing or empty file stops the program at
start instead of in the middle of a run.

The whole file is the prompt, exactly as written: no header is stripped and nothing is
filled in here. The 3PL's name is a blank, `{threepl_name}`, filled in from the 3PL's record
when a run starts (`instructions_for` in agents/common.py, decision 0028). The files ship
inside the Python package, so every program that imports an agent has them.
"""

from importlib import resources

# The folder of prompt files, inside this package
PROMPTS = resources.files("dockhand.agents") / "prompts"


class PromptFileError(Exception):
    """A prompt file is missing or empty. Raised when the agent's module is imported."""


def load_prompt(agent: str) -> str:
    """The instructions in `agents/prompts/<agent>.md`, exactly as written."""
    path = PROMPTS / f"{agent}.md"
    if not path.is_file():
        raise PromptFileError(f"No prompt file for the {agent} agent: prompts/{agent}.md")
    # Read as text, so line endings are always "\n" whatever the checkout uses, and the
    # same file always gives the same instructions fingerprint (component 8)
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        raise PromptFileError(f"The prompt file prompts/{agent}.md is empty.")
    return text
