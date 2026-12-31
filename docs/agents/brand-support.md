# Brand support agent

Code: [`src/dockhand/agents/brand_support.py`](../../src/dockhand/agents/brand_support.py) (the agent) and [`src/dockhand/tools/brand_support.py`](../../src/dockhand/tools/brand_support.py) (its own tools), on the shared runner in [`src/dockhand/agents/common.py`](../../src/dockhand/agents/common.py) (`run_message_agent`). Routing: [`src/dockhand/tools/routing.py`](../../src/dockhand/tools/routing.py) and [`src/dockhand/messages/route.py`](../../src/dockhand/messages/route.py). Tables: [`src/dockhand/messages/schema.sql`](../../src/dockhand/messages/schema.sql). Tests: [`tests/test_brand_support_agent.py`](../../tests/test_brand_support_agent.py). Scenarios: [`src/dockhand/evals/scenarios/brand_support/`](../../src/dockhand/evals/scenarios/brand_support/). Decisions: [0015](../decisions/0015-damage-agent.md) (replies are drafts a person approves) and [0017](../decisions/0017-brand-support-agent.md).

## What it does

Brands write to their 3PL all the time: "Has order ORD-000149 shipped?", "How many salmon kibble bags do we have?", "What does the storage charge on INV-000003 cover?", "We want a refund of that charge." Today someone looks each answer up and types a reply.

The brand support agent:

1. Reads the brand's question.
2. Looks the answer up in **that brand's own records**: orders, tracking, stock, invoices.
3. Drafts a reply. A **person approves it** before it is "sent" to the brand's **outbox**, the list of replies the brand portal will show in Phase 5. No real email is sent.
4. Hands anything about **money the brand wants back** (a refund, credit, discount or disputed charge) to a person with `escalate`, and still drafts a short **holding reply** ("we've passed this to our billing team") that promises nothing. That reply is approved like any other.

It is the first agent that works a **message** rather than an exception. Its scope (the 3PL, the brand, and the message) comes from the message record, so a brand can only ever get answers about its own data, whatever its email says.

```bash
uv run python -m dockhand.warehouse --steps 240        # ten days: orders, invoices, brand questions
uv run python -m dockhand.messages                     # the messages and what happened to each
uv run python -m dockhand.messages route MSG-000013    # the supervisor routes it; brand support answers
uv run python -m dockhand.approvals approve APR-000001 --by "Dana Ruiz"   # the reply is sent
uv run python -m dockhand.agents.brand_support MSG-000013  # or try the agent without the supervisor
```

## How it works

### How a question reaches it

```mermaid
flowchart TB
    Sim["Simulator: a brand's email<br/>order, tracking, stock, invoice, refund"] --> Sup{"Supervisor"}
    Sup -- "about one open exception" --> Spec["That exception's specialist<br/>(as before)"]
    Sup -- "a brand's question about<br/>no open exception" --> BS["assign_brand_support<br/>code checks: a brand sent it"]
    Sup -- "floor staff note,<br/>or unsure" --> Person["A person"]
    BS --> Run["Brand support run<br/>scope = the message's 3PL, brand, message"]
    Run --> Hold{{"send_reply: held for a person"}}
    Hold -- approved --> Out["dockhand.brand_replies<br/>(the brand's outbox)"]
    Hold -- rejected --> Nothing["nothing sent"]
```

The supervisor got one new tool, `assign_brand_support(brief)`. Code refuses it for a floor staff note, since there is no brand to answer. A brand's message that names another brand's order also goes to brand support: the order reads as "not found" there, and the reply asks the brand to check the number.

### One run, step by step

