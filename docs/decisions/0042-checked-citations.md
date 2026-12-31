# 0042: Checked citations

## Context

Six agents search the knowledge base (receiving, inventory, fulfillment, damage, billing and brand support). Each excerpt they are given carries a label, `document title > section heading`, for example `Kettle Ridge Coffee: handling rules > Receiving shortages`, and the instructions asked the agent to name the rule that decided its answer. But that name was only in the free-text answer: no field held it, no code checked it, and no eval measured it. An agent could name a rule it was never shown, and when an answer was wrong there was no quick way to tell whether the search missed the right rule or the agent ignored it.

The RAG study note listed "checked citations" as not built. The owner chose to build it first, before hybrid search and reranking, and decided: strict (a bad citation gets the correction turn, then the run is flagged), for all six agents at once, with about $4 of January's eval budget for the reruns.

## Options

1. **Leave citations in the free text.** Free, but unchecked and unmeasurable.
2. **A judge model that reads the answer and the excerpts and says whether they support it.** Checks the most, but costs a call per run, can be wrong itself and needs its own evals.
3. **A `sources` field in the findings, checked by plain code against the excerpts the run was given.** (Chosen.) Free and exact; proves the agent cited something it was really shown, not that the excerpt supports its conclusion.
4. **Strict or advisory.** Advisory records a bad citation and lets the run carry on; strict treats it like any failed answer check. (Strict, the owner's choice: it matches how receiving and inventory answers are checked.)

## Choice

Option 3, strict, for all six agents.

- **The field.** Each of the six prompt files asks for `"sources"` in the findings: the label of each excerpt that decides the outcome, copied exactly from its `source="..."`, or an empty list if none applied. The knowledge section's introduction (`KNOWLEDGE_INTRO`, `harness/context.py`) says the same.
- **The check is the harness's own** (`citation_problems` in `harness/checks.py`), not an agent's: every agent that searches needs the same rule. A cited label must match one the run was given, ignoring capital letters and extra spaces. A run given knowledge must include the field; a run given none needs no field but may not cite anything.
- **The loop runs it** when `run_agent(check_sources=True)`, adding its problems to the agent's own check's (each problem said once), so both share the one correction turn and the `check_failed` ending of decision 0036. `AgentDefinition.cites_sources` turns it on; the shared runner and the resume path pass it.
- **What the run was given is saved.** The labels go into the run's saved state (`RunState.sources`), so a run that pauses for a person and resumes hours later is checked against what it was given at the start (a resumed part searches nothing). A state saved before this change has no labels and is not citation-checked: it can't be checked fairly. `RunResult.knowledge_sources` carries them for every part.
- **Evals measure it.** An answer key may list `sources_include`: excerpts a correct answer must cite. A failure says whose fault it was: `not retrieved` (the search never gave the agent that excerpt: fix the knowledge or the query) or `retrieved, not cited` (fix the instructions). A label that names no section of the demo knowledge base is refused when the scenario loads. 22 of the six agents' 46 scenarios have one, where a single procedure section or brand rule decides the outcome.
- **The console shows it.** The run page has a "Knowledge and sources cited" card: each excerpt given, marked cited or not, and any cited label that was never given.
- Tests switch the citation check off unless marked `answer_checks`, like the agents' own checks (`AgentDefinition.checks_sources`, `tests/conftest.py`).

## Consequences

- An agent can no longer cite a rule it wasn't shown without a correction turn and, failing that, a flag for a person.
- A wrong answer in an eval now says whether retrieval or the model was at fault, for the scenarios with `sources_include`.
- It does not check that the excerpt supports the conclusion. That needs a judge model (option 2), not built.
- A correction turn costs one more model call, and uses one of the run's 6 turns. The cheaper Haiku agents (receiving, fulfillment, brand support) may copy labels less exactly; the evals show whether they do.
- Six prompt files and the harness changed, so the eval gate runs every agent's evals on this change. Locally, the six agents' evals are rerun on January's eval budget.
- Measured on 2026-12-31 by the eval gate on pull request #58: every agent passed every scenario on its first try (all ten at their baselines), including the Haiku agents, for $1.42.
- Not built still: hybrid search (keywords plus meaning) and reranking.
