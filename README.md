# Dockhand

AI agents that resolve warehouse exceptions for third-party logistics providers (3PLs), with people approving the important decisions.

A 3PL's warehouse system handles routine orders and inventory, but the exceptions fall to people: a receipt that doesn't match its advance ship notice, a short pick, damaged goods, a billing dispute. Dockhand's agents investigate each exception, propose a resolution, act within limits the 3PL sets, pause for approval above those limits, and record every step in an audit trail.

The agents run on an **agent harness built from scratch in Python**, with no agent framework, so that every part of it (the loop, tools, context, budgets, permissions, audit trail, saved runs and sub-agents) is visible and explainable.

> **Status:** Phases 0 and 1 are done: the simulated warehouse, and a working receiving agent on the hand-built harness (agent loop, model client, tool system). Phase 2 is done: the context manager (retrieval over procedures and brand rules), run budgets (turn, token, dollar and time limits, and a monthly AI budget per 3PL), error handling (retries, safe error messages, and a handoff instead of a crash), the first evals (scenarios with known answers, scored by code), and two more agents, for cycle counts that don't match and for short picks. Phase 3 is done: a policy file gives every tool a permission tier, and the harness checks every tool call against it before it runs. The inventory agent is the first to act: it corrects small stock differences on its own, and a large correction waits for a person's approval. Every step of every run is recorded in an append-only event stream, read back as a trace of one run or a monthly cost report by agent. Phase 4 is done: a run saves its state after every step, so a held correction pauses the run, and a person's approval or rejection carries it on to a final answer; a crashed run can be carried on too. A supervisor agent reads free-text messages from floor staff and brands and hands each one to the right specialist for the open exception it is about, or to a person; code checks every hand-off. A damage and claims agent works out whether the carrier or the warehouse damaged goods, takes damaged units out of stock, and asks for a carrier claim, which always waits for a person. A billing agent checks a disputed invoice line against the brand's contract and the warehouse's records, and asks for a credit, worked out by code and always approved by a person. A brand support agent answers brands' questions about orders, stock and invoices from their own records, with a reply a person approves before it reaches the brand's outbox; refunds and disputes go to a person. An operations briefing agent writes a short daily summary for the operations team (what needs a person first, late orders, which agents to watch, the AI budget) from figures counted by code. All data is invented.

**Live demo:** https://dockhand-nu.vercel.app/demo (read-only, invented data; see `docs/product/live-demo.md`).

## How it fits together

```mermaid
flowchart LR
    WMS["Simulated warehouse system<br/>(orders, receipts, exceptions)"] --> Q["Exceptions"]
    Q --> H["Agent harness<br/>loop · tools · context · budgets<br/>hooks · event stream · saved runs"]
    H <--> M["Model provider<br/>(Claude)"]
    H --> T["Warehouse tools<br/>get_asn, get_receipt, ..."]
    T --> WMS
    H --> P{"Permission tier"}
    P -- "read / within limits" --> T
    P -- "needs approval" --> A["Person approves<br/>in the console"]
    A --> T
    H --> E["Event stream<br/>audit trail · traces · cost"]
```

## Running it locally

