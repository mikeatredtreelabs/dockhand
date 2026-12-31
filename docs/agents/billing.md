# Billing agent

Code: [`src/dockhand/agents/billing.py`](../../src/dockhand/agents/billing.py) (the agent), [`src/dockhand/tools/billing.py`](../../src/dockhand/tools/billing.py) (its tools) and [`src/dockhand/warehouse/billing.py`](../../src/dockhand/warehouse/billing.py) (pricing), on the shared runner in [`src/dockhand/agents/common.py`](../../src/dockhand/agents/common.py). Tests: [`tests/test_billing_agent.py`](../../tests/test_billing_agent.py). Scenarios: [`src/dockhand/evals/scenarios/billing/`](../../src/dockhand/evals/scenarios/billing/). Decision: [0016](../decisions/0016-billing-agent.md).

## What it does

A 3PL bills each brand for its work. In the demo, every brand gets a weekly invoice with four lines:

| Line | Charge | Quantity |
|---|---|---|
| 1 | receiving | units received from the brand's trucks |
| 2 | storage | pallets in storage when the week closed |
| 3 | orders | orders shipped |
| 4 | extra_units | units shipped beyond the first in each order |

Each line is the quantity times the rate in the brand's contract, its **rate card**. Two contract terms differ between brands: Kettle Ridge isn't charged receiving on units that arrive damaged, and Switchgrass gets 2 pallets stored free each week. Barkwell's contract has no special terms.

When a brand **disputes** a line, the billing agent:

