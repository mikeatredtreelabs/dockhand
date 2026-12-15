# Prompt files: where the agents' instructions live

Each agent's instructions, the job description Claude reads before anything else, are kept in their own Markdown file, not in Python code. There is one file per agent in [`src/dockhand/agents/prompts/`](../../src/dockhand/agents/prompts/):

| Prompt file | Agent |
|---|---|
| `supervisor.md` | Supervisor: reads a message and routes it |
| `receiving.md` | Receiving: a truck that arrived short of its ASN |
| `inventory.md` | Inventory: a shelf count that doesn't match the system |
| `fulfillment.md` | Fulfillment: an order the picker couldn't finish |
| `damage.md` | Damage and claims: damaged goods at the dock or after delivery |
| `billing.md` | Billing: a disputed invoice line |
| `brand_support.md` | Brand support: a brand's question |
| `briefing.md` | Operations briefing: the daily summary |

Decision 0029 records why.

## What it does

An agent in Dockhand is a description, not a program: its instructions, the names of the tools it may ask for, and how its task is worded. The harness runs every agent the same way. Prompt files split that description in two:

- **The prompt file** holds the instructions: plain English, read by Claude.
- **The agent's Python file** (`agents/<agent>.py`) holds the rest: the tool names, the function that turns an exception or message into the task text, the agent's settings, and one line that loads its prompt file:

```python
INSTRUCTIONS = load_prompt("fulfillment")
```

The prose in a prompt file changes for different reasons, and gets checked differently, from the code around it. A wording fix, a new procedure step, or a correction the evals pointed to is a change to one text file that anyone can read and compare line by line. No Python changes, and the evals are its test.

## How it works, step by step

```mermaid
flowchart TD
    F["1. Prompt file<br/>agents/prompts/fulfillment.md<br/>(written once, for any 3PL)"] --> L["2. load_prompt('fulfillment')<br/>agents/prompt_files.py<br/>when the program starts"]
    L --> D["3. The agent's definition<br/>agents/fulfillment.py: INSTRUCTIONS"]
    D --> R["4. A run starts<br/>agents/common.py"]
    T[("warehouse.threepls<br/>the 3PL's name")] --> R
    R --> I["5. instructions_for(...)<br/>fills in {threepl_name}"]
    I --> V["6. Fingerprint and full text saved<br/>dockhand.instruction_versions"]
    I --> H["7. The harness<br/>harness/loop.py"]
    H --> C["8. Context manager adds the knowledge,<br/>model client adds the reply rules and tools"]
```

1. **The prompt file** is written once, for any 3PL. Where the 3PL's name goes it says `{threepl_name}` (decision 0028). It names no 3PL, no brand and no business number that belongs to a 3PL; those come from the 3PL's knowledge base and settings.
2. **`load_prompt`** in `agents/prompt_files.py` reads the file when the agent's Python module is first imported, so when the program starts. A missing or empty file stops the program right away, with the file's name, instead of failing in the middle of a run. The whole file is the prompt, exactly as written: no header is removed and nothing is filled in at this point. Line endings are always read as `\n`, so the same file gives the same text on Windows and Linux.
3. **The agent's definition** keeps the text as `INSTRUCTIONS`, so the rest of the code uses it exactly as before.
4. **A run starts** in `agents/common.py` (or, for the supervisor, `messages/route.py`).
5. **`instructions_for`** fills in the 3PL's name from its record in `warehouse.threepls`.
6. **The audit trail** saves the filled-in text and its fingerprint (a short hash) in `dockhand.instruction_versions`, so any run can be checked later against exactly what that agent was told (component 8).
7. **The harness** runs the agent loop with those instructions.
8. **The context manager** adds the knowledge found for this run (component 4), and the model client adds the rules for how to reply and the list of tools (component 2). The prompt file holds only the agent's own part.

## Where the files are, and why there

The prompt files live inside the Python package, next to the agents that use them. The website's API imports some agent modules (for example, to read a message), and the API is deployed to Vercel from this repository. Files inside `src/dockhand/` always travel with the code, so every program that imports an agent has its prompt. They are read with Python's `importlib.resources`, the standard way to read files that ship inside a package.

## Design decisions and tradeoffs

- **One Markdown file per agent, the whole file is the prompt.** No header, front matter or template language. What you read in the file is exactly what Claude reads (apart from the 3PL's name). Markdown because the instructions are already written as headed sections and lists, and GitHub shows it nicely.
- **Loaded at start, not on every run.** A broken prompt file is found when the program starts. The cost is that a changed prompt needs the program restarted (the worker, or the next command), which suits a file that changes through a reviewed pull request.
- **A prompt change is still a reviewed change.** Moving the text out of Python does not make it a setting anyone can edit in production. It is versioned in git, changed through a pull request, and tested by the evals, because a prompt change can make an agent worse without breaking a single test. The run records the fingerprint of the exact text it used.
- **Not per 3PL.** Every 3PL uses the same prompt files. What differs by 3PL comes from data: its name (filled in), its procedures and brand rules (the knowledge base), and its limits and enabled actions (its settings). A 3PL editing its own prompts would be a different feature, with its own security questions: whoever edits an agent's instructions can steer it.
- **Security does not depend on the prompt.** Tenant walls, permissions and limits are enforced in code and in the database. A prompt may describe a rule, but nothing breaks if the model ignores it.
- **The move changed no text.** When the instructions moved out of Python, each agent's fingerprint was checked before and after and came out identical, so the audit trail's versions carry on and no evals needed rerunning.
- **Tests guard the files** (`tests/test_agent_instructions.py`): each agent reads its own file, every file belongs to an agent, a missing or empty file stops at start, and every prompt has the `{threepl_name}` blank and names no 3PL.

## How to change an agent's instructions

1. Edit `src/dockhand/agents/prompts/<agent>.md`.
2. Run that agent's evals (`uv run --env-file .env python -m dockhand.evals <agent>`); see [`../evals.md`](../evals.md).
3. Open a pull request with the eval result. After it merges, restart anything long-running (the worker) so it loads the new text.

## In short

Each agent's job description is a Markdown file in `src/dockhand/agents/prompts/`, loaded once when the program starts. The agent's Python file keeps only its tool names, its task wording and its settings. The text is written for any 3PL, with the 3PL's name filled in when a run starts, and every run records exactly which text it used. Prompt changes are still reviewed and tested like code; they just no longer require touching code.
