# 0029: Agents' instructions in prompt files

## Context

Each agent's instructions (its job description, 30 to 70 lines of plain English) were a Python string, `INSTRUCTIONS = """..."""`, at the top of the agent's module. So prose and code shared a file: a wording change was a change to Python, a reviewer had to find the text among imports and functions, and the agent's file was mostly words. Decision 0028 had just made the instructions the same for every 3PL, which made them a natural thing to keep on their own.

## Options

1. **Keep them in Python.** One file per agent, read top to bottom. But prose and code change for different reasons and are reviewed differently.
2. **A prompt file per agent, loaded when the program starts.** The text on its own, in Markdown; the agent's Python file loads it by name.
3. **Prompts in the database, editable at run time.** Changes without a deploy, per 3PL if wanted. But a prompt change can make an agent worse without breaking a test, so it should go through review and evals; and whoever can edit an agent's instructions can steer it, which would need its own permissions and audit.
4. **A prompt management service or template library.** More than eight files need, and a new library needs the owner's approval.

## Choice

Option 2. One Markdown file per agent in `src/dockhand/agents/prompts/<agent>.md`; `load_prompt` in `src/dockhand/agents/prompt_files.py` reads it with `importlib.resources` when the agent's module is imported, and stops the program if the file is missing or empty. The whole file is the prompt, exactly as written. The files are inside the package so they ship wherever the code does, including the API on Vercel, which imports some agent modules.

## Consequences

- An agent's Python file now holds only its tool names, task wording and settings; its instructions are a text file anyone can read and diff.
- A prompt change is still a pull request, tested with the agent's evals, and a long-running program (the worker) must be restarted to load it.
- The text did not change: each agent's instructions fingerprint was the same before and after the move, so the audit trail's versions carry on and no evals needed rerunning.
- Tests check that each agent reads its own file, that every file belongs to an agent, that a missing or empty file fails at start, and (decision 0028) that every prompt has the `{threepl_name}` blank and names no 3PL.
- Explained in `docs/agents/prompt-files.md`.
