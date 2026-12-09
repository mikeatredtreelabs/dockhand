# Warehouse simulator

## What it does

The warehouse simulator stands in for the warehouse management system (WMS) a 3PL already runs. It keeps a demo 3PL busy: suppliers send advance ship notices (ASNs), trucks arrive and are counted, customers place orders, orders ship, and when a truck arrives with fewer units than its ASN promised, the simulator raises a **receiving shortage exception**. It also counts shelves (cycle counts), and a count that doesn't match the system raises a **cycle count discrepancy** exception. When a picker finds a shelf short for an order, the order is held and a **short pick** exception is raised. When a truck brings broken units, or a customer reports a delivery arrived broken, a **damage** exception is raised with written photo descriptions. Every Monday it invoices each brand for the week, sometimes with a mistake, and a brand may raise a **billing dispute**. Brands also write in with questions about orders, stock and invoices, for the brand support agent.

Those exceptions are what Dockhand's agents work on. The agents never write to the simulator's tables directly; from Phase 1 they read it through tools such as `get_asn` and `get_receipt`, exactly as they would read a real customer's system. That keeps the line between "the 3PL's system" and "Dockhand" visible in the code.

All data is invented: the 3PL (Red Clay Fulfillment), its three brands, their products, suppliers and customers.

| Brand | Sells | Receiving rule that matters to agents |
|---|---|---|
| Kettle Ridge Coffee | Coffee and mugs | Shortages of 2% or less are accepted without telling the brand; larger ones are reported |
| Switchgrass Outdoor | Tents, sleeping bags, stoves, headlamps | Every shortage is reported, however small; no adjustment until the brand confirms |
| Barkwell Pet Provisions | Pet food and treats | Every shortage is reported; lot numbers and expiry dates recorded (in the rules text only for now) |

The rules differ on purpose, so an agent has to look them up instead of guessing.

## How it works

### Data model

The tables live in their own PostgreSQL schema, `warehouse` (see `src/dockhand/warehouse/schema.sql`).

```mermaid
erDiagram
    THREEPLS ||--o{ BRANDS : "stores goods for"
    BRANDS ||--o{ PRODUCTS : sells
    PRODUCTS ||--o{ INVENTORY : "stocked as"
    BRANDS ||--o{ ASNS : "expects"
    ASNS ||--|{ ASN_LINES : contains
    ASNS ||--o| RECEIPTS : "counted as"
    RECEIPTS ||--|{ RECEIPT_LINES : contains
    BRANDS ||--o{ ORDERS : receives
    ORDERS ||--|{ ORDER_LINES : contains
    RECEIPTS ||--o| EXCEPTIONS : "short? raises"
    ORDERS ||--o| EXCEPTIONS : "short pick? raises"
    BRANDS ||--o{ CYCLE_COUNTS : "shelves counted"
    CYCLE_COUNTS ||--o| EXCEPTIONS : "mismatch? raises"
    RECEIPTS ||--o{ DAMAGE_REPORTS : "damaged units?"
    ORDERS ||--o{ DAMAGE_REPORTS : "damaged in delivery?"
    DAMAGE_REPORTS ||--|{ DAMAGE_PHOTOS : "described by"
    DAMAGE_REPORTS ||--o| EXCEPTIONS : raises
    BRANDS ||--|| RATE_CARDS : "priced by"
    BRANDS ||--o{ INVOICES : "billed weekly"
    INVOICES ||--|{ INVOICE_LINES : contains
    INVOICES ||--o| EXCEPTIONS : "disputed? raises"
    BRANDS ||--o{ MESSAGES : "writes"

    BRANDS {
        text id PK
        text threepl_id FK
        numeric shortage_tolerance_pct
        text handling_rules
    }
    PRODUCTS {
        text sku PK
        text brand_id FK
        int unit_cost_cents
        int case_qty
        text home_location
    }
    ASNS {
        text asn_number PK
        text brand_id FK
        text supplier
        timestamptz expected_at
        text status
    }
    RECEIPTS {
        text receipt_number PK
        text asn_number FK
        timestamptz received_at
    }
    CYCLE_COUNTS {
        text count_number PK
        text sku FK
        text location
        int expected_qty
        int counted_qty
        text note
    }
    ORDERS {
        text order_number PK
        text brand_id FK
        text status
        timestamptz shipped_at
        text tracking_number
        timestamptz delivered_at
    }
    MESSAGES {
        text message_number PK
        text brand_id FK
        text sender
        text body
    }
    EXCEPTIONS {
        text exception_number PK
        text brand_id FK
        text type
        text status
        jsonb details
    }
```

