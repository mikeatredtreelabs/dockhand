# 0007: How evals work

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Phase 2 includes the first eval scenarios: running the real agent on situations with known answers and scoring the results. The tests (with a scripted fake model) cannot show whether the agent reasons well. Four things needed deciding: how answers are scored, which scenarios to start with, who pays, and where evals run. Runs are kept cheap (decisions 0005 and 0006).

## Options considered

**Scoring.**

| Option | For | Against |
|---|---|---|
| A. Structured findings in the final answer, checked by code | Free, exact, repeatable; every check is readable code; the facts can feed Phase 3's approval screen | A small change to the answer format and the model client; checks facts, not writing quality |
| B. A second model call grades the answer | Can judge wording and reasoning | A call per scenario; the grader can be wrong and needs checking too; the grading model is an open decision |
| C. Search the text for expected words | No agent changes | Brittle: "three bags" fails, "do not notify" matches "notify" |

**Budget.** Use the demo 3PL's $5 a month, or a separate budget for evals.

**Where they run.** In CI on every push (needs model access CI doesn't have, and costs money each time), or by hand, with CI checking the eval code with a fake model.

## Decision

Approved by Mike on 2026-12-08:

1. **Scoring by structured findings (option A).** `FinalAnswer` gains an optional `findings` object; the receiving agent's instructions describe its shape; `scoring.py` compares it with each scenario's answer key.
2. **Eight receiving scenarios**: within and above tolerance, a 0% brand, a required recount, mixed lines, a tool outage, prompt injection, and another brand's ASN.
3. **A separate $5 monthly eval budget.** Evals run on their own database, `dockhand_eval`, which has its own copy of the knowledge base and its own run ledger. Each scenario runs once by default (about $1 for all eight); `--repeat N` for consistency.
4. **By hand with the real model.** CI runs `tests/test_evals.py` with a scripted fake model.

Scenario files are TOML, read with Python's built-in `tomllib`, so no new library.

## Consequences

- Every agent built from now on describes its findings and gets its own scenarios (the inventory and fulfillment agents next).
- A change to instructions, knowledge or the model should be followed by an eval run; the baseline is in `docs/evals.md` (8 of 8, $0.99).
- Writing quality is not scored. A model-as-judge check can be added later if needed.
- Phase 6 builds on this: evals that block a release when the score drops.
