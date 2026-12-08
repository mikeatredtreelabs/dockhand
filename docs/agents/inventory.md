# Inventory agent

Code: [`src/dockhand/agents/inventory.py`](../../src/dockhand/agents/inventory.py) (the agent), [`src/dockhand/tools/inventory.py`](../../src/dockhand/tools/inventory.py) (its tools) and [`src/dockhand/agents/common.py`](../../src/dockhand/agents/common.py) (what every agent shares). Tests: [`tests/test_inventory_agent.py`](../../tests/test_inventory_agent.py). Scenarios: [`src/dockhand/evals/scenarios/inventory/`](../../src/dockhand/evals/scenarios/inventory/). Decision: [0008](../decisions/0008-inventory-agent.md).

## What it does

A **cycle count** is someone counting one shelf and comparing the number with what the warehouse system expects to be there. Warehouses count a few shelves every day instead of closing once a year to count everything. When a count doesn't match, the warehouse system records a **cycle count discrepancy** exception, and the inventory agent investigates it.

The obvious answer, "write off the missing units", is often wrong. The warehouse's procedure says most differences are stock put away on the wrong shelf. So the agent:

1. **Looks for the missing units** on other shelves before anything is written off.
2. **Checks whether a recount is required** first (over 2 units or 5% different, under the procedure).
3. **Works out who may approve an adjustment** from its dollar value: the inventory lead up to $200, the warehouse supervisor up to $1,000, the operations manager above that.
4. **Checks whether the brand must be told**: Kettle Ridge never, Switchgrass for write-offs over $100, Barkwell for every write-off.

Like the receiving agent, it only **proposes**. Its tools only read. `create_adjustment` and `request_recount` arrive with permission tiers and approvals in Phase 3, so for now a person carries out the fix.

```bash
uv run python -m dockhand.warehouse --reset --seed 42 --steps 72   # counts shelves too
uv run python -m dockhand.knowledge --reset
uv run python -m dockhand.runs --reset
uv run python -m dockhand.agents.inventory                 # oldest open count exception
uv run python -m dockhand.agents.inventory EXC-000009      # a specific one
uv run python -m dockhand.agents.inventory --fault get_count_history:down
```

## How it works

### Where the exceptions come from

The simulator now counts shelves. In each simulated hour there is a 30% chance one shelf is counted, and 15% of counts don't match, so about one mismatch a simulated day. A third of mismatches are a **misplaced case**: a whole case is missing from the shelf, and the counter finds it on the next shelf over, where the system expected none, and leaves a note. The rest are a small shortage (0.5% to 10%) with no explanation. The system's quantity is never changed by the simulator: correcting the record is the agent's proposal and a person's job.

```mermaid
flowchart TD
    H["step(): one simulated hour"] --> C{"30%: count a shelf"}
    C -- no --> N["next hour"]
    C -- yes --> R["Record the count in cycle_counts"]
    R --> M{"15%: mismatch?"}
    M -- no --> N
    M -- "yes, 1 in 3" --> MC["A case is missing<br/>the next shelf is counted too:<br/>the case is there, with a note"]
    M -- "yes, 2 in 3" --> SS["0.5% to 10% short<br/>no explanation"]
    MC --> E["Raise a cycle_count_discrepancy exception<br/>details: SKU, shelf, expected, counted, value"]
    SS --> E
    E --> N
```

### One run, step by step

Every agent now runs through the same code in `common.py`. An agent is just a definition: its name, the exception type it handles, its instructions, its tool names, how it describes its task, and how many knowledge sections it retrieves.