Every row carries `threepl_id`, and every brand-owned row carries `brand_id` (left off the diagram for space). Money is stored in whole cents.

### One step = one simulated hour

`WarehouseSimulator.step()` in `src/dockhand/warehouse/simulator.py` does the steps below, in one database transaction:

```mermaid
flowchart TD
    S["step(): read the simulated clock"] --> WK{"9. Monday 00:00?"}
    WK -- yes --> BL["Invoice each brand for the week;<br/>maybe a mistake, maybe a dispute"]
    WK -- no --> R
    BL --> R["1. Unload trucks that are due"]
    R --> C["Count each line<br/>(sometimes short by 1-20%)"]
    C --> RC["Save receipt, add stock to the home shelf,<br/>mark ASN received"]
    RC --> M{"find_shortages():<br/>fewer units than the ASN?"}
    M -- yes --> E["Raise receiving_shortage exception<br/>(SKU, expected, received, short qty, value)"]
    M -- no --> SH
    E --> SH["2. Ship open orders that have enough stock<br/>on their home shelves"]
    SH --> SP{"3%: picker finds a shelf short?"}
    SP -- yes --> HP["Hold the order, raise short_pick exception<br/>(order, SKU, shelf, ordered, found)"]
    SP -- no --> DL["Parcels shipped 2 days ago:<br/>delivered"]
    HP --> DL
    DL --> A["3. Maybe a new ASN arrives<br/>(truck due in 1-6 hours)"]
    A --> O["4. 0-3 new customer orders"]
    O --> CC["5. Maybe count a shelf<br/>(a mismatch raises cycle_count_discrepancy)"]
    CC --> MS["6-7. Recounts; maybe a message<br/>(about an exception, a brand's question,<br/>or a staff note)"]
    MS --> DD{"8. 1.5%: a customer reports<br/>a delivery damaged?"}
    DD -- yes --> DX["Damage report, photo notes,<br/>damage exception"]
    DD -- no --> T
    DX --> T["Move the clock forward one hour, commit"]
```

