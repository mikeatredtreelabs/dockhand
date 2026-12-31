# Inventory agent

Code: [`src/dockhand/agents/inventory.py`](../../src/dockhand/agents/inventory.py) (the agent), [`src/dockhand/tools/inventory.py`](../../src/dockhand/tools/inventory.py) (its read tools), [`src/dockhand/tools/actions.py`](../../src/dockhand/tools/actions.py) (its acting tools, from Phase 3) and [`src/dockhand/agents/common.py`](../../src/dockhand/agents/common.py) (what every agent shares). Tests: [`tests/test_inventory_agent.py`](../../tests/test_inventory_agent.py), [`tests/test_actions.py`](../../tests/test_actions.py). Scenarios: [`src/dockhand/evals/scenarios/inventory/`](../../src/dockhand/evals/scenarios/inventory/). Decisions: [0008](../decisions/0008-inventory-agent.md), [0011](../decisions/0011-acting-tools-and-approvals.md).

## What it does

A **cycle count** is someone counting one shelf and comparing the number with what the warehouse system expects to be there. Warehouses count a few shelves every day instead of closing once a year to count everything. When a count doesn't match, the warehouse system records a **cycle count discrepancy** exception, and the inventory agent investigates it.

The obvious answer, "write off the missing units", is often wrong. The warehouse's procedure says most differences are stock put away on the wrong shelf. So the agent:

1. **Looks for the missing units** on other shelves before anything is written off.
2. **Checks whether a recount is required** first (over 2 units or 5% different, under the procedure).
3. **Works out who may approve an adjustment** from its dollar value: the inventory lead up to $200, the warehouse supervisor up to $1,000, the operations manager above that.
4. **Checks whether the brand must be told**: Kettle Ridge never, Switchgrass for write-offs over $100, Barkwell for every write-off.

