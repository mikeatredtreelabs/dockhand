# Architecture: a tour of what is built

This is the map of the whole repository as it stands in Phase 6. Start here; each section links to the detailed doc for its area. Update it whenever a phase adds a major part.

## What it does

Dockhand gives a 3PL a team of AI agents that work warehouse exceptions, with people approving the important decisions. The repository holds every running part of that:

- **A simulated warehouse** that plays the part of a 3PL's warehouse system: trucks arrive, orders ship, shelves are counted, invoices go out, and some of it goes wrong, which creates exceptions and messages for the agents.
- **The agent harness and eight agents** (`src/dockhand/harness/`, `src/dockhand/agents/`): the supervisor routes messages; six specialists investigate exceptions and brands' questions; the briefing agent summarizes the day. The harness enforces the permission policy, budgets and the audit trail, and calls Claude through Claude Code.
- **The worker**, which carries out what people decide in the console: runs approved calls, carries on paused runs, writes requested briefings, routes portal questions.
- **The FastAPI app** with two front doors onto the same data: the REST API under `/api` for the website, and the MCP server at `/mcp` for a person's own AI assistant (decisions 0030 and 0031). Both read through one service layer, as the signed-in person, behind row-level security.
- **The Next.js app** in `web/`: the public website, the operations console, the brand portal, the Tokens pages and the OAuth Allow page.
- **PostgreSQL**, in Docker locally and on Neon for the hosted demo, with a tenant wall (row-level security) on every table that belongs to a 3PL.
- **Automation that protects the code**: checks that every change must pass, a locked `main` branch, and a software factory that turns a written spec into a pull request.

## How it works

### The big picture

```mermaid
flowchart LR
    person["A person<br/>3PL staff or brand user"]
    assistant["A person's AI assistant<br/>e.g. Claude Code (MCP host)"]
    subgraph local["Your computer"]
        web["Next.js app, web/<br/>website, console, portal"]
        subgraph apibox["FastAPI app"]
            rest["/api<br/>REST for the website"]
            mcp["/mcp<br/>MCP server, read only"]
            svc["Service layer<br/>services/"]
            rest --> svc
            mcp --> svc
        end
        worker["Worker<br/>carries out decisions"]
        orch["Orchestration<br/>supervisor agent, routing"]
        harness["Harness + 8 agents<br/>policy, budgets, events"]
        claude["Claude Code<br/>the model, on the subscription"]
        sim["Warehouse simulator"]
        db[("PostgreSQL in Docker<br/>warehouse, dockhand, accounts,<br/>sales, knowledge, tenancy")]
        web -- "/api" --> rest
        svc -- "reads as the person,<br/>behind the tenant walls" --> db
        rest -- "records decisions" --> db
        worker -- "picks up decisions" --> db
        worker --> orch --> harness
        harness -- "tools, as agent users" --> db
        harness --> claude
        sim -- writes --> db
    end
    subgraph hosted["Hosted live demo, look don't act"]
        vweb["Website on Vercel"]
        vapi["API on Vercel<br/>DEMO_MODE, /api and /mcp"]
        neon[("Neon PostgreSQL<br/>a snapshot")]
        vweb --> vapi --> neon
    end
    subgraph github["GitHub"]
        ci["CI<br/>lint, format, tests, web build"]
        main["main branch<br/>PR + green CI only"]
        ci -- "pass, then merge" --> main
    end
    person --> web
    person --> vweb
    assistant -- "/mcp, token or OAuth key" --> mcp
    assistant -. "/mcp, OAuth key only" .-> vapi
    db -. "hosting load --replace" .-> neon
    main -- "deploys" --> hosted
    local -- "push a branch, open a PR" --> ci
```

Read it from the left: a person uses the website, which reaches the API through `/api`; a person's AI assistant reaches the same data through `/mcp`. The API only reads and records decisions. It never calls the model or changes the warehouse: the worker picks up each decision and hands the work to the orchestration layer and the harness, which is the only part that talks to Claude. The hosted demo runs the website and the API on Vercel over a snapshot on Neon, and refuses every change.

