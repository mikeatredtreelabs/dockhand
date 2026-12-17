# 0036: Checking an agent's answer before the run ends

## Context

`AGENTS.md` lists self-verification as a known gap: the harness checking the work before a run finishes. Until now the only check that an agent's numbers were right was the person reviewing its proposal, plus the evals (which run on fixed scenarios, not on live work). A narrow form already existed (decision 0011): `create_adjustment` applies only the difference the exception's latest count found, so a wrong number can't reach the warehouse through that tool. But the proposal a person reads could still carry a misread count, or claim a document was read when its tool failed.

The owner chose to build this before memory across sessions, so the checks also cover answers that will later use history, and to start with receiving and inventory, whose answers are numbers code can work out exactly.

## Options

1. **Leave it to the person reviewing.** Free, but people skim numbers that look plausible.
2. **A second model that reviews the answer.** Can judge anything, but costs a call per run, can be wrong the same way, and needs its own evals.
3. **Plain code that compares the structured findings with trusted records, with one correction turn.** (Chosen.) Free, exact and repeatable, but only covers facts code can work out.
4. **Where in the harness:** an after-tool hook (component 7), a stop condition (component 5), or a step where the loop accepts a final answer (component 1). (The last: it is the one place every answer passes, and the correction turn works like component 6's repair turn.)

## Choice

Option 3, in the loop.

- `run_agent` takes an optional `check`: answer and conversation in, a list of problems out (`harness/checks.py`). Problems get one correction turn per run (`checks_left`, saved with the run's state, so a resumed run keeps its count) with a harness note naming them. An answer that still fails, or whose correction turn can't happen, ends the run with that answer and the new stop reason `check_failed`. A crashing check flags the answer without a correction turn. Every check is an `answer_checked` event.
- `AgentDefinition.check_answer` holds an agent's check; the shared runner and the resume path bind it to the exception's record. Checks for receiving and inventory are in `agents/checks.py`: short SKUs and their numbers against the exception record, the count's SKU, shelf, quantities and difference against its record, and "a document not listed as unchecked was read successfully at least once".
- Judgments that depend on the 3PL's procedures or brand rules are not checked in code.
- The console's exceptions queue flags an exception whose run ended `check_failed`; the run page and the command-line trace show each check.
- Tests switch checks off unless marked `answer_checks` (`tests/conftest.py`), because most tests script placeholder answers.

## Consequences

- A wrong number or a false "I read it" in a receiving or inventory proposal is caught before a person sees it, fixed by the agent once, or flagged.
- A correction turn costs one more model call when it happens. Runs that pass cost nothing extra.
- The harness, receiving and inventory changed, so the eval gate runs every agent's evals on this change.
- Other agents can add a check the same way: billing (the credit equals billed minus re-priced) and brand support (order and tracking numbers in a reply match the records) are the natural next ones.
