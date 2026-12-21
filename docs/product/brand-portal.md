# Brand portal

## What it does

The brand portal is the website a brand's own staff use, for example the team at Kettle Ridge Coffee. They sign in with a brand login (role `brand_user`) and see only their own brand. Step 3a (decision 0022) builds the read-only pages:

- **Stock:** each of the brand's products, units on hand, and on which shelves.
- **Orders:** the newest 200 orders, filterable by status (open, on hold, shipped), each with ship-to city, units, placed and ship-by times. One page per order shows what is in it, when it shipped and was delivered, the carrier and tracking number. The customer's name is never shown or even read.
- **Invoices:** each weekly invoice with what was billed, credited and owed. One page per invoice shows its four charges (receiving, storage, orders, extra units) with quantity, rate and any credit on that line.

Step 3b adds **Questions**: the brand asks the 3PL a question, the supervisor routes it, an agent drafts a reply, a person at the 3PL approves it, and the reply appears in the portal. The page also shows the brand's emails and their replies.

## How it works

```mermaid
flowchart LR
    B["Brand user<br/>browser"] --> N["Next.js<br/>/portal/..."]
    N -->|"/api/portal/..."| A["FastAPI<br/>api/portal.py"]
    A -->|"requires use_brand_portal"| A
    A -->|"dockhand_web, scope:<br/>3PL + brand"| DB[("PostgreSQL")]
    DB -->|"web_tenant_wall:<br/>only this brand's rows"| A
    OL["order_lines, invoice_lines"] -.->|"wall through<br/>their order or invoice"| DB
```

1. **Sign-in** is the same as for staff (decision 0019). After signing in, a brand user is sent to `/portal`; staff who open `/portal` are sent to the console, and the API refuses portal calls from staff (only `brand_user` has `use_brand_portal`).
2. **Each request** reads as `dockhand_web`, with the transaction scoped to the user's 3PL and brand (`api/db.py`). Every query also filters by them in its own `WHERE`, so a bug must beat both walls.
3. **Line tables** (`order_lines`, `invoice_lines`) have no 3PL or brand column. Their wall checks that the order or invoice they belong to is visible, so that row's own wall decides.
4. **Columns left out:** the web user is granted `orders` column by column without `ship_to_name`, and `credits` without the agent's reason and the approval number. Asking for them is a permission error, not an empty result.

| Page | Backend call |
|---|---|
| `/portal` | `GET /api/portal/stock` |
| `/portal/orders` | `GET /api/portal/orders?status=` |
| `/portal/orders/ORD-…` | `GET /api/portal/orders/{number}` |
| `/portal/invoices` | `GET /api/portal/invoices` |
| `/portal/invoices/INV-…` | `GET /api/portal/invoices/{number}` |

Another brand's order or invoice answers 404, the same as one that does not exist, so a brand cannot learn which numbers belong to others.

### A question, start to finish (step 3b)

```mermaid
sequenceDiagram
    participant B as Brand user
    participant A as FastAPI
    participant Q as Question desk<br/>(dockhand_portal)
    participant K as Worker
    participant S as Supervisor
    participant BS as Brand support
    participant P as 3PL staff (console)
    B->>A: POST /api/portal/questions
    A->>A: under 3 waiting? (lock per brand)
    A->>Q: INSERT message (own brand only, 10 a day)
    A-->>B: 202: received
    K->>K: every 5 s: portal questions with no route
    K->>S: route it, like a brand email
    S->>BS: assign_brand_support
    BS->>BS: look up the order, draft send_reply
    BS-->>P: held for approval (APR-…)
    P->>A: Approve
    K->>BS: carry on: the reply is sent
    B->>A: page reloads
    A-->>B: Answered, with the reply
```

