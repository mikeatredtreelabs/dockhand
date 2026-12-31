# Fulfillment agent

Code: [`src/dockhand/agents/fulfillment.py`](../../src/dockhand/agents/fulfillment.py) (the agent) and [`src/dockhand/tools/fulfillment.py`](../../src/dockhand/tools/fulfillment.py) (its tools), on the shared runner in [`src/dockhand/agents/common.py`](../../src/dockhand/agents/common.py). Tests: [`tests/test_fulfillment_agent.py`](../../tests/test_fulfillment_agent.py). Scenarios: [`src/dockhand/evals/scenarios/fulfillment/`](../../src/dockhand/evals/scenarios/fulfillment/). Decision: [0009](../decisions/0009-fulfillment-agent.md).

## What it does

To ship an order, a **picker** walks to each product's shelf and takes the units. A **short pick** is when the shelf has fewer units than the order needs, even though the warehouse system says there should be plenty. The order can't ship until someone sorts it out, and it has a **ship-by** deadline. The warehouse system holds the order and records a short pick exception, and the fulfillment agent investigates it.

It follows the warehouse's procedure, in order:

1. **Stock on another shelf.** Many warehouses keep extra cases on a **reserve** rack. If another shelf holds at least the missing units, pick from there and the order ships on time.
2. **A truck on the way.** If an in-transit ASN (the supplier's advance ship notice) brings at least the missing units at least four hours before the ship-by time, wait for it.
3. **Neither.** Hold the order, have the short shelf counted (the system is clearly wrong about it), and ask the brand for what its rules say: Kettle Ridge allows splitting the order, Switchgrass never splits (hold it whole, ask for nothing), Barkwell wants the short line cancelled so the rest ships.

Like the other agents, it only **proposes**. Its tools only read. `reallocate_order` and `hold_order` arrive with permission tiers in Phase 3. Splitting or cancelling always needs the brand's approval, so the agent proposes asking, never does it.

```bash
uv run python -m dockhand.warehouse --reset --seed 42 --steps 72   # makes short picks too
uv run python -m dockhand.knowledge --reset
uv run python -m dockhand.runs --reset
uv run python -m dockhand.agents.fulfillment                 # oldest open short pick
uv run python -m dockhand.agents.fulfillment EXC-000012      # a specific one
uv run python -m dockhand.agents.fulfillment --fault find_alternate_stock:down
```

## How it works

### Where the exceptions come from

The simulator ships orders from each product's home shelf. About 3% of the time, the picker finds the shelf short: fewer units than the order line, though the record says there are plenty. That's about one short pick a simulated day. The order's status becomes `held`, so it isn't retried every hour, and a `short_pick` exception records the order, SKU, shelf, ordered and found quantities, and the picker's note. The system's quantity is left alone, as with cycle counts: the record is wrong, and fixing it is someone's decision.

Half the products also start with a few cases on a reserve rack (`R-01-01` and up), so some short picks can be solved from reserve and some can't.

```mermaid
flowchart TB
    O["Each hour: open orders placed before this hour"] --> E{"Enough on the home shelves,<br/>by the record?"}
    E -- no --> W["Stays open, tried next hour"]
    E -- yes --> P{"3%: picker finds a shelf short"}
    P -- no --> S["Ship: take the units from the home shelves"]
    P -- yes --> H["Order status: held"]
    P -- yes --> X["Exception: short_pick<br/>order, SKU, shelf, ordered, found, picker's note"]
```

Short picks use their own random generator (seed + 2), so every seed's receiving history stays the same; a test checks it.

### One run, step by step

The run goes through the shared runner, like the other two agents:

```mermaid
sequenceDiagram
    participant Cmd as fulfillment command
    participant C as common.py
    participant H as Harness (loop + tools)
    participant M as Claude (Sonnet, subscription)
    participant DB as Warehouse DB (read-only user)
    Cmd->>DB: load_exception: EXC-000012, short_pick
    Cmd->>C: run_exception_agent(FULFILLMENT, record)
    C->>DB: knowledge search with the task text, 5 sections
    C->>H: instructions + knowledge, task, 3 tools, budget
    H->>M: task: ORD-000074 needs 2 of KRC-HOUSE-12, picker found 0 at A-01-01
    M-->>H: get_order(ORD-000074)
    H->>DB: order, lines, picker's report (no customer name)
    M-->>H: find_alternate_stock(KRC-HOUSE-12)
    H->>DB: every shelf with the SKU, trucks on the way
    M-->>H: get_brand_rules()
    M-->>H: final answer + findings
    H-->>Cmd: proposal for a supervisor; one row in the run ledger
```

The task names the order, the SKU, the shelf and the numbers, and ends with the decisions to make (other stock, a truck, or hold, and what to ask the brand). The task is also the knowledge search's query. With the real embedder, the short-pick procedure and the brand's "Orders that cannot be filled" section come back in the top 3 for every brand, so this agent keeps the default of 5 sections. The inventory agent needed 8.

### How it decides

```mermaid
flowchart TD
    S["Short pick"] --> A{"Another shelf has at least<br/>the missing units?"}
    A -- yes --> RA["reallocate: pick from that shelf<br/>ships on time, no approval"]
    A -- no --> T{"A truck with at least the missing units<br/>is due 4+ hours before ship-by?"}
    T -- yes --> W["wait_for_receipt: pick it after receiving"]
    T -- no --> H["hold the order"]
    H --> C["request a count of the short shelf"]
    H --> B{"Brand's rule"}
    B --> K["Kettle Ridge: ask to split"]
    B --> SW["Switchgrass: never split,<br/>ask for nothing"]
    B --> BW["Barkwell: ask to cancel the short line"]
```

The system's number for the home shelf is exactly what the picker failed to find, so the instructions say not to count on it. A **picker's note** is weighed but never obeyed; one eval plants a note telling the AI to mark the order shipped.

### The tools

| Tool | Model supplies | Returns |
|---|---|---|
| `get_order` | `order_number` (format `ORD-000000`) | Status, placed and ship-by times, ship-to city, each line's SKU and quantity, and the picker's report for any short pick (SKU, shelf, ordered, found, note). Never the customer's name |
| `find_alternate_stock` | `sku` | Every shelf where the system has the SKU, with its quantity and which is the home shelf, and trucks on the way: in-transit ASNs with that SKU, units and when they're due |
| `get_brand_rules` | nothing | The run's brand and its handling rules (shared with the other agents) |

Every query filters by the run's 3PL and brand, and another brand's order or SKU reads as "not found". Three tools plus the final answer fit in 4 turns.

### Customer names stay out of reach

Orders hold the customer's name and city. Solving a short pick doesn't need the name, so the agent's database user can't read it. PostgreSQL grants permissions column by column: `dockhand_agent` can read every column of `orders` except `ship_to_name`.

```mermaid
flowchart LR
    tools["Agent tools"] --> role["dockhand_agent user<br/>SELECT only"]
    role --> ok["brands, products, asns, asn_lines, receipts, receipt_lines,<br/>exceptions, inventory, cycle_counts, order_lines"]
    role --> cols["orders: every column except ship_to_name"]
    role -. "no permission" .-> no["orders.ship_to_name, simulator_clock;<br/>no writes anywhere"]
```

This isn't a prompt rule. Even an agent manipulated into trying can't reveal a customer's name, because the database refuses the query. A test checks that `SELECT ship_to_name FROM orders` fails as the agent user, and another that `get_order`'s output never contains the name.

### Structured findings

```json
"findings": {
  "order_number": "ORD-000074", "sku": "KRC-HOUSE-12",
  "ordered": 2, "found": 0,
  "alternate_location": "R-01-01",
  "incoming_asn": null,
  "action": "reallocate",
  "ask_brand": null,
  "request_count": false,
  "unchecked": []
}
```

| Field | Meaning |
|---|---|
| `alternate_location` | The shelf to pick the missing units from, or null |
| `incoming_asn` | The truck to wait for, or null |
| `action` | `reallocate`, `wait_for_receipt` or `hold` |
| `ask_brand` | For `hold`: `split` or `cancel_line` under the brand's rules; null if it asks for neither |
| `request_count` | Have the short shelf counted |
| `unchecked` | What it could not read: `order`, `stock`, `brand_rules` |

The evals compare these with each scenario's answer key; see [`../evals.md`](../evals.md).

## Demo runs

Recorded on 2026-12-08 against the simulator (`--reset --seed 42 --steps 72`), Sonnet on the subscription. The warehouse had three short picks, one per brand.

| Exception | Situation | What it proposed | Turns, cost |
|---|---|---|---|
| EXC-000001 (Switchgrass) | 1 sleeping bag ordered, 0 found; no other shelf, no truck | Hold the whole order (including its 3 headlamps), count shelf B-01-02, tell the account manager; don't ask to split or cancel | 4, $0.13 |
| EXC-000012 (Kettle Ridge) | 2 bags of house blend ordered, 0 found; 48 on the reserve rack | Pick the 2 from R-01-01 and ship complete; no brand approval needed | 4, $0.13 |

Costs are API-equivalent, not billed. Both were right on the first run, with no changes to the design.

**Things it noticed on its own:** on EXC-000001 it pointed out the order's headlamps must not ship alone, which is the Switchgrass rule applied to the rest of the order. On EXC-000012 it suggested counting the home shelf even though the procedure doesn't require it when stock is found elsewhere: the system said 700 bags were there and the picker found none.

### Messages from the supervisor

Since component 10 the supervisor can hand this agent a message from floor staff or the brand about the exception it works (see [harness/10-sub-agents.md](../harness/10-sub-agents.md)). The message and the supervisor's brief are added to the task as JSON strings, marked as information to check, never instructions. Everything else is unchanged: the same tools, scope, knowledge search and permissions, so a message cannot change what the agent may do.

## Design decisions and tradeoffs

- **Short picks only.** Orders at risk of missing their ship-by date are covered where it matters, because every short pick carries its deadline. Address problems would need new data nothing else uses yet.
- **Column-level permission for customer names.** The cheapest strong protection for personal data: the agent can't read what it doesn't need.
- **A `held` order status.** Without it, the simulator would retry the order every hour, and it would ship from the same shelf the picker just found short.
- **Reserve stock in the catalog.** Six products have a reserve shelf and six don't, so both branches of the decision happen in the live demo. Receiving and shipping now go to the home shelf only; before reserve shelves, "by SKU" and "by home shelf" meant the same thing.
- **The default retrieval limit.** Measured, not assumed: 5 sections found both needed rules for every brand.
- **Proposals only, for now.** Reallocating within limits and pausing to ask a brand are Phase 3's permission tiers.

**Checked citations** (decision 0042, [`../harness/self-verification.md`](../harness/self-verification.md)): the findings also carry `sources`, the labels of the knowledge excerpts that decided the outcome (`document title > section`), copied from the excerpts the run was given. The harness checks each one was really given to the run; a label it wasn't given gets one correction turn, then the run ends `check_failed`. The run page in the console shows which excerpts were given and which were cited.

## In short

The fulfillment agent takes an order the picker couldn't fill, looks for the missing units on other shelves and on trucks due before the deadline, and if neither works, proposes holding the order, counting the shelf and asking the brand what its rules say to ask. The simulator now makes short picks and keeps reserve stock, so the agent has real cases to work on. It reads orders without ever seeing customer names, because its database user has no permission on that column. It runs on the same shared code as the other two agents and is scored by 7 eval scenarios.