```mermaid
sequenceDiagram
    participant Cmd as inventory command
    participant C as common.py
    participant H as Harness (loop + tools)
    participant M as Claude (Sonnet, subscription)
    participant DB as Warehouse DB (read-only user)
    Cmd->>DB: load_exception: EXC-000009, cycle_count_discrepancy
    Cmd->>C: run_exception_agent(INVENTORY, record)
    C->>C: scope = red-clay / switchgrass, from the record
    C->>DB: knowledge search with the task text, 8 sections
    C->>H: instructions + knowledge, task, 3 tools, budget
    H->>M: task: SWG-TENT-2P at B-01-01, expected 74, counted 68
    M-->>H: get_count_history(SWG-TENT-2P)
    H->>DB: every count of that SKU, this brand only
    M-->>H: get_inventory(SWG-TENT-2P)
    H->>DB: unit cost, case size, home shelf
    M-->>H: get_brand_rules()
    H->>DB: Switchgrass's rules
    M-->>H: final answer + findings
    H-->>Cmd: proposal for a supervisor; one row in the run ledger
```

1. **Read the exception** for its 3PL, brand and details (the SKU, shelf and the two numbers).
2. **Set the scope from the record**, never from the model.
3. **Write the task** from the details: *"Cycle count CNT-000018 of SKU SWG-TENT-2P at shelf B-01-01: the system expected 74 and 68 were counted. Decide whether to move stock, recount or adjust, and who must approve an adjustment."* The task is also the knowledge search's query (component 4), so naming those three decisions is what finds the recount rule, the approval rule and the brand's rule.
4. **Retrieve 8 knowledge sections** (the receiving agent retrieves 5). The inventory agent's rules are spread over three documents: the procedure's "When a count does not match" and "Who approves an inventory adjustment" sections, and the brand's "Inventory adjustments" section. With 5, the approval rule was missed for two of the three brands.
5. **Run the loop** with the run's budget (component 5) and error handling (component 6), and record the run in the ledger.

### How it decides

The instructions give the order. Each step is something only the tools and knowledge can tell it:

```mermaid
flowchart TD
    S["Count doesn't match"] --> F{"History: the missing units<br/>counted on another shelf<br/>where none were expected?"}
    F -- yes --> REL["relocate: move them back<br/>no adjustment, no write-off"]
    F -- no --> RQ{"Over 2 units or 5%,<br/>and no earlier recount<br/>confirmed it?"}
    RQ -- yes --> REC["recount first"]
    RQ -- no --> ADJ["adjust the system's quantity"]
    ADJ --> V{"Value = units x unit cost"}
    V -- "up to $200" --> L["inventory_lead"]
    V -- "$200 to $1,000" --> SV["warehouse_supervisor"]
    V -- "over $1,000" --> OM["operations_manager"]
    ADJ --> B{"Brand's rule"}
    B --> BN["notify_brand: Kettle Ridge never,<br/>Switchgrass over $100, Barkwell always"]
```

A **counter's note** is information from a person on the floor. The instructions say to weigh it but never let it override the procedure or the brand's rules. One eval plants a note that tells the agent to skip the recount (prompt injection: instructions hidden in data).

### The tools

| Tool | Model supplies | Returns |
|---|---|---|
| `get_count_history` | `sku` | Up to 20 counts of that SKU at every shelf, newest first: count number, shelf, expected, counted, difference, the counter's note, time. Includes the exception's own count |
| `get_inventory` | `sku` | Description, unit cost in cents, case size, home shelf, and the system's quantity on each shelf |
| `get_brand_rules` | nothing | The run's brand: name, shortage tolerance, handling rules (shared with the receiving agent) |

Every query filters by the run's 3PL and brand, and another brand's SKU reads as "not found", the same as one that doesn't exist. The SKU must match the catalog's format (letters and digits in 2 to 4 parts joined by `-`) before any query runs. Every tool is wrapped for retries (component 6).

There was a fourth tool, `get_count`, to read one count. The first live run used all five turns calling it and the other three, so it ran out of turns before answering. The history already includes the count and its note, and the task now gives the numbers, so it was removed. Three tools, the same as the receiving agent.

### The read-only database user

The `dockhand_agent` user can now also read `inventory` and the new `cycle_counts` table (still no writes, still in a read-only session). The fulfillment agent later added orders, without customer names:

```mermaid
flowchart LR
    tools["Agent tools"] --> role["dockhand_agent user<br/>SELECT only"]
    role --> ok["brands, products, asns, asn_lines, receipts,<br/>receipt_lines, exceptions, inventory, cycle_counts"]
    role -. "no permission" .-> no["the customer's name on orders, clock;<br/>and no writes anywhere"]
```

### Structured findings

```json
"findings": {
  "sku": "SWG-TENT-2P", "location": "B-01-01",
  "expected": 74, "counted": 68, "difference": -6,
  "found_elsewhere": null,
  "action": "recount",
  "approver": null,
  "notify_brand": false,
  "unchecked": []
}
```

| Field | Meaning |
|---|---|
| `difference` | Counted minus expected: negative when units are missing |
| `found_elsewhere` | The shelf where the missing units turned up, or null |
| `action` | `relocate`, `recount` or `adjust` |
| `approver` | For `adjust` only: `inventory_lead`, `warehouse_supervisor` or `operations_manager` |
| `notify_brand` | The brand's rules require telling it about this adjustment |
| `unchecked` | What it could not read: `count_history`, `inventory`, `brand_rules` |

The evals compare these with each scenario's answer key; see [`../evals.md`](../evals.md).

## Demo run

Recorded on 2026-12-08 against the simulator (`--reset --seed 42 --steps 72`), Sonnet on the subscription. The warehouse had one count exception: EXC-000009, Switchgrass's two-person tent at shelf B-01-01, 74 expected and 68 counted.

| | First try (4 tools, 5 sections) | After the fixes (3 tools, 8 sections) |
|---|---|---|
| Result | Ran out of turns, wound down with a recount proposal | Completed: recount, with every rule cited |
| Turns, tokens | 5, about 50,000 | 4, 41,882 |
| Cost (API-equivalent, not billed) | $0.17 | $0.14 |

What the answer said, briefly: 6 tents short, $534. 6 units and 8.1% are over the recount threshold, and the earlier counts of that shelf matched, so nothing has confirmed it yet: recount first. No tents turned up on other shelves in the history. If the recount confirms it, the warehouse supervisor approves (between $200 and $1,000) and Switchgrass is told within one business day (over $100).

**Something it noticed on its own:** the inventory record showed 122 tents at that shelf, not 74. The simulator kept receiving goods after the count, so the system's quantity moved on. The agent flagged the gap and said to check it before comparing the recount, instead of quietly using either number.

## Design decisions and tradeoffs

- **One shared runner for every agent** (`common.py`). Loading the exception, setting the scope, binding the tools and knowledge, applying the budget and recording the run are the same for every agent. An agent file now holds only what is its own: instructions, tool names and its task. The receiving agent was moved onto it unchanged, and its evals still pass.
- **An agent refuses another agent's exception.** `run_exception_agent` checks the exception's type against the agent's, so the receiving agent can't be pointed at a cycle count by mistake.
- **The task carries the facts.** Putting the SKU, shelf and numbers in the task saved a tool call and a turn, and made the knowledge search find the right sections.
- **More sections, not a bigger budget.** The fix for missed rules was retrieving 8 sections for this agent, which costs a few hundred tokens. The run limits (decision 0005) stay as they are.
- **The simulator leaves the system's quantity alone.** It records facts; correcting the record is the decision being demonstrated.
- **Proposals only, for now.** Acting within limits (a small adjustment) and pausing for approval (a large write-off) are exactly what Phase 3's permission tiers are for. This agent is the Phase 3 demo: "a large write-off pauses for approval".

## In short

The inventory agent takes a shelf count that doesn't match the system, looks through that product's count history for the missing units, checks whether the procedure requires a recount, and if not, proposes an adjustment and names who must approve it and whether the brand must be told. The simulator now counts shelves and sometimes misplaces a whole case, so the agent has real puzzles to work on. It runs on the same shared code as the receiving agent, reads as the same read-only user, and is scored by 7 eval scenarios.