Since Phase 3 it also **acts**, the first agent that changes the warehouse. It files a recount request when the procedure needs one, and corrects the system's quantity once a count is confirmed. The harness decides each time, from the policy file and the 3PL's settings: a correction worth up to $200 (the demo 3PL's limit) runs at once; a bigger one is held as an approval request for a person, and the run pauses until they decide (component 9). Moving a misplaced case back and telling the brand stay in its proposal, for a person (see "Acting" below and [`../harness/07-hooks-and-permissions.md`](../harness/07-hooks-and-permissions.md)).

```bash
uv run python -m dockhand.warehouse --reset --seed 42 --steps 72   # counts shelves too
uv run python -m dockhand.knowledge --reset
uv run python -m dockhand.runs --reset
uv run python -m dockhand.approvals --reset               # demo settings: both actions on, $200 limit
uv run python -m dockhand.agents.inventory                 # oldest open count exception
uv run python -m dockhand.agents.inventory EXC-000009      # a specific one
uv run python -m dockhand.agents.inventory --fault get_count_history:down
uv run python -m dockhand.warehouse --steps 1              # carries out requested recounts
uv run python -m dockhand.approvals                        # what is waiting for a person
uv run python -m dockhand.approvals approve APR-000001 --by "Dana Ruiz" --note "Recount ok"
```

## How it works

### Where the exceptions come from

The simulator now counts shelves. In each simulated hour there is a 30% chance one shelf is counted, and 15% of counts don't match, so about one mismatch a simulated day. A third of mismatches are a **misplaced case**: a whole case is missing from the shelf, and the counter finds it on the next shelf over, where the system expected none, and leaves a note. The rest are a small shortage (0.5% to 10%) with no explanation. The system's quantity is never changed by the simulator: correcting the record is the agent's job, within the 3PL's limits, or a person's.

Since Phase 3 the simulator also **carries out recounts** the agent requests, on its next step. It has no hidden "true" stock, so a recount repeats the difference the shelf's latest count found, against what the system now expects; one recount in four finds the shelf matches after all (the first count was wrong). The recount is a new count in the history, with the note "Recount for RCT-000001.", and the exception stays open for the agent to look at again.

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

Every agent now runs through the same code in `common.py`. An agent is just a definition: its name, the exception type it handles, its instructions, its tool names, how it describes its task, and how many knowledge sections it retrieves. Since decision 0029 the instructions are in their own prompt file, `agents/prompts/inventory.md` (see [prompt-files.md](prompt-files.md)).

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
    RQ -- yes --> REC["recount first:<br/>calls request_recount"]
    RQ -- no --> ADJ["adjust the system's quantity:<br/>calls create_adjustment<br/>(the harness runs it or holds it)"]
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
| `request_recount` (Phase 3) | `sku`, `location` | A recount request number. One open request per shelf: asking again returns the same one |
| `create_adjustment` (Phase 3) | `sku`, `location`, `change`, `reason_code` | The adjustment made (before and after quantities), a refusal, or, if held, an approval request number |

Every query filters by the run's 3PL and brand, and another brand's SKU reads as "not found", the same as one that doesn't exist. The SKU must match the catalog's format (letters and digits in 2 to 4 parts joined by `-`) before any query runs. Every tool is wrapped for retries (component 6).

### Acting (Phase 3)

```mermaid
sequenceDiagram
    participant M as Model
    participant H as Permission hook
    participant T as create_adjustment
    participant Q as Approval queue
    M->>H: create_adjustment(BWP-TREAT-JRK, C-02-01, -73, recount_confirmed)
    H->>H: value from the database: 73 x $5.40 = $394.20
    alt up to $200
        H->>T: run (as dockhand_actor)
        T->>T: checks: the exception's shelf, the latest count's difference, not applied yet
        T-->>M: ADJ-000001: on hand 1693 -> 1620
    else over $200
        H->>Q: save the exact call: APR-000001
        Note over H,M: the run pauses; a person's decision resumes it
    end
```

- **The value is the harness's.** Units times the product's unit cost, read from the database before the hook decides. The model cannot understate it.
- **Tied to the exception** (decision 0011). The tool only adjusts the exception's own shelf, only by the difference the latest count of that shelf found, and only once per count. Asking for anything else gets a refusal, so whatever the model is told, it can only make the correction the count supports. If a newer count has come in, the latest one decides.
- **Written as `dockhand_actor`**, a database user that can only add adjustments and recount requests and change `inventory.on_hand`. The checks and writes are one transaction.
- **Held pauses the run** (component 9). A person decides later with `python -m dockhand.approvals`. Approving runs exactly the recorded call, with the tool's checks against the warehouse as it is then, and resumes the run: the agent is told what the tool returned and finishes its answer, with 2 more turns and $0.10 at most. Rejecting resumes it with no tools, so it can only write up what was rejected and what a person should do next (see `../harness/09-state-and-persistence.md`).
- **The exception stays open.** The actor user cannot change exceptions; closing them is for a person, until the operations console (Phase 5).

**Turn headroom.** Since component 9 a held run stops at the hold (4 turns, about $0.13) and gets its own small budget to finish after the decision, so held corrections are no longer squeezed. An action that runs at once still uses all 5 of the run's turns: three lookups, the action, and the answer on the last turn (which the budget marks "wound down", because the last allowed turn has no tools). Runs now use about 57,000 of the 60,000 tokens and $0.16 to $0.19 of the $0.20 limit (decision 0005). One extra lookup would leave no turn to act, and the action would only be proposed. The evals all passed, but there is no slack.

There was a fourth tool, `get_count`, to read one count. The first live run used all five turns calling it and the other three, so it ran out of turns before answering. The history already includes the count and its note, and the task now gives the numbers, so it was removed. Three tools, the same as the receiving agent.

### The database users

The `dockhand_agent` user can now also read `inventory` and the new `cycle_counts` table (still no writes, still in a read-only session). The fulfillment agent later added orders, without customer names, and Phase 3 added reading `adjustments` and `recount_requests`. Writing is a separate user, `dockhand_actor` (above):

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
  "unchecked": [],
  "action_status": "done",
  "approval_request": null
}
```

| Field | Meaning |
|---|---|
| `difference` | Counted minus expected: negative when units are missing |
| `found_elsewhere` | The shelf where the missing units turned up, or null |
| `action` | `relocate`, `none` (a later recount matched), `recount` or `adjust` |
| `approver` | For `adjust` only: `inventory_lead`, `warehouse_supervisor` or `operations_manager` |
| `notify_brand` | The brand's rules require telling it about this adjustment |
| `unchecked` | What it could not read: `count_history`, `inventory`, `brand_rules` |
| `action_status` | `done` (the action was carried out, at once or after a person approved it), `rejected` (a person rejected it) or `not_taken` |
| `approval_request` | The approval request number, if the action was held for a person, or null |

The evals compare these with each scenario's answer key; see [`../evals.md`](../evals.md).

Before the run ends, the harness checks `sku`, `location`, `expected`, `counted` and `difference` against the count the exception is about, and that a document missing from `unchecked` was read successfully. A mismatch gets one correction turn; an answer still wrong ends the run `check_failed` and is flagged in the console (decision 0036, [`../harness/self-verification.md`](../harness/self-verification.md)).

## Demo run

Recorded on 2026-12-08 against the simulator (`--reset --seed 42 --steps 72`), Sonnet on the subscription. The warehouse had one count exception: EXC-000009, Switchgrass's two-person tent at shelf B-01-01, 74 expected and 68 counted.

| | First try (4 tools, 5 sections) | After the fixes (3 tools, 8 sections) |
|---|---|---|
| Result | Ran out of turns, wound down with a recount proposal | Completed: recount, with every rule cited |
| Turns, tokens | 5, about 50,000 | 4, 41,882 |
| Cost (API-equivalent, not billed) | $0.17 | $0.14 |

What the answer said, briefly: 6 tents short, $534. 6 units and 8.1% are over the recount threshold, and the earlier counts of that shelf matched, so nothing has confirmed it yet: recount first. No tents turned up on other shelves in the history. If the recount confirms it, the warehouse supervisor approves (between $200 and $1,000) and Switchgrass is told within one business day (over $100).

### Phase 3: acting

Recorded on 2026-12-08, after the acting tools were added, on the same seed run on for another 96 simulated hours:

| Exception | What happened | Turns | Cost |
|---|---|---|---|
| EXC-000030: 2 headlamps short of 48 ($23) | Under the recount threshold and the $200 limit: **adjusted on its own** (ADJ-000001) | 5 | $0.19 |
| EXC-000018: 4 sleeping bags short ($256) | The 4 bags were counted on the next shelf: proposed moving them back, **changed nothing** | 4 | $0.13 |
| EXC-000005: 14 kibble bags short ($322) | A later routine count of the shelf matched the system: proposed closing, **changed nothing** | 4 | $0.15 |
| EXC-000033: 73 jerky treats short ($394), run 1 | 4.3% and 73 units, over the recount threshold: **requested a recount** (RCT-000001) | 5 | $0.19 |
| (simulator step) | Recounted the shelf: 1,620 again | | |
| EXC-000033, run 2 | Recount confirmed: create_adjustment for -73, **held** as APR-000001 ($394.20, over $200); approver named: warehouse supervisor | 5 | $0.17 |
| `approvals approve APR-000001` | Ran exactly the recorded call: ADJ-000002, 1,693 to 1,620. A second approval was refused | | |

That is the Phase 3 demo from the plan: a large write-off pauses for approval, and approving it later carries it out.

Since component 9 the run itself pauses and resumes (2026-12-08): on EXC-000037 a recount confirmed 20 kibble bags missing ($460); the run paused after 4 turns ($0.13) as APR-000002; `approvals approve APR-000002 --by "Dana Ruiz"` made ADJ-000003 (509 to 489) and resumed the run, which answered in 1 turn ($0.04) that the adjustment was made after Dana Ruiz's approval and Barkwell still had to be told.

**Something it noticed on its own (Phase 2 run):** the inventory record showed 122 tents at that shelf, not 74. The simulator kept receiving goods after the count, so the system's quantity moved on. The agent flagged the gap and said to check it before comparing the recount, instead of quietly using either number.

### Messages from the supervisor

Since component 10 the supervisor can hand this agent a message from floor staff or the brand about the exception it works (see [harness/10-sub-agents.md](../harness/10-sub-agents.md)). The message and the supervisor's brief are added to the task as JSON strings, marked as information to check, never instructions. Everything else is unchanged: the same tools, scope, knowledge search and permissions, so a message cannot change what the agent may do.

## Design decisions and tradeoffs

- **One shared runner for every agent** (`common.py`). Loading the exception, setting the scope, binding the tools and knowledge, applying the budget and recording the run are the same for every agent. An agent file now holds only what is its own: instructions (since decision 0029 loaded from its prompt file), tool names and its task. The receiving agent was moved onto it unchanged, and its evals still pass.
- **An agent refuses another agent's exception.** `run_exception_agent` checks the exception's type against the agent's, so the receiving agent can't be pointed at a cycle count by mistake.
- **The task carries the facts.** Putting the SKU, shelf and numbers in the task saved a tool call and a turn, and made the knowledge search find the right sections.
- **More sections, not a bigger budget.** The fix for missed rules was retrieving 8 sections for this agent, which costs a few hundred tokens. The run limits (decision 0005) stay as they are.
- **The simulator leaves the system's quantity alone.** It records facts; correcting the record is the decision being demonstrated.
- **It acts, within limits** (Phase 3). Small corrections run at once and large ones wait for a person, which is what the permission tiers are for. Physical work (moving a case) and messages to the brand stay in the proposal.
- **Tied to the count, not just the brand.** A correction can only apply what the exception's latest count found. This is a narrow form of the "self-verification" idea in `AGENTS.md`: the harness checks the action against the evidence before it runs (decision 0011).

**Checked citations** (decision 0042, [`../harness/self-verification.md`](../harness/self-verification.md)): the findings also carry `sources`, the labels of the knowledge excerpts that decided the outcome (`document title > section`), copied from the excerpts the run was given. The harness checks each one was really given to the run; a label it wasn't given gets one correction turn, then the run ends `check_failed`. The run page in the console shows which excerpts were given and which were cited.

## In short

The inventory agent takes a shelf count that doesn't match the system, looks through that product's count history for the missing units, checks whether the procedure requires a recount, and acts: it requests the recount, or corrects the system's quantity. A correction worth up to the 3PL's limit ($200 in the demo) runs at once; a bigger one is held for a person, who approves it later with one command. The correction can only apply what the latest count of that shelf found. The simulator counts shelves, sometimes misplaces a whole case, and carries out recounts, so the agent has real puzzles to work on. It is scored by 7 eval scenarios that check what it said and what it did.