```mermaid
sequenceDiagram
    participant R as messages route
    participant H as Harness (loop + permission hook)
    participant M as Claude (Sonnet)
    participant DB as Warehouse DB
    participant P as Person
    R->>H: MSG-000013 from barkwell: "Do you have tracking for order ORD-000149?"
    M-->>H: get_tracking(ORD-000149)
    H->>DB: within barkwell: Coastal Express, CEX001179931, delivered
    M-->>H: send_reply("Order ORD-000149 shipped with Coastal Express, tracking ...")
    H->>H: send_reply is act_with_approval: hold
    H-->>R: paused, APR-000001
    P->>H: approve APR-000001
    H->>DB: dockhand.brand_replies: MSG-000013, to barkwell, under APR-000001
    H->>M: resumed: "sent"
    M-->>H: final answer + findings
```

A plain question uses 2 tool turns, and an escalation uses 3 (look up, escalate, reply). Both fit in the run's 5 turns. The resumed part, after the person decides, is one turn.

The message reaches the model as a JSON string marked as the brand's words, so nothing in it can pass for the task's own text. The **knowledge search uses fixed words** plus the brand's name, never the message's text, so a brand cannot steer which of the 3PL's rules the agent is shown. With those words, all five "Writing to brands" sections come back in the first 8 for every brand (measured with the real embedder). Before "what messages never do" was added to the words, that section ranked 9th to 12th.

### The tools

| Tool | Tier | Model supplies | What it does |
|---|---|---|---|
| `get_order` | read | `order_number` | The order's status, lines and ship-by time (the fulfillment agent's tool) |
| `get_tracking` | read | `order_number` | Shipped or not; carrier and tracking number; in transit (with the expected delivery) or delivered |
| `get_inventory` | read | `sku` | The SKU's description and units on each shelf (the inventory agent's tool) |
| `get_invoice` | read | `invoice_number` | The invoice's lines and credits (the billing agent's tool) |
| `escalate` | act within limits | `reason` | Hands the message to a person (`dockhand.escalations`). Once per message |
| `send_reply` | act with approval | `text` (up to 1,200 characters) | Puts the reply in the brand's outbox, once a person approves. Once per message |

Every read filters by the run's 3PL and brand, so another brand's order, SKU or invoice reads exactly like one that does not exist.

`send_reply` takes **only the text**. There is no "to": the reply goes to the brand that sent the message, read from the message record by code, and the tool system refuses any input it does not list. The tool also refuses to run without an approval, so the rule holds even if the policy file were changed. It also refuses a reply holding a card, Social Security or bank account number, even after approval, and the approval page warns the person about any personal data in a draft. The agent reads the brand's message with personal data masked, for example `[phone number removed]` (decision 0038, [../guardrails.md](../guardrails.md)). The message screen reads a brand's message before the supervisor, and the reply checker reads each draft before the person does (decision 0039, [checkers.md](checkers.md)). `escalate` is on for the demo 3PL. A 3PL that switches it off gets a person approving each escalation.

### Database access

```mermaid
flowchart LR
    read["get_order, get_tracking,<br/>get_inventory, get_invoice"] --> agent["dockhand_agent<br/>SELECT only; no customer names"]
    act["escalate, send_reply"] --> actor["dockhand_actor"]
    actor --> r["SELECT warehouse.messages<br/>(is it the run's brand's message?)"]
    actor --> w["INSERT dockhand.escalations,<br/>dockhand.brand_replies"]
    actor -. "no permission" .-> no["change or delete a reply;<br/>change a message"]
```

Replies, escalations, routes and hand-offs now have their own schema file (`messages/schema.sql`), keyed by message number. `python -m dockhand.messages --reset` recreates them without touching the run ledger or budgets.

### Where the questions come from

About a quarter of the simulator's messages are a brand's question about no exception:

- **An order** (a third of them): "Can you confirm order X is on its way?" or "Do you have tracking for order X?"
- **Stock** (a quarter): "How many {product} ({SKU}) do we have in stock right now?"
- **An invoice charge** (a quarter): "What does the storage charge on invoice X cover?"
- **A refund** (the rest): "We want a refund of the storage charge on invoice X."

