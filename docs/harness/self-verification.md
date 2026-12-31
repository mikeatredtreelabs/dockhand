# Self-verification: checking an answer before the run ends

## What it does

Before the loop accepts an agent's final answer, plain code checks the answer's structured findings against records the harness trusts. A mismatch gets the agent one correction turn, with the problem named. An answer that still doesn't match is kept, but the run ends as `check_failed` so a person knows to look.

It catches two kinds of mistakes a person might miss when reviewing:

- **A wrong number.** The receiving agent says 6 bags short when the warehouse system recorded 5, or the inventory agent gets the sign of the difference wrong.
- **Claiming to have read something it couldn't.** The agent leaves the receipt out of `unchecked`, yet every call to `get_receipt` failed in this run.
- **Citing a rule it was never shown.** The answer's `sources` names a knowledge excerpt that wasn't among those the run was given (checked citations, decision 0042; all six agents that search the knowledge base).

It is the harness's answer to the "self-verification" gap in `AGENTS.md` (decision 0036). The earlier, narrower form still applies: `create_adjustment` only ever applies the difference the exception's latest count found (decision 0011).

## How it works

```mermaid
flowchart TD
    A["Model gives a final answer<br/>with findings"] --> C{"Agent has a check,<br/>or cites sources?"}
    C -- no --> E["Run ends: final_answer"]
    C -- yes --> K["Check: plain code compares the findings<br/>with the exception record and the tool results,<br/>and each cited source with the excerpts given"]
    K -- "matches" --> E
    K -- "problems, correction left,<br/>not a last turn" --> N["Harness note: the problems,<br/>in the harness's words"]
    N --> M["Model looks again<br/>(tools allowed) and answers again"]
    M --> K
    K -- "still wrong, or no turn left" --> F["Run ends with that answer:<br/>check_failed, problems recorded"]
    K -- "the check itself crashed" --> F
    F --> P["Console flags the exception:<br/>'Answer does not match the records'"]
```

Step by step:

1. The model returns a final answer. If the agent defines a check (`AgentDefinition.check_answer`), the loop runs it with the answer and the conversation so far (`run_check` in `harness/loop.py`). If the agent cites sources (`AgentDefinition.cites_sources`), the loop also runs the harness's citation check against the excerpts the run was given; the two lists of problems are joined, each problem said once.
2. A check returns a list of problems in plain words; an empty list means the answer passed. The outcome is recorded as an `answer_checked` event, so the trace shows every check.
3. If there are problems, the agent has a correction left (one per run, saved with the run's state as `checks_left`) and this was not a last turn forced by the budget, the loop adds a harness note (`CHECK_NOTE` in `harness/checks.py`) listing the problems, and asks the model again. It may call tools again; the budget still decides whether the turn happens.
4. If the corrected answer passes, the run ends normally. If not, or if no turn was left, the run ends with the agent's latest answer and the stop reason `check_failed`; `RunResult.check_problems` and the `run_ended` event hold the problems. The answer is never thrown away: a failed answer stays in the conversation (which is saved after every step), so if the correction turn ends in a limit or a failure instead of an answer, even after the run paused for a person and resumed, the run ends with the answer that failed the check.
5. A check that crashes is a bug in our code, not the agent's mistake: the answer is flagged (`the harness could not check this answer`) without a correction turn.

### What each agent's check compares

The checks live in `src/dockhand/agents/checks.py`. Each compares only facts code can work out exactly:

| Agent | Compared with | Checked |
|---|---|---|
| Receiving | The exception record: each short SKU the warehouse system found when the delivery was received | Every recorded short SKU is listed and no other; `expected`, `received` and `units_short` match exactly. If the ASN or receipt couldn't be read, no SKUs may be listed (never estimate a count). `earlier_shortages` equals the count `get_history` returned in this run, unless the history is listed as unchecked (decision 0037); whether that count makes a repeat issue is the procedure's judgment and is left to the evals |
| Inventory | The exception record: the cycle count's SKU, shelf, expected and counted | `sku`, `location`, `expected`, `counted`, and `difference` (counted minus expected) match exactly |
| Both | This run's tool results | A document left out of `unchecked` was read successfully at least once |
| All six that search the knowledge base (receiving, inventory, fulfillment, damage, billing, brand support) | The labels of the knowledge excerpts in this run's system prompt, kept in the run's saved state so a resumed run uses the same ones | Every label in `sources` is one the run was given (capital letters and extra spaces don't count); a run given knowledge must include `sources` (an empty list is allowed). This proves the agent cited something it was shown, not that the excerpt supports its conclusion (decision 0042) |

Numbers must match in type too, so `true` never passes for `1`.

### Where it shows

- **Trace:** `answer_checked` events ("matches the records", or the problems), in `python -m dockhand.events trace RUN_ID` and on the console's run page.
- **Run page:** a "Knowledge and sources cited" card lists each excerpt the run was given, marked cited or not, and any cited label that was never given.
- **Exceptions queue:** an exception whose latest run ended `check_failed` shows "Answer does not match the records: check it".
- **Command line:** an agent's output lists the problems.

## Design decisions and tradeoffs

- **Plain code, not a second model.** A model judging a model costs a call, can be wrong in the same way, and needs its own evals. The facts checked here are exact, so code is cheaper, free to run, and always gives the same result.
- **Only facts code can work out exactly.** Whether a recount is needed, who must approve or whether the brand must be told depends on the 3PL's procedures and each brand's rules, which live in the knowledge base. Checking them in code would mean writing the 3PL's rules a second time, in a place a 3PL can't change. Those stay with the evals and the person reviewing.
- **Trusted records only.** The truth is the exception record, written by the warehouse system's own code when it found the problem, and the tool results of this run. Never the model's own words.
- **One correction, then a person.** Like the repair turn for an unusable reply (component 6). More turns would cost more and rarely help; a model that gets the same number wrong twice needs a person.
- **Flag, don't block.** A failed check never stops the run without an answer and never invents one. The agent's answer, the problems and the full trace go to a person.
- **Per agent, opt in.** The loop knows only the shape of a check (answer and conversation in, problems out). Receiving and inventory have one; other agents can add one the same way. Agents without a check behave exactly as before.
- **Citations are the harness's own check.** Every agent that searches needs the same rule, so it lives in `harness/checks.py` (`citation_problems`) rather than in each agent's check, and shares the one correction turn (decision 0042).
- **In tests, off by default.** Most tests script a placeholder answer because they test something else; `tests/conftest.py` switches checks (the citation check too) off unless a test is marked `answer_checks`.

## In short

Before a receiving or inventory run ends, plain code compares the agent's numbers with what the warehouse system recorded, and makes sure it doesn't claim to have read a document it couldn't. For all six agents that search the knowledge base, it also makes sure every rule the answer cites was really given to the agent. A mismatch gets one correction turn with the problem spelled out. If it's still wrong, the answer is kept but flagged in the console for a person.