You need [uv](https://docs.astral.sh/uv/) (it installs the right Python for you) and Docker.

```bash
uv sync
```

Start PostgreSQL in Docker. It listens on port 5433, so it does not clash with a PostgreSQL installed directly on your machine:

```bash
docker compose up -d
```

```bash
uv run pytest
```

Run the simulated warehouse for 24 simulated hours (see [docs/product/warehouse-simulator.md](docs/product/warehouse-simulator.md)):

```bash
uv run python -m dockhand.warehouse --reset --seed 42 --steps 24
uv run python -m dockhand.warehouse --status    # per-brand summary of open work, runs nothing
```

Load the knowledge base and run the receiving agent on a shortage (uses Claude Code signed in with a Claude subscription; see [docs/agents/receiving.md](docs/agents/receiving.md)):

```bash
uv run python -m dockhand.knowledge --reset
uv run python -m dockhand.runs --reset          # run ledger, demo AI budget ($5 a month), message and briefing tables
uv run python -m dockhand.approvals --reset     # demo action settings ($200 limit), empty approval queue
uv run python -m dockhand.agents.receiving
uv run python -m dockhand.agents.inventory      # a shelf count that doesn't match (docs/agents/inventory.md)
uv run python -m dockhand.agents.fulfillment    # an order the picker couldn't fill (docs/agents/fulfillment.md)
uv run python -m dockhand.agents.damage         # damaged goods at the dock or after delivery (docs/agents/damage.md)
uv run python -m dockhand.agents.billing        # a brand disputing a line of its weekly invoice (docs/agents/billing.md)
uv run python -m dockhand.messages              # messages from staff and brands, and where each went
uv run python -m dockhand.messages route        # the supervisor routes the oldest unrouted message
                                                # (a brand's question goes to brand support: docs/agents/brand-support.md)
uv run python -m dockhand.briefing              # today's operations briefing, saved (docs/agents/briefing.md)
uv run python -m dockhand.runs                  # this month's AI spending and recent runs
uv run python -m dockhand.approvals             # actions waiting for a person; approve or reject them (the run carries on)
uv run python -m dockhand.runs resume R-...     # carry on a run that crashed (runs lists unfinished runs)
uv run python -m dockhand.events                # recent runs; then: events trace R-... (every step of one run)
uv run python -m dockhand.events costs          # this month's cost, tokens and override rate by agent
uv run python -m dockhand.evals receiving       # score the agent on 8 known scenarios (about $1)
uv run python -m dockhand.evals inventory       # 7 inventory scenarios
uv run python -m dockhand.evals fulfillment     # 7 fulfillment scenarios
uv run python -m dockhand.evals supervisor      # 7 routing scenarios (about $0.20)
uv run python -m dockhand.evals damage          # 7 damage scenarios (about $1)
uv run python -m dockhand.evals billing         # 7 billing scenarios (about $1.15)
```

The web API (Phase 5) needs `.env`: copy `.env.example` and choose a `DEMO_USER_PASSWORD` (12+ characters).

```bash
uv run --env-file .env python -m dockhand.accounts --reset   # demo users for both demo 3PLs
uv run --env-file .env uvicorn dockhand.api.main:app --reload
```

The operations console (Phase 5) runs as three programs:

```bash
uv run --env-file .env uvicorn dockhand.api.main:app --reload   # the API, port 8000
uv run --env-file .env python -m dockhand.worker                # carries out decisions, briefings and portal questions
cd web && npm install && npm run dev                            # http://localhost:3000
```

Sign in as `supervisor@redclay.example` (or another demo user, `docs/product/accounts-and-tenancy.md`) with `DEMO_USER_PASSWORD`. See `docs/product/operations-console.md`. Brand users (for example `kettle-ridge@brands.example`) get the brand portal instead (`docs/product/brand-portal.md`). Admins (`admin@redclay.example`) also have the Admin page, for users, roles and the agents' settings (`docs/product/tenant-admin.md`), and a Billing page (pretend billing). The public website starts at `/` (`docs/product/marketing-website.md`). Visitors can request a demo at `/request-demo`; read requests and set up a 3PL with `python -m dockhand.sales` (`docs/product/demo-requests-and-billing.md`).

## Repository layout

| Path | What it holds |
|---|---|
| `src/dockhand/harness/` | The agent harness, one component at a time |
| `src/dockhand/agents/` | The eight agents: instructions, tools and permissions on the shared harness |
| `src/dockhand/tools/` | Warehouse functions the agents call as tools |
| `src/dockhand/runs/` | Each 3PL's AI budget and the ledger of every agent run's cost |
| `src/dockhand/knowledge/` | The knowledge base: procedures and brand rules, searched by meaning |
| `src/dockhand/warehouse/` | The simulated warehouse system and data generator |
| `src/dockhand/accounts/` | Users, roles, passwords and sessions for the web app |
| `src/dockhand/api/` | The FastAPI backend: sign-in, and data behind the tenant walls |
| `src/dockhand/worker/` | Carries out decisions and briefing requests made in the console |
| `web/` | The Next.js frontend: the operations console and the brand portal (Phase 5) |
| `tests/` | Tests, run in CI on every push |
| `docs/` | How everything works; start at `docs/README.md` |

## Build plan

| Phase | What gets built |
|---|---|
| 0. Foundation | Repo, docs, CI, simulated warehouse |
| 1. Working agent | Agent loop, model client, tool system; the receiving agent |
| 2. Robust agent | Context and retrieval, budgets, error handling, first evals |
| 3. Governance and observability | Permission tiers and approvals, audit trail, traces, cost |
| 4. Multi-agent | Saved runs that pause and resume, supervisor routing, all eight agents |
| 5. SaaS product | Tenancy, operations console, brand portal, tenant admin, demo requests and pretend billing, website, public demo |
| 6. Platform extras | Model routing, evals that gate releases, MCP server, software factory |

The full product brief is in [docs/product/product-brief.md](docs/product/product-brief.md). Instructions for coding agents working in this repository are in [AGENTS.md](AGENTS.md).
