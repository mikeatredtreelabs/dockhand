# 0008: The inventory agent, cycle counts in the simulator, and shared agent code

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Phase 2's second agent handles cycle count discrepancies: a shelf counted with a different number from what the warehouse system expects. Five things needed deciding: what the agent may do, where its exceptions come from, the brand rules it follows, how it is evaluated, and whether agents share code. Building it then surfaced a sixth, how many knowledge sections an agent retrieves.

## Options considered

**What the agent may do.** Propose only, with read-only tools, or add `create_adjustment` and `request_recount` now. Writing tools without permission tiers would mean either an agent that changes stock unchecked, or an approval system built ahead of Phase 3.

**Where exceptions come from.** Add cycle counts to the simulator, or build them only as eval fixtures. Without the simulator there is nothing for the live demo to work on.

**Shared code.** Copy the receiving agent's runner into the inventory agent, or move the common parts into one module. Copying means two places to fix every harness change, and six more agents to come.

**Knowledge retrieval.** With the default of 5 sections, the inventory agent missed the approval rule for two of three brands: its rules are spread over the procedure's two sections and the brand's own section. Raise the default for every agent, or let each agent set its own number.

## Decision

Approved by Mike on 2026-12-08:

1. **Proposals only.** Read-only tools: `get_count_history`, `get_inventory` and the shared `get_brand_rules`. Adjusting and requesting recounts wait for Phase 3.
2. **The simulator counts shelves.** A 30% chance per simulated hour of counting a shelf, 15% of counts mismatched (about one a simulated day). A third of mismatches are a misplaced case found on the next shelf, with the counter's note; the rest are 0.5% to 10% short. Counts use their own random generator (seed + 1), so the receiving history of a seed is unchanged.
3. **Brand rules for write-offs.** Switchgrass: report write-offs over $100. Barkwell: report every write-off. Kettle Ridge: no report. Approval by value follows the existing procedure: inventory lead up to $200, warehouse supervisor up to $1,000, operations manager above.
4. **Seven eval scenarios**, and evals organized per agent: each agent has its own scenario folder, fixture loader and answer key fields; scoring and the runner are shared.
5. **Shared agent code** in `agents/common.py`. An agent is a definition: name, exception type, instructions, tool names and its task text. The receiving agent was moved onto it unchanged.
6. **Each agent sets its knowledge limit.** Receiving keeps 5; inventory uses 8. The task text names the SKU, shelf and the decisions to make, because it is also the search query.

After the first live run used all five turns, the planned `get_count` tool was dropped: the history includes the count and its note, and the task gives the numbers.

## Consequences

- The `dockhand_agent` database user can now read `inventory` and `cycle_counts` (nine warehouse tables).
- A new agent is mostly instructions, a tool list and scenarios; the fulfillment agent is next.
- The inventory agent becomes Phase 3's demo: a small adjustment runs within limits, a large write-off pauses for approval.
- The demo run limits (decision 0005) are unchanged.