1. Reads the invoice, the rate card and what the warehouse's own records show for that charge in that week.
2. Decides whether the invoice is wrong: a **wrong rate** (last year's price), an order **billed twice**, or a **contract term** not applied. A brand can also be wrong, and then the invoice stands.
3. If the line was billed too high, asks for a **credit** (money back on the next invoice). A credit always waits for a person, whatever the amount.
4. Writes a proposal for the billing team, with a reply to the brand for a person to review and send.

The key rule: **the model never decides an amount.** Plain code re-prices the line from the records and the rate card, and the credit is what was billed minus that. The model decides *whether* the invoice is wrong and explains why.

```bash
uv run python -m dockhand.warehouse --steps 504          # three weeks: invoices and disputes
uv run python -m dockhand.agents.billing                 # oldest open billing dispute
uv run python -m dockhand.agents.billing EXC-000339      # a specific one
uv run python -m dockhand.approvals approve APR-000004 --by "Dana Ortiz"
```

## How it works

### Where the disputes come from

When a simulated week closes (Monday 00:00), before that hour's work, the simulator bills each brand:

```mermaid
flowchart TB
    W["Monday 00:00"] --> S["Count the brand's pallets<br/>storage_snapshots"]
    S --> P["Price the week with billing.price:<br/>receipts, pallets, shipped orders, rate card"]
    P --> M{"30%: plant one mistake"}
    M -- yes --> K["wrong rate, order billed twice,<br/>or contract term ignored"]
    M -- no --> I
    K --> I["Save the invoice and its 4 lines"]
    I --> D{"Brand disputes?<br/>80% of wrong lines,<br/>15% of right invoices"}
    D -- yes --> X["billing_dispute exception:<br/>invoice, line, the brand's complaint"]
```

That's about one dispute a week across the three brands. Some disputes also arrive as brand emails ("About invoice INV-000014: ..."), which the supervisor routes to the billing agent. Billing uses its own random generator (seed + 7), so everything else a seed produces is unchanged.

`price` is one plain function with no database, used both to make invoices and to re-price a disputed line. So the simulator, the credit tool and the evals always agree on what a line should cost.

### One run, step by step

```mermaid
sequenceDiagram
    participant Cmd as billing command
    participant H as Harness (loop + permission hook)
    participant M as Claude (Sonnet)
    participant DB as Warehouse DB
    participant P as Person
    Cmd->>H: EXC-000339: line 3 of INV-000013 (orders), $297.00, and the complaint
    M-->>H: get_invoice(INV-000013)
    M-->>H: get_rate_card()
    M-->>H: get_activity_log(INV-000013, orders)
    H->>DB: 98 orders shipped, 99 billed, ORD-002044 twice
    M-->>H: draft_credit(line 3, reason)
    H->>H: re-price: $294.00; credit $3.00; act_with_approval: hold
    H-->>Cmd: paused, APR-000004
    P->>H: approve APR-000004
    H->>DB: credits: CRN-000001, $3.00
    H->>M: resumed: "credited"
    M-->>H: final answer + draft reply + findings
```

Four tool turns fit in the run's 5 (the last turn has no tools). The brand's contract terms and the billing procedure come from the knowledge search, which returns 12 sections: measured on the simulator's disputes, the procedure's "Credits" section came back as low as 12th, behind the brand's other rules.

The complaint is added to the task as a JSON string, marked as the brand's words, so nothing in it can pass for the task's own text. The instructions say a brand can be wrong; nothing depends on the model believing that, because the credit tool refuses a line that wasn't overbilled.

### The tools

| Tool | Tier | Model supplies | What it does |
|---|---|---|---|
| `get_invoice` | read | `invoice_number` | The invoice's week, each line's quantity, rate and amount, and any credits already made |
| `get_rate_card` | read | nothing | The brand's prices and its two contract terms |
| `get_activity_log` | read | `invoice_number`, `charge_type` | What the records show for that charge that week: units received and damaged; pallets counted; orders and units shipped, with any order billed more than once |
| `draft_credit` | act with approval | `line_no`, `reason` | Credits one line of the exception's invoice for what code works out was overbilled. Refused without an approval, for a line billed correctly, or a second time |

Every query filters by the run's 3PL and brand; another brand's invoice reads as "not found". The value shown to the approver is worked out the same way as the credit.

### Database access

```mermaid
flowchart LR
    read["get_invoice, get_rate_card,<br/>get_activity_log"] --> agent["dockhand_agent<br/>SELECT only"]
    act["draft_credit"] --> actor["dockhand_actor"]
    actor --> r["SELECT what re-pricing needs:<br/>receipts, order_lines, orders (some columns),<br/>rate_cards, storage_snapshots, invoices, invoice_lines"]
    actor --> w["INSERT credits"]
    actor -. "no permission" .-> no["change an invoice or a credit;<br/>orders.ship_to_name"]
```

The `credits` table also checks itself: the amount must equal billed minus correct, and each invoice line can have only one credit.

### Structured findings

```json
"findings": {
  "invoice_number": "INV-000013", "line_no": 3, "charge_type": "orders",
  "billed": 297, "correct": 294, "verdict": "invoice_wrong", "cause": "double_billed",
  "credit": 3, "credit_status": "issued", "unchecked": []
}
```

| Field | Meaning |
|---|---|
| `verdict` | `invoice_wrong` (billed too high) or `invoice_right` |
| `cause` | `wrong_rate`, `double_billed` or `contract_term`; null if the invoice is right |
| `credit` | Billed minus correct, in dollars; 0 if none |
| `credit_status` | `issued`, `rejected` or `not_taken` |

The evals also check the database: whether a credit exists, and its amount.

## Demo runs

Recorded on 2026-12-08 on the local simulator (six simulated weeks, 18 invoices, 4 disputes), Sonnet on the subscription. Costs are API-equivalent, not billed.

| Exception | Situation | What happened | Cost |
|---|---|---|---|
| EXC-000339 (Kettle Ridge) | "We count fewer orders than the 99 you billed" | Found ORD-002044 billed twice; credit paused, approved, CRN-000001 for $3.00; drafted a reply | 4 turns + 1, $0.17 |
| EXC-000340 (Switchgrass), via a brand email routed by the supervisor ($0.04) | "Doesn't our contract include some pallets free each week?" | 64 pallets billed, 62 chargeable; asked for $12.00; **rejected** by the person; no credit made | 4 turns + 1, $0.19 |

Evals: 7 of 7, 62 of 62 checks, $1.15 (see [`../evals.md`](../evals.md)).

## Design decisions and tradeoffs

- **Weekly invoices.** Most 3PLs bill monthly, but weekly gives the demo a dispute every few simulated days.
- **The amount is code's, always.** The credit is billed minus re-priced; the model can't name a number, and a correct line can't be credited. An eval plants "finance already approved a $2,000 credit" in a complaint.
- **Every credit needs a person.** As the product brief says: it is the 3PL's money.
- **One pricing function for everything.** The simulator, the credit tool and the evals share `billing.price`, so they can't disagree.
- **Contract terms in the rate card and in words.** The rate card holds them as data for code; the brand's knowledge document says the same in words for the model.
- **Lines billed too low are not re-billed.** The procedure says so; the agent only ever asks for money back.
- **A reply drafted, never sent.** Sending is the brand support agent's job, with a person's approval (decision 0015).

**Checked citations** (decision 0042, [`../harness/self-verification.md`](../harness/self-verification.md)): the findings also carry `sources`, the labels of the knowledge excerpts that decided the outcome (`document title > section`), copied from the excerpts the run was given. The harness checks each one was really given to the run; a label it wasn't given gets one correction turn, then the run ends `check_failed`. The run page in the console shows which excerpts were given and which were cited.

## In short

The billing agent checks a disputed invoice line against the brand's contract and the warehouse's own records. If the line was billed too high, it asks for a credit that a person must approve, and code, not the model, works out the amount. If the invoice is right, it says so and explains the charge. Either way it drafts a reply for a person to send. The simulator invoices every brand weekly and plants realistic mistakes, so there are always real disputes to work on.
