# 0037: Memory across sessions, from the records

## Context

`AGENTS.md` lists memory across sessions as a known gap: an agent recalling earlier work, for example earlier exceptions for the same brand. Component 4 manages memory within a run and component 9 saves a run so it can carry on, but every new run starts empty. The receiving agent couldn't see that a supplier had shorted the same brand twice this month, which is exactly what an account manager wants to know.

The owner chose receiving first, and a tool the agent calls.

## Options

1. **Notes the model writes** at the end of a run, stored and handed to later runs. Flexible, but a mistake or an injected instruction in one run reaches every later one (memory poisoning), and the notes drift from the records.
2. **Code adds the history to the task** when the run starts. Uses no turn, but every run pays for it whether needed or not, and it isn't a recorded lookup.
3. **A read tool that returns facts code writes from the warehouse's records.** (Chosen.)
4. **What counts as history:** any shortage for the brand, or only the same supplier's. (The same supplier: that is who the account manager talks to. Another supplier's shortages say nothing about this one.)
5. **Earlier runs' answers as well as the records.** (No: they are model-written, so option 1's risk again.)

## Choice

Option 3.

- `get_history` (`src/dockhand/tools/warehouse.py`, tier `read` in `policies/default.toml`) takes no input. From the run's scope it reads the exception's ASN supplier and date, then the brand's earlier receiving shortages from that supplier within 90 days: how many, how many on the same SKUs, and the 5 most recent with their short SKUs and units. Both queries filter by the run's 3PL and brand.
- The rule lives in the receiving procedure (`src/dockhand/knowledge/demo/receiving-shortages.md`): two or more earlier shortages from that supplier in 90 days make a repeat issue, which the proposal names and the account manager raises with the supplier.
- The receiving agent's findings gain `earlier_shortages` and `repeat_issue`, and `history` can be listed as unchecked. Self-verification checks `earlier_shortages` against the tool's result. `repeat_issue` is the procedure's judgment, scored by the evals.
- The receiving evals' loader takes `[[history]]` entries. Two new scenarios: `09-repeat-supplier` and `10-other-supplier-history`.
- **Run limit: 6 turns.** Four lookups and an answer used all 5 turns, leaving no room for a self-verification correction or a repair turn. The owner raised the default (`RunLimits`), the demo 3PLs' settings and what new 3PLs get to 6 turns. Tokens, dollars and time are unchanged.

## Consequences

- A receiving proposal now says when a supplier keeps shorting a brand, from facts no model wrote.
- One more tool call per receiving run (about a cent on Haiku). Every agent may now take a sixth turn, which only costs when used; the token and dollar limits still cap a run.
- The knowledge base, the harness's default limits and receiving all changed, so the eval gate runs every agent's evals on this change.
- With the fourth lookup, the receiving agent on Haiku sometimes tried to run tools itself inside the Claude Code call, got "No such tool available", and gave up (3 of 10 scenarios). The same answer had shown up before in billing, damage, inventory and brand support evals. The reply section every agent gets now says the model has no tools of its own and should ask the harness (`harness/model_client.py`, `docs/harness/02-model-client.md`); receiving then passed 10 of 10, 66 of 66 checks, $0.10.
- Other agents can get the same kind of tool: inventory (earlier counts that were off on the same shelf), damage (a carrier's earlier claims), billing (a brand's earlier disputes).