1. **Receiving.** For every ASN whose truck is due, the simulator decides what was actually counted (`_count_truck`). Most trucks match. With probability `shortage_rate` (default 30%), one or more lines are short by 1% to 20%, at least one unit. The range is wide so that some shortages fall inside Kettle Ridge's 2% tolerance and some do not. The receipt is saved, the stock goes on the shelf, and `find_shortages()` (`matching.py`) compares the ASN with the receipt. Any short lines become one exception.
2. **Shipping.** Each open order placed before this hour ships if every line has enough stock on its product's home shelf. One that doesn't stays open and is tried next hour. With probability `short_pick_rate` (default 3%, about once a simulated day) the picker finds a shelf short even though the record says there is enough: the order's status becomes `held` and a `short_pick` exception records the order, SKU, shelf, ordered and found quantities and the picker's note. The system's quantity is not changed. Six products also start with stock on a reserve rack (`R-01-01` and up, `RESERVE_STOCK` in `catalog.py`), which receiving and shipping never touch: it is where the fulfillment agent looks first. Parcels are **delivered** two days after shipping (`catalog.PARCEL_DELIVERY_TIME`): each hour, orders shipped that long ago get `orders.delivered_at`, as a carrier's tracking feed would report. No random numbers, so nothing else a seed produces changes.
3. **New ASNs.** With probability 40% per hour, a random brand's supplier sends an ASN for some of its products, in whole cases.
4. **New orders.** Between 0 and 3 orders arrive for invented customers.
5. **Cycle counts.** With probability `count_rate` (default 30%), one shelf is counted. With probability `count_mismatch_rate` (default 15%) the count doesn't match, about once a simulated day. A third of mismatches are a whole case put away on the next shelf: the next shelf is counted too, the case is found where the system expected none, and the counter leaves a note. The rest are 0.5% to 10% short with no explanation. Either raises a `cycle_count_discrepancy` exception with the SKU, shelf, expected and counted quantities and the missing value. The system's quantity is not changed: correcting it is what the inventory agent proposes and a person does.
6. **Recounts.** Recounts the inventory agent requested are carried out (Phase 3, decision 0011).
7. **Messages.** About 3 a day, a free-text note from floor staff or an email from a brand (Phase 4, decision 0014), routed by the supervisor. Half are about an open exception. A quarter are a brand's question about no exception (decision 0017): where an order is or its tracking (a third of those), how much of a product is in stock (a quarter), what an invoice charge covers (a quarter), or a refund of an invoice charge, which only a person can decide. The rest are floor staff notes no agent can act on.
8. **Damage** (Phase 4, decision 0015). Every ASN has a freight carrier and every shipped order a parcel carrier and tracking number. In step 1, about 5% of unloaded trucks (`dock_damage_rate`) bring some damaged units of one product, recorded as `receipt_lines.damaged_qty`. Here, with a 1.5% chance each hour (`delivery_damage_rate`, roughly 1% of deliveries), a customer reports one unit of an order shipped in the last three days arrived broken. Each damage gets a report (`damage_reports`, `DMG-000000`), two photo descriptions (`damage_photos`; about 60% point at the carrier, 40% at the warehouse) and a `damage` exception for the damage and claims agent (see [`../agents/damage.md`](../agents/damage.md)).
9. **Billing** (Phase 4, decision 0016). When a week closes (Monday 00:00, before that hour's work), each brand's pallets are counted (`storage_snapshots`, 40 cases to a pallet) and its week is priced with `billing.price` from its receipts, pallets, shipped orders and rate card (`rate_cards`). About 30% of invoices (`invoice_error_rate`) get one mistake: a rate about 20% high, an order billed twice, or a contract term ignored. The brand disputes 80% of wrong lines (`dispute_error_rate`) and a line of 15% of right invoices (`mistaken_dispute_rate`), raising a `billing_dispute` exception with its complaint, for the billing agent (see [`../agents/billing.md`](../agents/billing.md)).

### Repeatable runs

All randomness comes from `random.Random(seed)`, with cycle counts on a second generator started from `seed + 1`, short picks on a third from `seed + 2`, and recounts, messages, dock damage, delivery damage and billing on their own (`seed + 3` to `seed + 7`), so adding them left every seed's receiving history unchanged, and every query that feeds a decision has an `ORDER BY`, so the same seed from a fresh reset always produces the same data. Tests check this, and later the evals rely on it: an eval needs the same scenario every time.

### Running it

```bash
docker compose up -d
uv run python -m dockhand.warehouse --reset --seed 42 --steps 24
uv run python -m dockhand.warehouse --steps 0 --delay 5     # keep running until Ctrl+C
uv run python -m dockhand.warehouse --status                # print a summary and exit
```

`--reset` deletes all warehouse data and reloads the catalog. Without it, the simulator carries on from its saved clock. The clock also records `reset_at`, the real time of the last reset: numbers start again at `EXC-000001` then, so the operations briefing ignores Dockhand's records from before it (decision 0018).

`--status` prints the simulated time and, for every brand (including brands with no activity), the ASNs in transit, open orders, open exceptions, and the total value of open shortages in dollars. It runs no simulation steps and only reads, so it is a quick check that the simulator is producing exceptions. It can be combined with `--reset` (reset first, then print). The code is `warehouse_status(conn)` in `src/dockhand/warehouse/status.py`, which returns dataclasses; the table is formatted separately.

## Design decisions and tradeoffs

- **The simulator raises the exception, not Dockhand.** In real life the WMS flags the mismatch and people deal with it. Keeping detection in the simulator means Dockhand's agents start from the same place they would at a real customer.
- **PostgreSQL from day one, plain SQL** (decision 0002). The agents' tools and Phase 5's row-level security will read these exact tables, so there is no rework later. Plain SQL with `psycopg` keeps every query visible.
- **A separate `warehouse` schema.** The data belongs to the 3PL's system; Dockhand's own tables (runs, audit trail) will sit beside it, not mixed in. With a real customer this would be a different system altogether, reached through a connector.
- **Tenant ids on every row now.** Adding isolation in Phase 5 is then a matter of policies, not reshaping data.
- **One transaction per step.** If the process crashes mid-hour, no half-received truck is left behind.
- **Simple on purpose.** One picking shelf per product (some with a reserve shelf), no lots or expiry dates in the data, overages ignored, orders either ship whole or wait. Each of these can be added when an agent needs it; the inventory agent needed misplaced stock, so cycle counts can find a case on the wrong shelf.
- **Simulated time, not wall-clock time.** Steps run as fast as you like, which keeps tests quick. `--delay` makes it feel live for a demo.

## In short

Dockhand works alongside a 3PL's existing warehouse system, so for the demo I built a small simulated one. It has a demo 3PL with three brands whose receiving rules differ, and a generator that runs in simulated hours: ASNs arrive, trucks are counted, orders ship. When a count comes up short against the ASN, it raises an exception, just like a real WMS would. That's the input to the agents. It's seeded, so every run with the same seed is identical, which is what makes the later evals repeatable. It lives in Postgres with tenant and brand ids on every row from day one, so the multi-tenant isolation I add later is enforced in the database, not in prompts.