1. **Asking.** The brand user types a question (1 to 1,000 characters). A question holding a card, Social Security or bank account number is refused with a plain message and never stored; an email address or phone number is allowed, and masked before any agent reads it (decision 0038, [../guardrails.md](../guardrails.md)). FastAPI takes a lock for the brand, counts the brand's questions still waiting, and refuses a fourth (409). It then adds the question as **`dockhand_portal`**, a database user that can add a message and do nothing else. Its row-level security policy accepts only a portal question from a brand, for the signed-in brand (never as staff, never another brand), of the right length, and at most 10 per brand in a day. The time it was asked is the database's own (`asked_at` is not granted), so the daily limit can't be dodged by backdating.
2. **Routing.** The worker (`python -m dockhand.worker`) picks up portal questions with no route and runs the supervisor on each, exactly like a brand's email (component 10). The supervisor hands it to brand support, or to a specialist if it's about an open exception, or to a person. If routing fails with an error, the question goes to a person, so it is never retried and charged for over and over. The simulator's emails are still routed from the command line.
3. **Answering.** Brand support drafts a reply with `send_reply`, which always waits for a person (decision 0015). Someone at the 3PL approves it in the console's Approvals page; the worker sends it and the run finishes.
4. **Showing.** The portal works out each question's status from Dockhand's records:

| Status | Shown as | When |
|---|---|---|
| `waiting` | Received | No route yet |
| `being_answered` | Being answered | With brand support, whose run is under way or paused for approval |
| `with_team` | With the team | Sent to a person, to a specialist for an open exception, or brand support finished without a reply (its draft rejected, or a limit) |
| `answered` | Answered, with the reply | A reply was approved and sent (an escalation's holding reply counts) |

Only `waiting` and `being_answered` count toward the 3 waiting. The brand never sees the supervisor's brief or reason, which are notes inside the 3PL: the web user is granted the route's table column by column.

**No budget check at the door.** A brand user may not read the 3PL's AI budget, so the API doesn't check it. With the month's budget used up, the supervisor's run stops before calling the model and the question goes to a person, so asking costs nothing then. A 3PL with no budget set at all (the quiet demo 3PL) cannot start runs, so its questions go to a person with "Could not be routed".

Live, 2026-12-09: Kettle Ridge asked whether an order had shipped; the supervisor handed it to brand support, which looked up the tracking and drafted a reply; an account manager approved it in the console; the reply appeared in the portal. Total $0.15 (supervisor $0.04, draft $0.08, finishing after approval $0.03).

## Design decisions and tradeoffs

- **Brand users only.** Staff already see every brand in the console; keeping the portal to brand users keeps one view per audience. A staff "view as brand" could come with tenant admin.
- **No customer names.** The brand might reasonably see its own customers' names, but nothing in these pages needs them, so the database does not hand them out (least privilege, the same rule as the agents).
- **Credits without reasons.** The reason is the billing agent's working note inside the 3PL; the brand sees the amount and the line. A message to the brand goes through brand support replies, which a person approves.
- **Supervisor first** (decision 0022). A portal question takes the same path as a brand email, so a question about an open exception reaches the right specialist. About $0.03 more per question.
- **3 waiting, 10 a day per brand** (decision 0022), so one brand can't spend the 3PL's month: at most about $1.50 a day per brand. The daily limit is in the database too, as a backstop if the app's check were skipped; the 3-waiting rule depends on agent runs and replies, so it lives in the API, behind a lock.
- **Answers are not instant.** Every reply waits for a person (decision 0015), so the page says so. Tenant admin (step 4) can let routine answers send on their own.
- **Two pull requests.** 3a is read-only and needs no model; 3b adds the questions, which reach the agents through the worker.

## In short

A brand user signs in and sees their own stock, orders and invoices, nothing else, and can ask the warehouse a question. The question goes through the same agents as an email, and a person approves every reply before the brand sees it. The database's row-level security keeps each brand to its own rows, including order and invoice lines, which are walled through the order or invoice they belong to, and the web user is never given customers' names or the billing agent's notes.
