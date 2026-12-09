# Demo requests and pretend billing

## What it does

Dockhand has no self-service sign-up and takes no payments: it is a demonstration, not a service anyone can buy. Instead:

- **Request a demo.** A public page, `/request-demo`, takes a name, work email, company, number of warehouses and an optional message. No sign-in.
- **The owner sets up a 3PL by hand.** From the command line, the owner lists the requests and, for one they accept, creates the 3PL with its first admin, who gets a temporary password.
- **Pretend billing.** A 3PL's admins see a Billing page: their plan, this month's usage, and monthly invoices worked out from it. A banner says no payment is taken. An admin can choose next month's plan.

This is Phase 5 step 5 (decision 0024). Everything lives in the `sales` schema: Dockhand's own business with 3PLs, apart from any warehouse.

## How it works

### A demo request

```mermaid
sequenceDiagram
    participant V as Visitor
    participant A as FastAPI
    participant P as Request desk<br/>(dockhand_public)
    participant O as Owner (command line)
    V->>A: POST /api/demo-requests (form)
    A->>A: valid form? hidden field empty?
    A->>P: INSERT the request
    P->>P: policy: fewer than 30 in the last hour?
    A-->>V: 202 "Thanks"
    O->>O: python -m dockhand.sales
    O->>O: python -m dockhand.sales setup DRQ-000001 --id lakeside
    O-->>O: new 3PL, admin, temporary password (shown once)
```

1. The form is checked by the API (lengths, an email shape, 1 to 50 warehouses) and again by the table's CHECK constraints.
2. **A hidden field** named `website` is invisible to people. Simple bots fill in every field; if it has a value, the answer is the same "thanks" but nothing is saved.
3. The request is added as **`dockhand_public`**, which can add a request and nothing else. It can read only *when* requests arrived (`requested_at`), never a name, email, company or message, so a bug in the public API can't leak anyone's request.
4. Its insert policy refuses the request if 30 already arrived in the last hour, from everyone together (`429`). A flood of fake requests can't grow without limit. It is a blunt limit: during a flood, real visitors are refused too until the hour passes.
5. Nothing is emailed. The owner reads requests with `python -m dockhand.sales`.

### Setting up a 3PL

`python -m dockhand.sales setup DRQ-... --id ID` runs as the development user, in one transaction, so it all happens or none of it does:

- the 3PL (named after the company);
- a cautious start: a $5 monthly AI budget with the demo's run limits, **every agent action off** (so each asks a person), a $200 approval limit;
- the Starter plan for the requested number of warehouses, from this month;
- the first admin, from the request's name and email, with a temporary password printed once (they must change it at first sign-in, as in step 4);
- the request marked as set up, so it can't be set up twice.

The new 3PL has no brands or warehouse activity; the simulator works only for the demo 3PL. A warehouse reset (`python -m dockhand.warehouse --reset`) removes 3PLs set up this way, like everything else in the warehouse.

### Pretend billing

```mermaid
flowchart LR
    S["sales.subscriptions<br/>plan per month"] --> CALC["sales/billing.py<br/>price()"]
    P["sales.plans<br/>Starter, Growth, Scale"] --> CALC
    R["dockhand.agent_runs<br/>exceptions worked"] --> CALC
    CALC --> PAGE["Billing page<br/>(admins)"]
    PAGE -->|"choose next month's plan"| S
    PAGE -.->|"logged"| LOG["accounts.admin_changes"]
```

| Plan | Per warehouse per month | Exceptions included per warehouse |
|---|---|---|
| Starter | $499 | 300 |
| Growth | $999 | 1,000 |
| Scale | $1,999 | 3,000 |

Each exception over the plan is $1.50. The prices are invented.

An invoice is worked out when the page is opened, never stored:

1. **The plan for a month** is the subscription row in effect on its first day. `sales.subscriptions` has one row per plan change, each starting on the first of a month.
2. **Usage** is the number of different exceptions the 3PL's agents worked that month: distinct `EXC-` numbers in the run ledger whose runs started in the month (UTC, like the AI budget). A run that paused and resumed counts once; messages and briefings don't count.
3. **The total** is the plan price times the warehouses, plus $1.50 for each exception beyond the plan's allowance times the warehouses (`price()` in `sales/billing.py`, plain arithmetic).
4. The current month is marked "so far".

**Choosing a plan** writes a row starting on the first of next month and a line in the change log. So an invoice never changes once its month has begun, and choosing again before then just replaces the choice. The admin desk's policies allow exactly that: its own 3PL, only next month, and the same number of warehouses as now (warehouses are agreed with Dockhand, not chosen on the page). It reads three columns of the run ledger for its own 3PL to count usage, and the plans.

### Commands and API

```bash
uv run --env-file .env python -m dockhand.sales --reset          # recreate (deletes requests)
uv run --env-file .env python -m dockhand.sales                  # list requests
uv run --env-file .env python -m dockhand.sales show DRQ-000001
uv run --env-file .env python -m dockhand.sales setup DRQ-000001 --id lakeside-logistics
```

| Endpoint | Who | Returns |
|---|---|---|
| `POST /api/demo-requests` | Anyone | `202`; `422` for a bad form, `429` over the hourly limit |
| `GET /api/admin/billing` | Admins | Plans, current and next plan, warehouses, up to 12 invoices; `null` without a subscription |
| `POST /api/admin/billing/plan` | Admins | Choose next month's plan (`plan_id`) |

## Design decisions and tradeoffs

- **Demo requests, not sign-up** (decision 0024). The owner decides who gets in, and nobody can create a tenant on their own. Self-service sign-up would also need email verification, which Dockhand doesn't send.
- **Pretend billing, not a payment provider.** No secrets, no outside service, nothing to secure for card data, and the page still shows how the pricing works.
- **Invoices worked out, not stored.** Plain arithmetic from three tables is easy to check, and changes only start next month, so the results don't move.
- **One limit for everyone on the public form.** A per-visitor limit needs the visitor's address, which the app doesn't record. The hosting platform's firewall (step 7) can add one.
- **The owner's commands use the development user,** like every setup command. They are never reachable from the web.

## In short

Visitors request a demo through a public form that can only add a request and is capped at 30 an hour; the owner reads requests and sets up a 3PL with its first admin from the command line. Admins see pretend billing: a plan priced per warehouse with tiers by exceptions handled, this month's usage, and invoices worked out from the run ledger, with plan changes starting next month and no payment ever taken.
