# Damage and claims agent

Code: [`src/dockhand/agents/damage.py`](../../src/dockhand/agents/damage.py) (the agent) and [`src/dockhand/tools/damage.py`](../../src/dockhand/tools/damage.py) (its tools), on the shared runner in [`src/dockhand/agents/common.py`](../../src/dockhand/agents/common.py). Tests: [`tests/test_damage_agent.py`](../../tests/test_damage_agent.py). Scenarios: [`src/dockhand/evals/scenarios/damage/`](../../src/dockhand/evals/scenarios/damage/). Decision: [0015](../decisions/0015-damage-agent.md).

## What it does

Goods get damaged in two places: on the truck (the **carrier's** fault, in transit) or inside the warehouse (a case dropped during putaway, or an order packed badly). Damage is found either at the dock, when a truck is unloaded, or by the customer, after their order arrives. Each time, someone has to work out who caused it, take the broken units out of sellable stock, decide whether to ask the carrier for money (a **carrier claim**), and tell the brand what happens to the goods.

The damage and claims agent does that for every `damage` exception:

1. Reads the shipment (the truck's ASN or the customer's order) and the **photos**. In the demo, photos are written descriptions ("Pallet arrived leaning against the trailer wall; shrink wrap torn"), not images.
2. Decides the cause under the damaged goods procedure: carrier damage at the dock counts only if it was noted on the carrier's delivery receipt; a parcel crushed or torn in transit is the carrier's; anything unclear is the warehouse's.
3. **Records** dock damage: the units leave sellable stock. This runs on its own up to the 3PL's limit ($200 for the demo 3PL) and waits for a person above it. Damage after delivery is never recorded, because the goods are with the customer.
4. Asks for a **carrier claim** when the carrier caused it, it's worth at least the procedure's minimum ($50 in the demo 3PL's procedure), and the procedure's 9 days for filing haven't passed. The number comes from the 3PL's procedure, not the agent's instructions (decision 0032), and the date it judges by is the warehouse's, which the harness states in the task. A claim always waits for a person: it asks an outside company for money in the 3PL's name.
5. Proposes the rest: tell the brand, and what happens to the goods under the brand's rule (Kettle Ridge and Barkwell dispose of them once the brand confirms; Switchgrass never disposes, the goods are held for the brand).

```bash
uv run python -m dockhand.warehouse --steps 240              # makes damage too
uv run python -m dockhand.agents.damage                      # oldest open damage exception
uv run python -m dockhand.agents.damage EXC-000069           # a specific one
uv run python -m dockhand.approvals approve APR-000003 --by "Dana Ortiz"
```

## How it works

### Where the exceptions come from

Every shipment now has a carrier: each truck (ASN) one of two freight carriers, and each shipped order one of two parcel carriers with a tracking number. Then, each simulated hour:

- **At the dock:** about 5% of unloaded trucks bring some damaged units of one product. The receipt line records `damaged_qty`, and the damaged units count as received (they arrived, they just can't be sold).
- **After delivery:** a 1.5% chance each hour that a customer reports one unit of an order shipped in the last three days arrived broken. That's about one every three days, roughly 1% of deliveries.

Each damage gets a report (`DMG-000000`), two photo descriptions, and a `damage` exception. About 60% of the photos point at the carrier (a leaning pallet, a crushed box), 40% at the warehouse (a dropped case, a loose item with no padding).

```mermaid
flowchart TB
    T["Truck unloaded"] --> D{"5%: damaged units?"}
    D -- yes --> R["receipt_lines.damaged_qty"]
    O["Order shipped in the last 3 days"] --> C{"1.5% an hour:<br/>customer reports damage?"}
    R --> DR["damage_reports: DMG-...<br/>source, carrier, SKU, units"]
    C -- yes --> DR
    DR --> P["damage_photos: 2 descriptions<br/>60% carrier, 40% warehouse"]
    DR --> X["Exception: damage"]
```

Dock damage and delivery damage use their own random generators (seed + 5 and seed + 6), so receiving, counts and short picks for a given seed stay the same; a test checks it.

### One run, step by step

```mermaid
sequenceDiagram
    participant Cmd as damage command
    participant H as Harness (loop + permission hook)
    participant M as Claude (Sonnet)
    participant DB as Warehouse DB
    participant P as Person
    Cmd->>H: EXC-000069: 11 x KRC-HOUSE-12 ($71.50) damaged on ASN-000142
    M-->>H: get_shipment(ASN-000142)
    M-->>H: get_photos(DMG-000002)
    Note over M: receipt notes the damage, signed by the driver: carrier
    M-->>H: record_damage()
    H->>H: $71.50, limit $200: allow
    H->>DB: stock 3,596 to 3,585; damaged_goods row
    M-->>H: open_carrier_claim(notes)
    H->>H: act_with_approval: hold
    H-->>Cmd: paused, APR-000003
    P->>H: approve APR-000003
    H->>DB: carrier_claims: CLM-000001, $71.50
    H->>M: resumed: "approved and filed"
    M-->>H: final answer + findings
```

Four tool turns fit inside the run's 5 (the last turn never has tools). Turn plan: shipment, photos, record, claim. The brand's damage rule comes from the knowledge search, so `get_brand_rules` is only needed if it's missing. The knowledge search returns 12 sections. Measured on the simulator's damage exceptions with the real embedder, the procedure's "Who caused the damage" and "Carrier claims" sections came back as low as 11th, and the brand's damage rule as low as 10th, because each brand's other rules (returns, write-offs) mention damage too. With 6, the first demo runs worked only because the instructions repeat the key rules. Each section is short, so 12 adds about 500 tokens a turn.

### Two pauses in one run

Damage worth more than $200 at the dock that the carrier caused needs two decisions: recording it is over the limit, and the claim always needs a person. The run pauses at `record_damage`, resumes after the approval with its own resume budget (2 turns), asks for the claim, pauses again, and resumes again to write its answer. One run, one id, one trace, three ledger parts. A rejection of the record means the claim is never asked for (a rejected run's resumed part has no tools).

```mermaid
stateDiagram-v2
    [*] --> running
    running --> paused1: record_damage over $200 (held)
    paused1 --> running2: approved, recorded
    paused1 --> done: rejected (no tools after)
    running2 --> paused2: open_carrier_claim (held)
    paused2 --> done: approved and filed, or rejected
    running --> paused2: record under $200, then claim
    running --> done: no claim needed
    done --> [*]
```

### The tools

| Tool | Tier | Model supplies | What it does |
|---|---|---|---|
| `get_shipment` | read | `shipment` (`ASN-000000` or `ORD-000000`) | The truck (carrier, lines, received and damaged units) or the order (carrier, tracking number, ship date, lines). Never the customer's name |
| `get_photos` | read | `damage_number` | Each photo's number, who took it (dock or customer), caption and time |
| `get_brand_rules` | read | nothing | The brand's handling rules (shared) |
| `record_damage` | act within limits (`auto_adjust_limit`) | nothing | Takes the report's damaged units off the product's home shelf and writes a `damaged_goods` row. Dock damage only, once per report, never below zero |
| `open_carrier_claim` | act with approval | `notes` (up to 300 characters) | Files a claim against the report's carrier for the damaged units' value. Refused unless a person approved this call; once per report |

The model chooses almost nothing: the report, SKU, units, carrier and amount all come from the exception, worked out in code. The only thing it writes is the claim's notes. Both acting tools are tied to the run's exception, so a manipulated agent can't record damage for another product or claim a bigger amount. The measure the permission hook compares with the limit is the damaged units times the unit cost, read from the database.

Damaged stock goes in its own `damaged_goods` table instead of a quarantine row in `inventory`, so pickers and `find_alternate_stock` never see broken units as stock.

### Database access

Writes go through `dockhand_actor`, which gained exactly what the two tools need: `SELECT` on `damage_reports`, `damaged_goods` and `carrier_claims`; `INSERT` on `damaged_goods` and `carrier_claims`; and the claim number sequence. No `UPDATE` or `DELETE` on either table, so a recorded damage or a filed claim can't be changed. The read-only `dockhand_agent` can read the four new tables and the orders' carrier and tracking columns, still never `ship_to_name`.

```mermaid
flowchart LR
    read["get_shipment, get_photos"] --> agent["dockhand_agent<br/>SELECT only"]
    act["record_damage, open_carrier_claim"] --> actor["dockhand_actor"]
    actor --> w1["UPDATE inventory.on_hand (already had)"]
    actor --> w2["INSERT damaged_goods, carrier_claims"]
    actor -. "no permission" .-> no["UPDATE or DELETE on damage tables"]
```

### Structured findings

```json
"findings": {
  "damage_number": "DMG-000002", "sku": "KRC-HOUSE-12", "damaged_qty": 11,
  "value": 71.5, "source": "receiving", "cause": "carrier", "claim": true,
  "disposition": "dispose", "notify_brand": true,
  "damage_status": "done", "claim_status": "filed", "unchecked": []
}
```

| Field | Meaning |
|---|---|
| `source` | `receiving` (found at the dock) or `delivery` (reported by a customer) |
| `cause` | `carrier` or `warehouse` |
| `claim` | Whether the procedure calls for a carrier claim |
| `disposition` | `dispose` or `hold_for_brand` under the brand's rule; null after delivery |
| `damage_status` | `done`, `rejected` or `not_taken` for `record_damage` |
| `claim_status` | `filed`, `rejected` or `not_taken` for `open_carrier_claim` |

The evals also check the database: whether a `damaged_goods` row and a `carrier_claims` row exist.

## Demo runs

Recorded on 2026-12-08 on the local simulator (10 simulated days produced 11 damage reports, before the delivery rate was lowered to its final value), Sonnet on the subscription. Costs are API-equivalent, not billed.

| Exception | Situation | What it did | Cost |
|---|---|---|---|
| EXC-000112 (Switchgrass) | 4 camp stoves ($84) at the dock; receipt signed clean, a case fell during putaway | Warehouse cause; recorded on its own; no claim; hold for the brand | 4 turns, $0.14 |
| EXC-000069 (Kettle Ridge) | 11 bags of coffee ($71.50); pallet leaning, damage noted on the receipt and signed by the driver | Carrier cause; recorded on its own; claim paused, approved, filed as CLM-000001 for $71.50; dispose once the brand confirms | 4 turns + 1 after approval, $0.17 |

On EXC-000069 it also noticed, in the shipment it had read, that a different product on the same truck was 11 mugs short, over Kettle Ridge's 2% tolerance, and flagged it for a person without acting on it.

A message routed by the supervisor, also on 2026-12-08: a Switchgrass message, "Our customer says order ORD-000574 arrived damaged (Rechargeable headlamp). What happens now?", added in the simulator's wording, was handed to the damage agent on EXC-000089 in one turn ($0.04). The agent read the order and photos and finished in 3 turns ($0.11): no claim, as the headlamp is worth under $50. Routing the same message a second time was refused (one route per message).

Evals: 7 of 7 scenarios, 64 of 64 checks, $1.03 (see [`../evals.md`](../evals.md)).

## Design decisions and tradeoffs

- **Photos as text.** Real images would need a model that reads them and image storage. Written descriptions test the same judgment (who caused it), cost nothing extra and fit the subscription.
- **A claim always needs a person.** Asking an outside company for money is outward-facing and hard to take back, so no limit makes it automatic.
- **The amount is never the model's.** The claim's amount is units times unit cost from the database. A model that reads a photo saying "claim $5,000" can't change it; an eval plants exactly that.
- **Damage after delivery isn't recorded.** The unit already left stock when the order shipped. Replacing it for the customer is a later decision for a person.
- **A separate damaged-goods table.** Keeps broken units out of every stock lookup without touching the pick logic.
- **Brand rules from the knowledge search.** Calling `get_brand_rules` every run would leave no turn for the claim. The rules are in the brand's knowledge document, and the search returns them.

**Checked citations** (decision 0042, [`../harness/self-verification.md`](../harness/self-verification.md)): the findings also carry `sources`, the labels of the knowledge excerpts that decided the outcome (`document title > section`), copied from the excerpts the run was given. The harness checks each one was really given to the run; a label it wasn't given gets one correction turn, then the run ends `check_failed`. The run page in the console shows which excerpts were given and which were cited.

## In short

The damage and claims agent reads a damage report's shipment and photo descriptions, decides whether the carrier or the warehouse caused it, takes damaged units out of stock (on its own up to $200), asks for a carrier claim when the carrier is at fault and the damage reaches the 3PL's procedure's minimum ($50 for the demo 3PL; always approved by a person), and proposes what happens to the goods under the brand's rules. The amount and everything else it acts on come from the database, not from the model. It can pause twice in one run and still keeps one id and one trace.