| Part | What it is for |
|---|---|
| Warehouse simulator | Makes believable, repeatable problems, because a real 3PL's system is not available (see [product/warehouse-simulator.md](product/warehouse-simulator.md)) |
| Harness and agents | Investigate exceptions and messages, act within limits, pause for a person above them (see [harness/](harness/README.md) and [agents/](agents/)) |
| Worker | Turns a person's click in the console or a brand's question into agent work, so the web server never acts |
| FastAPI app: `/api` | Sign-in, sessions and roles, and the data for the website, behind row-level security (see [product/accounts-and-tenancy.md](product/accounts-and-tenancy.md)) |
| FastAPI app: `/mcp` | The MCP server: six read-only tools for a person's AI assistant, with personal access tokens or OAuth, call limits and a call log (see [product/mcp-server.md](product/mcp-server.md)) |
| Next.js app | The website, the console, the brand portal, the Tokens pages and the Allow page (see [product/operations-console.md](product/operations-console.md)) |
| PostgreSQL | All the data; Docker gives everyone, and CI, the identical database; Neon hosts the demo's snapshot |
| Vercel and Neon | The public live demo (see [product/live-demo.md](product/live-demo.md)) |
| CI and branch protection | Every change is checked before it reaches `main`, whoever wrote it |
| Software factory | Small specs are built by Claude Code and arrive as ordinary pull requests (see [software-factory.md](software-factory.md)) |

### Every file

The warehouse folder, `src/dockhand/warehouse/`, holds almost all of the real code.

| File | What it does |
|---|---|
| `schema.sql` | Creates the warehouse tables. Every reset deletes and rebuilds them. |
| `catalog.py` | The invented cast: Red Clay Fulfillment with three brands and twelve products, customers, and a quiet second 3PL (Harbor Point Logistics) for the tenant walls. Data only. |
| `db.py` | `connect()` opens a connection; `reset_warehouse()` rebuilds the tables and loads the catalog. |
| `matching.py` | `find_shortages()` compares what the ASN promised with what was counted. No database, so it is easy to test. |
| `simulator.py` | The engine. `step()` is one simulated hour. |
| `status.py` | Read-only summary per brand. Built by the software factory. |
| `store.py` | The website's reads of warehouse data (brands, stock, the console's exceptions queue, the brand portal's orders and invoices), for `src/dockhand/api/`. Nothing here writes. |
| `__main__.py` | The command line: `--reset --seed --steps --delay --shortage-rate --status`. |

Everything else:

| File | What it does |
|---|---|
| `src/dockhand/api/` | The FastAPI app: `/health`, sign-in and sign-out, `/api/me`, brands, stock and exceptions, and the console's queue and approvals (`console.py`) audit trail, dashboard and briefings (`insights.py`), the brand portal's stock, orders, invoices and questions (`portal.py`), tenant admin's users, agent settings and change log (`admin.py`), access tokens and connected apps for the MCP server (`tokens.py`), OAuth's Allow page (`oauth.py`), pretend billing (`subscription.py`), the public demo request form (`demo_requests.py`), and the public price plans for the website (`plans.py`). The endpoints hold no SQL: they call the store modules (`warehouse/store.py`, `runs/store.py`, `approvals/store.py`, `briefing/store.py`, `messages/store.py`, `sales/store.py`, `accounts/store.py`) on a connection scoped to the signed-in user, and turn the rows into answers; exceptions, approvals, orders and invoices are put together by the shared service layer (`src/dockhand/services/`). `/mcp` is the MCP server (below) |
| `src/dockhand/services/` | The service layer (decision 0030): turns store rows into the answers both the REST API and the MCP server give (`exceptions.py`, `orders.py`, `invoices.py`), so a person sees the same thing through either door |
| `src/dockhand/mcp/` | The MCP server (decision 0030, `docs/product/mcp-server.md`): six read-only tools for AI assistants such as Claude Code (`server.py`), the `/mcp` address that checks the key (personal access token or OAuth), `Origin` and `Host` before the MCP library runs a tool (`endpoint.py`), and OAuth's standard addresses (`oauth.py`, decision 0031). Tokens and the call log are in `accounts/tokens.py`, OAuth connections and keys in `accounts/oauth.py` |
| `src/dockhand/accounts/` | Users, roles (`roles.py`, including who may decide which held tool), argon2id passwords and sessions, and tenant admin (`admin.py`: adding and changing users, the change log; `agent_settings.py`: the agents' actions, approval limit and AI budget), in the `accounts` schema |
| `src/dockhand/tenancy.sql` | The function every tenant wall calls, and the web's database users, in a schema no reset drops |
| `src/dockhand/sales/` | Dockhand's own business with 3PLs, in the `sales` schema: demo requests and setting up a 3PL from one (`python -m dockhand.sales`), the price plans, and pretend billing (`billing.py`; see [product/demo-requests-and-billing.md](product/demo-requests-and-billing.md)) |
| `src/dockhand/worker/` | Carries out what people ask for in the console and the portal: runs approved calls, carries on paused runs, writes requested briefings, routes portal questions |
| `web/` | The public website (`app/(site)/`, see [product/marketing-website.md](product/marketing-website.md)), the operations console (with the Admin page), the brand portal (`app/portal/`) and `/change-password`: Next.js with Tailwind CSS (see [product/operations-console.md](product/operations-console.md) and [product/brand-portal.md](product/brand-portal.md) and [product/tenant-admin.md](product/tenant-admin.md)) |
| `src/dockhand/harness/` | The agent harness, one file per component: `loop.py`, `model_client.py`, `tools.py`, `context.py`, `budgets.py`, `errors.py`, `permissions.py`, `events.py`, `state.py` (with `conversation.py`, `embeddings.py`, and `faults.py` for the demo). See [harness/](harness/README.md) |
| `src/dockhand/evals/` | Evals: scenario files (situation plus answer key), loading them into the `dockhand_eval` database, scoring the agent's structured findings, and the report (see [evals.md](evals.md)) |
| `policies/` | The permission policy: every tool's tier and the reason for it, checked by the harness before each tool call (see [harness/07-hooks-and-permissions.md](harness/07-hooks-and-permissions.md)) |
| `src/dockhand/runs/` | Dockhand's own `dockhand` schema: each 3PL's AI budget and the append-only ledger of agent runs, written by the `dockhand_recorder` user (see [harness/05-stop-conditions-and-budgets.md](harness/05-stop-conditions-and-budgets.md)); `store.py` holds the website's reads of runs: the audit trail and the dashboard's figures |
| `src/dockhand/knowledge/` | The knowledge base: the 3PL's procedures and brand rules as embedded chunks in their own `knowledge` schema, the demo documents, and the loader (see [harness/04-context-manager.md](harness/04-context-manager.md)) |
| `src/dockhand/tools/warehouse.py` | The receiving agent's read-only tools: `get_asn`, `get_receipt`, `get_brand_rules` |
| `src/dockhand/tools/inventory.py` | The inventory agent's read-only tools: `get_count_history`, `get_inventory` |
| `src/dockhand/tools/fulfillment.py` | The fulfillment agent's read-only tools: `get_order`, `find_alternate_stock` |
| `src/dockhand/tools/billing.py`, `src/dockhand/warehouse/billing.py` | The billing agent's tools: `get_invoice`, `get_rate_card`, `get_activity_log` (read) and `draft_credit` (act with approval); and pricing a brand's week, shared by the simulator, the credit tool and the evals (see [agents/billing.md](agents/billing.md)) |
| `src/dockhand/tools/brand_support.py` | The brand support agent's own tools: `get_tracking` (read), `escalate` and `send_reply` (act, as `dockhand_actor`, on the run's message only; a reply always waits for a person) (see [agents/brand-support.md](agents/brand-support.md)) |
| `src/dockhand/tools/briefing.py`, `src/dockhand/briefing/` | The briefing agent's two read tools, `get_open_exceptions` and `get_metrics`, where code counts every figure across the whole 3PL; writing, saving (`dockhand.briefings`) and listing briefings, with `python -m dockhand.briefing` (see [agents/briefing.md](agents/briefing.md)) |
| `src/dockhand/tools/damage.py` | The damage agent's tools: `get_shipment` and `get_photos` (read), `record_damage` and `open_carrier_claim` (act, as `dockhand_actor`) (see [agents/damage.md](agents/damage.md)) |
| `src/dockhand/tools/actions.py` | The tools that change the warehouse, used by the inventory agent: `request_recount`, `create_adjustment`, written as the `dockhand_actor` user (see [harness/07-hooks-and-permissions.md](harness/07-hooks-and-permissions.md)) |
| `src/dockhand/events/` | Saving the event stream to `dockhand.run_events` and reading it back: `python -m dockhand.events trace RUN_ID` and `costs` (see [harness/08-event-stream.md](harness/08-event-stream.md)) |
| `src/dockhand/runs/checkpoints.py`, `src/dockhand/agents/resume.py` | Saved run state, one row per step, and carrying a run on after a person's decision or a crash (see [harness/09-state-and-persistence.md](harness/09-state-and-persistence.md)) |
| `src/dockhand/agents/supervisor.py`, `src/dockhand/tools/routing.py`, `src/dockhand/messages/` | The supervisor, its routing tools, and routing a message from the supervisor's run to the specialist's (or to brand support), with `python -m dockhand.messages` to list and route messages. `messages/schema.sql` holds Dockhand's records about messages: routes, hand-offs, escalations and the brand outbox (`python -m dockhand.messages --reset`) (see [harness/10-sub-agents.md](harness/10-sub-agents.md) and [agents/supervisor.md](agents/supervisor.md)) |
| `src/dockhand/agents/registry.py` | The specialists by name and by the exception type each handles, shared by routing and resume, plus `ALL_AGENTS` (with brand support) for resume |
| `src/dockhand/approvals/` | Each 3PL's action settings (actions switched on, dollar limits) and the append-only approval queue, with `python -m dockhand.approvals` to list, approve and reject held calls |
| `src/dockhand/agents/common.py` | What every agent shares: loading its exception, setting the scope, binding tools and knowledge, the budget, recording the run, the command line. `run_exception_agent` works an exception; `run_message_agent` works a brand's message (brand support); `run_warehouse_agent` works on a whole 3PL (the briefing) |
| `src/dockhand/agents/prompts/`, `src/dockhand/agents/prompt_files.py` | Each agent's instructions, one Markdown prompt file per agent, loaded when the program starts (see [agents/prompt-files.md](agents/prompt-files.md), decision 0029) |
| `src/dockhand/agents/receiving.py` | The receiving agent: tool names, task, and its prompt file loaded as its instructions (see [agents/receiving.md](agents/receiving.md)) |
| `src/dockhand/agents/inventory.py` | The inventory agent, for cycle counts that don't match (see [agents/inventory.md](agents/inventory.md)) |
| `src/dockhand/agents/fulfillment.py` | The fulfillment agent, for short picks (see [agents/fulfillment.md](agents/fulfillment.md)) |
| `src/dockhand/agents/billing.py` | The billing agent, for disputed invoice lines (see [agents/billing.md](agents/billing.md)) |
| `src/dockhand/agents/brand_support.py` | The brand support agent, for a brand's question about no open exception (see [agents/brand-support.md](agents/brand-support.md)) |
| `src/dockhand/agents/briefing.py` | The operations briefing agent, a daily summary for the operations team (see [agents/briefing.md](agents/briefing.md)) |
| `src/dockhand/agents/damage.py` | The damage and claims agent, for damaged goods at the dock or after delivery (see [agents/damage.md](agents/damage.md)) |
| `tests/conftest.py` | Gives each database test a freshly reset `dockhand_test` database, so tests never touch working data |
| `tests/test_*.py` | Shortage math, simulator, status counts, health check, and each harness component, the knowledge base and the receiving agent |
| `pyproject.toml` | Dependencies and the Ruff rule list, including the security rules |
| `docker-compose.yml` | Starts PostgreSQL for local development (see [Docker](#docker-what-it-is-and-what-we-use-it-for)) |
| `.github/workflows/ci.yml` | The checks every pull request must pass |
| `.github/workflows/build-from-spec.yml` | The software factory |
| `.github/ISSUE_TEMPLATE/spec.yml` | The form for writing a spec |
| `AGENTS.md` | Rules for every agent and person; `CLAUDE.md` only imports it |

### The data

The central idea is "promised versus counted". An **ASN** (advance ship notice) is the supplier saying what is on the truck. A **receipt** is what the warehouse actually counted. When they differ, the warehouse system records an **exception**, which is the to-do list agents will work from. The full data model is in [product/warehouse-simulator.md](product/warehouse-simulator.md).

```mermaid
flowchart LR
    threepl["threepls<br/>the 3PL"] --> brands["brands<br/>shortage tolerance,<br/>handling rules"] --> products["products<br/>cost in cents"] --> inventory["inventory<br/>units on the shelf"]
    asn["asns + asn_lines<br/>'we are sending 120'"] -- "counted as" --> receipt["receipts + receipt_lines<br/>'we counted 114'"]
    receipt -- "if short" --> exc["exceptions<br/>receiving_shortage,<br/>cycle_count_discrepancy,<br/>short_pick, damage<br/>or billing_dispute, open"]
    counts["cycle_counts<br/>'shelf A-01-02: expected 240, counted 228'"] -- "if short" --> exc
    inventory -- "counted as" --> counts
    receipt -- "adds units" --> inventory
    orders["orders + order_lines"] -- "shipping removes units" --> inventory
    orders -- "picker finds a shelf short" --> exc
    msgs["messages<br/>'shelf A-01-03 still looks light'"] -. "may be about" .-> exc
    dmg["damage_reports + damage_photos"] -- "raises" --> exc
    receipt -- "damaged units" --> dmg
    orders -- "customer reports damage" --> dmg
    dmg -. "agent acts" .-> acted["damaged_goods, carrier_claims"]
    week["receipts, shipped orders,<br/>storage_snapshots, rate_cards"] -- "priced weekly" --> inv["invoices + invoice_lines"]
    inv -- "brand disputes a line" --> exc
    inv -. "agent acts" .-> credits["credits"]
```

- **Every row says whose it is.** Rows carry `threepl_id`, and brand-owned rows carry `brand_id`, so row-level security (the database itself hiding other tenants' rows) was added in Phase 5 without reshaping tables (decision 0019).
- **Messages are free text.** Notes from floor staff and emails from brands, in plain words that never quote an exception number. The supervisor routes them (see [harness/10-sub-agents.md](harness/10-sub-agents.md)). A brand's message always carries its brand. A brand's question about no open exception goes to the brand support agent, whose approved replies are kept in `dockhand.brand_replies`, the brand's outbox.
- **Money is whole cents.** $6.50 is stored as `650`, because whole numbers are exact and decimal fractions in floating point are not.
- **Its own schema.** The tables live in a schema (a named group of tables inside the database) called `warehouse`, because they stand in for the customer's system and are kept apart from Dockhand's own tables.
- **The database guards itself.** `CHECK` rules refuse impossible data, such as negative stock or an unknown status, even if the code has a bug.

### One simulated hour

`step()` advances the clock one hour and always does the same things in the same order. `--steps 72` calls it 72 times.

```mermaid
flowchart TD
    start(["step(): one simulated hour"]) --> t1["Step 1: Unload trucks that are due<br/>count, record a receipt, shelve the goods"]
    t1 --> check{"find_shortages():<br/>fewer than promised?"}
    check -- yes --> exc["Record a receiving_shortage exception"]
    check -- no --> t2
    exc --> t2["Step 2: Ship open orders that have enough stock<br/>3% of the time the picker finds a shelf short:<br/>hold the order, record a short_pick exception"]
    t2 --> t3["Step 3: Maybe a new ASN: 40% chance,<br/>arrives in 1 to 6 hours"]
    t3 --> t4["Step 4: Zero to three new customer orders"]
    t4 --> t5["Step 5: Maybe count a shelf: 30% chance,<br/>15% of counts don't match"]
    t5 --> t6["Step 6: Carry out recounts<br/>the inventory agent requested"]
    t6 --> t7["Step 7: Maybe a message: 15% chance,<br/>from floor staff or a brand"]
    t7 --> clock["Move the clock forward one hour"]
    clock --> done(["Commit: the whole hour is saved at once"])
```

- **All or nothing.** The hour runs in one transaction (a group of database changes saved together or not at all). A crash halfway through leaves no half-received truck.
- **Same seed, same warehouse.** All randomness comes from one generator started from a seed, and every query sorts its results, so `--seed 42` produces the same history every time. Tests depend on this, and evals will too.

### A shortage, start to finish

An illustration using a real catalog price. Document numbers are examples.

```mermaid
sequenceDiagram
    participant Sim as simulator.py
    participant Match as matching.py
    participant DB as PostgreSQL
    Note over Sim: Hour 3
    Sim->>DB: ASN-000007 for Kettle Ridge: KRC-HOUSE-12, 10 cases x 12 = 120, in_transit
    Note over Sim: Hour 7: the truck is due
    Sim->>Sim: _count_truck(): this truck is 5% short, 114 counted
    Sim->>DB: Receipt RCV-000007: 114. Inventory +114. ASN received
    Sim->>Match: find_shortages({KRC-HOUSE-12: 120}, {KRC-HOUSE-12: 114})
    Match-->>Sim: short 6 units, 6 x 650 = 3900 cents
    Sim->>DB: Exception EXC-000003, receiving_shortage, open
    Note over DB: The receiving agent picks it up from here
```

The simulator only records the shortage. It never looks at the brand's tolerance. Deciding what to do is the agent's job: 6 of 120 is 5%, above Kettle Ridge's 2%, so the brand must be told. The receiving agent reads the exception, calls `get_asn`, `get_receipt` and `get_brand_rules`, and proposes a resolution.

### Safety nets

Every change, written by a person or by Claude, passes the same gates. None depends on anyone remembering to run something. Details are in [security.md](security.md) and [software-factory.md](software-factory.md).

```mermaid
flowchart LR
    change["A change<br/>from you or Claude"] --> lint["Ruff lint<br/>bugs + security rules"] --> fmt["Ruff format<br/>one code style"] --> tests["pytest<br/>real PostgreSQL"] --> merge["Merge to main<br/>PR only, green only"]
```

| Safety net | What it catches |
|---|---|
| Parameterized SQL | SQL injection: values always travel separately as `%s` parameters, never pasted into the SQL text |
| Ruff rule S608 | Fails CI if anyone builds SQL from strings |
| Other Ruff `S` rules | Hard-coded passwords, unsafe functions, weak randomness; any exception needs a written reason |
| Database `CHECK` rules | Impossible data such as negative stock |
| Separate test database | Tests wiping working data |
| Branch protection | Direct pushes, force pushes, or merging with failing checks, for the owner too |
| Factory guards | Only the owner's label starts a build; Claude may run only listed commands; turn and time caps; issue text is treated as data |

## Docker: what it is and what we use it for

Docker runs a program inside a **container**: a sealed box that holds the program and everything it needs, isolated from the rest of the machine. The recipe for a container is an **image**, a downloadable, versioned package. Here the image is `pgvector/pgvector:pg17`: PostgreSQL 17 with the pgvector extension, which Phase 2 uses for search over procedures and brand rules.

We use Docker for one thing so far: **running PostgreSQL**, in two places.

```mermaid
flowchart TB
    image[["Image: pgvector/pgvector:pg17<br/>downloaded from Docker Hub"]]
    subgraph laptop["Your computer: docker compose up -d"]
        c1["Container: PostgreSQL<br/>stays running"]
        vol[("Volume dockhand-db<br/>data survives restarts")]
        app1["Simulator and tests<br/>connect to localhost:5433"]
        c1 --- vol
        app1 --> c1
    end
    subgraph runner["GitHub Actions runner: one per CI run"]
        c2["Container: PostgreSQL<br/>thrown away after the run"]
        app2["pytest<br/>connects to localhost:5432"]
        app2 --> c2
    end
    image --> c1
    image --> c2
```

| | On your computer | In CI and the software factory |
|---|---|---|
| Started by | `docker compose up -d`, reading `docker-compose.yml` | The `services:` block in `ci.yml` and `build-from-spec.yml` |
| Lifetime | Keeps running until stopped | Created at the start of each run, deleted at the end |
| Data | Kept in the `dockhand-db` volume | Starts empty every time |
| Port | 5433, because a natively installed PostgreSQL already uses 5432 | 5432 |

The Python code itself is not in a container. It runs directly with `uv` on your computer and on the GitHub runner, and only the database is containerized. The hosted live demo runs on Vercel without containers: the FastAPI app as a Python function, the website as a Next.js app, and the database on Neon (decision 0026, [product/live-demo.md](product/live-demo.md)).

Why it matters:

- **Same database everywhere.** Your computer, CI, and the factory all run the exact same PostgreSQL version from the same image, so a test that passes locally behaves the same in CI.
- **Clean slate in CI.** Every CI run gets a brand-new database, so no leftover data can hide a bug.
- **Nothing installed by hand.** A new contributor runs one command instead of installing and configuring PostgreSQL.

## Design decisions and tradeoffs

- **A simulator instead of a real warehouse system.** It makes the demo self-contained and the data repeatable. The cost is that real systems are messier; a real connector comes later with a design-partner 3PL.
- **Plain SQL with psycopg, no ORM.** Every query is visible and explainable. See [decision 0002](decisions/0002-warehouse-database-access.md).
- **Only the database in Docker.** The hosted demo runs on Vercel, which runs the Python and Next.js code directly, so containerizing the app would add a build step that buys nothing.
- **The web server never acts.** The API reads and records decisions; the worker carries them out. A bug in a web page can't change the warehouse or spend AI budget.
- **Two front doors, one service layer.** The website and the MCP server give the same answers because they call the same code, as the same person, behind the same row-level security. The MCP server never uses the agents' tools.
- **The shortage decision is left to the agent.** The simulator records facts; judgment, such as tolerance and what to tell the brand, is what Phase 1 demonstrates.

## In short

Dockhand is a simulated warehouse, eight AI agents on a hand-built harness, and the website and MCP server people use to watch and steer them. The simulator makes exceptions; the worker hands them to the agents, which investigate, act within the 3PL's limits and pause for a person above them. People approve in the console; brands ask questions in the portal; a person's own AI assistant can read the same data through `/mcp`. Everything sits in PostgreSQL behind tenant walls, the hosted demo is a read-only snapshot on Vercel and Neon, and every change must pass lint, security rules and tests before it reaches `main`.

## Check yourself

<details><summary>Why does the simulator take a seed?</summary>
So the same seed always produces the same warehouse history. Tests can expect exact results, and evals can compare two agent versions on identical problems.
</details>

<details><summary>What happens if the simulator crashes halfway through an hour?</summary>
Nothing from that hour is saved. <code>step()</code> runs in one transaction, so the database rolls back to the end of the previous hour.
</details>

<details><summary>Does the simulator decide whether to tell the brand about a shortage?</summary>
No. It records the shortage and its dollar value. Comparing that with the brand's tolerance is the receiving agent's job.
</details>

<details><summary>Why is <code>find_shortages</code> in its own file with no database code?</summary>
A pure function (same input, same output, no side effects) is easy to test and explain. Its tests run without PostgreSQL.
</details>

<details><summary>How is the database protected from SQL injection?</summary>
Every value is passed as a separate <code>%s</code> parameter, which the database treats strictly as data. Ruff rule S608 fails CI if anyone builds SQL from strings.
</details>

<details><summary>Why do tables carry threepl_id and brand_id when there is only one 3PL?</summary>
So multi-tenancy is cheap later: row-level security can filter on those columns without reshaping any table.
</details>

<details><summary>Does CI use the PostgreSQL running on your computer?</summary>
No. GitHub starts its own throwaway PostgreSQL container from the same image for every run.
</details>

<details><summary>Could anyone on the internet make the factory build code by opening an issue?</summary>
No. It runs only when the owner adds the <code>ready-to-build</code> label, and the result is still a pull request that must pass CI.
</details>
