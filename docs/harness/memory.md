# Memory across sessions: what happened before, from the records

## What it does

Each run starts with an empty conversation: the model remembers nothing between calls, and the harness only saves a run so that run can carry on (component 9). Memory across sessions lets an agent see what happened in earlier runs' work. Without it, the receiving agent treats every short truck as the first one, even when the same supplier has shorted the same brand twice this month.

The receiving agent now has a fourth lookup, `get_history`: this brand's earlier receiving shortages from the same supplier, in the 90 days before the exception it is working. The receiving procedure says what that history means. Two or more earlier shortages from that supplier make a **repeat issue**: the proposal says so, and the account manager raises it with the supplier.

This is the harness's answer to the "memory across sessions" gap in `AGENTS.md` (decision 0037), built for receiving first.

## How it works

```mermaid
flowchart TD
    R["Receiving run on EXC-...<br/>(scope: 3PL, brand, exception, set by the harness)"] --> T["Model calls get_history<br/>(no input)"]
    T --> P{"Permission hook:<br/>get_history is read"}
    P --> Q["SQL, as the read-only agent user:<br/>this exception's ASN supplier and date,<br/>then earlier receiving shortages with<br/>the same 3PL, brand and supplier, within 90 days"]
    Q --> F["Facts written by code:<br/>supplier, how many, how many on these SKUs,<br/>the 5 most recent (number, date, ASN, SKUs and units short)"]
    F --> M["Model applies the procedure:<br/>2 or more = repeat issue"]
    M --> A["Final answer with findings:<br/>earlier_shortages, repeat_issue"]
    A --> C["Self-verification: earlier_shortages<br/>must equal what get_history returned"]
```

Step by step:

1. **The question comes from the run, not the model.** `get_history` takes no input. It reads the run's 3PL, brand and exception number from `RunScope`, which the harness sets. The model can't ask about another brand, another supplier or another date.
2. **One query finds this exception's supplier and date.** It joins the exception to its ASN and requires both to belong to the run's 3PL and brand. If they don't (an exception whose ASN is another brand's), the tool answers "No history" and reveals nothing.
3. **A second query counts the earlier shortages.** It looks for receiving shortages with the same 3PL, brand and supplier, created before this exception and within 90 days of it, open or resolved. It counts them all and lists the 5 most recent.
4. **Only code-written facts come back.** Each shortage is its exception number, date, ASN number and each short SKU with units short, taken from the exception record the warehouse system wrote. It never returns text a model or a person wrote, and never an earlier run's answer.
5. **The procedure decides what it means.** The rule (two or more in 90 days is a repeat; another supplier's shortages don't count) lives in the 3PL's knowledge base, in `receiving-shortages.md`, not in code. A 3PL with a different rule edits its document.
6. **The answer is checked.** The agent reports `earlier_shortages` and `repeat_issue` in its findings. Self-verification (decision 0036) checks the count against what `get_history` returned in this run. Whether the count makes a repeat is the procedure's judgment, so the evals score it, not the check.

## Design decisions and tradeoffs

| Choice | Instead of | Why |
|---|---|---|
| Facts read from the warehouse's records | Notes the model writes for its future self | A model-written note can carry a mistake, or an instruction injected through a tool result, into every later run (*memory poisoning*). Records can't. The cost: the agent doesn't remember its own reasoning, only what happened. |
| A tool the agent calls | Code adding the history to the task text | The agent asks when it needs it, the call is recorded and checked like any lookup, and other agents can get the same kind of tool. It costs one turn, so the run limit went from 5 to 6 turns. |
| The supplier and date from the run's exception | Inputs the model chooses | Least privilege: the model can't look beyond what this exception is about. |
| The 3PL and brand in the SQL query | Trusting the exception number alone | The tenant wall is in the query itself, as for every other tool (`AGENTS.md`, security rules). |
| The rule in the procedure | A threshold in code | The policy belongs to the business; the harness only supplies facts. |
| 90 days, the 5 most recent listed, all counted | Everything ever | Keeps the tool result small and the prompt short. A count stays exact even when the list is cut. |
| Receiving first | Every agent at once | One agent, one rule, two new evals. Others follow the same pattern when asked. |

The extra turn: receiving now needs four lookups and an answer. With 5 turns that used every turn, so a self-verification correction or a repair of an unusable reply could never happen. The owner raised the default run limit to 6 turns (`RunLimits.max_turns`, the demo 3PLs' settings, and what a new 3PL gets). Token and dollar limits are unchanged, and admins can still set 1 to 10 turns.

## Evals

Two receiving scenarios use history (the loader adds earlier trucks and resolved exceptions from `[[history]]` entries):

- `09-repeat-supplier`: two earlier shortages from the same supplier in 90 days, so `earlier_shortages = 2` and `repeat_issue = true`.
- `10-other-supplier-history`: two recent shortages from the brand's other supplier and one from this supplier 120 days ago, so `earlier_shortages = 0` and `repeat_issue = false`.

`tests/test_receiving_history.py` checks the walls without a model: another supplier, older than 90 days, later than this exception, another brand (even with the same supplier name), and a run without an exception.

## In short

The receiving agent can look up what happened before: how often this supplier has shorted this brand lately. The answer comes from the warehouse's own records through a read-only tool, walled to the run's 3PL and brand in SQL, never from notes a model wrote. The 3PL's procedure says what a repeat means, and the harness checks that the agent reported the count it was given.