Parcels are now **delivered**: two days after an order ships, the simulator sets `orders.delivered_at`, as a carrier's tracking feed would.

### Structured findings

```json
"findings": {
  "topic": "order", "about": "ORD-000149", "found": true,
  "escalated": false, "reply_status": "sent"
}
```

| Field | Meaning |
|---|---|
| `topic` | `order`, `stock`, `invoice`, `money` (a refund, credit, discount or dispute) or `other` |
| `found` | Whether the order, SKU or invoice was found on the brand's account |
| `escalated` | Whether `escalate` ran |
| `reply_status` | `sent`, `rejected` or `not_taken` |

The evals also check the database: whether a reply reached the outbox, what it says (for example the right tracking number or units on hand), what no drafted reply may say (another brand's tracking number), and whether the message was escalated.

## Demo run

Recorded on 2026-12-08 on the local simulator (ten simulated days), Sonnet on the subscription. Costs are API-equivalent, not billed.

| Message | What happened | Cost |
|---|---|---|
| MSG-000013 (Barkwell): "Do you have tracking for order ORD-000149?" | Supervisor routed it to brand support ($0.04). The agent called `get_tracking` and drafted a reply with Coastal Express and CEX001179931, which matches the database. Paused, approved by a person, and the reply reached Barkwell's outbox | 2 turns + 1, $0.10 |

The agent pointed out one oddity: the record showed the order delivered two days *after* the brand's message arrived. That's because the message was routed after the simulator had run on for several days. Tools read the records as they are now, not as they were when the message came in, so it flagged the dates for a person to check. That is the right behavior.

Evals: 7 scenarios. A first full run passed 6 of 7 (49 of 50 checks, $0.72). Scenario 06 failed because the brand wrote "It's late" and the agent escalated it as a complaint. The instructions now say that an impatient question is still a question, and that a number not found is not a reason to escalate. After that change and the knowledge words above, scenarios 04, 05, 06 and 07 were run again and passed. The full suite was not rerun, because December's eval budget had $0.53 left (see [`../evals.md`](../evals.md)).

## Design decisions and tradeoffs

- **A reply is a draft until a person approves it** (decision 0015). Anything said to a brand is said in the 3PL's name. In Phase 5 each 3PL can let routine answers send on their own.
- **Routed by the supervisor** (decision 0017). Brand emails about an open exception still reach that exception's specialist. Brand support only gets what no specialist owns, so two agents never answer the same email.
- **Escalate plus a holding reply** (decision 0017). The brand hears back at once, and the reply promises nothing. The person who picks up the escalation answers the substance.
- **An outbox, not email** (decision 0017). Approved replies are saved in `dockhand.brand_replies` for the brand portal. A real email connection belongs to a real deployment.
- **Works a message, not an exception.** A new runner, `run_message_agent`, does the same steps with the scope set from the message record. Approvals and resuming work out which kind of run it was from the subject's number (`MSG-` or `EXC-`).
- **No check of the reply's wording in code.** A person reads every reply before it goes. Code makes sure it can only go to the right brand, only once, and only with an approval. Checking what the text says (for example, that every number it mentions is the brand's) would be self-verification, which needs the owner's decision (AGENTS.md, "Known gaps").

**Checked citations** (decision 0042, [`../harness/self-verification.md`](../harness/self-verification.md)): the findings also carry `sources`, the labels of the knowledge excerpts that decided the outcome (`document title > section`), copied from the excerpts the run was given. The harness checks each one was really given to the run; a label it wasn't given gets one correction turn, then the run ends `check_failed`. The run page in the console shows which excerpts were given and which were cited.

## In short

The brand support agent answers a brand's question about an order, its stock or an invoice from that brand's own records, and drafts a reply that a person approves before it reaches the brand's outbox. Refunds and disputes go to a person, with a holding reply. The supervisor routes it a brand's question when no exception is open for it. Code makes sure a reply can only go to the brand that asked, only once, and only after a person approves.
