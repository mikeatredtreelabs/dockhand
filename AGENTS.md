# Dockhand: Project Handoff

This file is the single source of truth for every agent (and person) working on Dockhand. `CLAUDE.md` only imports it, so Claude Code and Codex read the same rules. The full product brief is in `docs/product/product-brief.md`.

## What we are building

Dockhand is a multi-tenant SaaS platform that gives third-party logistics providers (3PLs) a team of AI agents to resolve warehouse exceptions, with people approving the important decisions. It connects to the warehouse management system a 3PL already runs instead of replacing it.

A 3PL stores and ships products for many brands. Its warehouse system handles routine inventory and orders, but exceptions fall to people: a receipt that does not match its advance ship notice (ASN), a short pick, damaged goods, a billing dispute, or a brand asking where its order is. Today that work runs on email, phone, and spreadsheets. Dockhand's agents investigate each exception, propose a resolution, act within limits the 3PL sets, pause for approval above those limits, and record every step in an audit trail.

The finished product has a public marketing website, demo requests (no self-service sign-up, decision 0024), a 3PL operations console, a brand portal, and a live demo driven by a simulated warehouse.

## About this project and how to work on it

Dockhand is built in the open by Mike Sagneri (Red Tree Labs). The agent harness is hand-built so that every part is visible and explainable. Teach as you build: explain what each piece does and why, before or while writing it.

**Owner's private notes:** if a `private/` folder exists in the working folder, read `private/AGENTS.private.md` before starting; it adds to this file. `private/` is a separate private repository and is ignored by this one. Never copy its contents, or mention them, in this repository: not in code, docs, commit messages, or pull request and issue text.

## Target customer

Small and mid-sized independent 3PLs serving many brands from one or a few warehouses, without IT staff to build their own automation.

- Buyer: owner, COO, or VP of Operations. Wants lower labor cost per exception, faster answers for brands, and proof the AI is controlled.
- Users: warehouse supervisors and inventory leads (exceptions queue, approvals); account managers and billing staff (brand questions, invoice disputes).
- Secondary users: brands that store goods with the 3PL, through a self-service portal.

Pricing model: subscription per warehouse, tiered by monthly volume. Brands never pay Dockhand directly.

## Tenancy model

Two levels. Each 3PL is a tenant with its own users, settings, approval limits, knowledge base, and AI budget. Each brand inside a 3PL is a sub-tenant whose users see only that brand's inventory, orders, and invoices. No agent working for one 3PL can reach another 3PL's data, and no brand can see another brand's data. This isolation is enforced by the harness and data layer, never by prompt instructions.

## Core features

| Feature | What it does | Surface |
|---|---|---|
| Exceptions queue | Every open exception, the agent working it, status, proposed resolution | Operations console |
| Approvals | Actions waiting for a person, with reasoning and evidence; approve or reject from desktop or phone | Operations console |
| Audit trail | Every agent step, tool call, approval, instructions version, and model used | Operations console |
| Operations dashboards | AI cost by tenant and agent, resolution time, exception volume, human override rate | Operations console |
| Knowledge base | The 3PL's procedures and each brand's handling rules and contract terms, searched by agents (RAG) | Operations console |
| Tenant administration | Users, roles, approval limits, enabled agent actions, monthly AI budget | Operations console |
| Brand portal | Each brand's inventory, orders, invoices, and a chat with the brand support agent | Brand portal |
| Warehouse connector | Standard interface to the 3PL's warehouse system; the demo uses a simulated warehouse system | Platform |
| Warehouse simulator | Generates realistic orders, receipts, shortages, and damage so the demo always has live activity | Platform |
| MCP server | Exposes Dockhand's tools to a 3PL's own AI applications under the same permissions | Platform |
| Demo requests and billing | Visitors request a demo; the owner sets up each 3PL from the command line; pretend billing shows the subscription, no payment (decision 0024) | Website and platform |
| Marketing website | Product, pricing, security model, link to the live demo | Website |

## Agents

Eight agents run on one shared harness. They differ only in instructions, tools, and permissions. Tool names are placeholders to implement. Two small checker agents with no tools also run on it (decision 0039, `docs/agents/checkers.md`): the message screen reads brands' messages before the supervisor, and the reply checker reads brand support's drafts before a person does.

| Agent | Handles | Main tools | Needs approval for |
|---|---|---|---|
| Supervisor | Classifies each new exception and routes it to a specialist | `classify_exception`, `assign_agent` | Nothing; takes no warehouse action |
| Receiving | Receipts that do not match the ASN, missing paperwork, unexpected items | `get_asn`, `get_receipt`, `get_brand_rules`, `adjust_expected_qty`, `notify_brand` | Adjustments above the dollar limit; any message to a brand |
| Inventory | Cycle count discrepancies, location errors, low-stock warnings | `get_inventory`, `get_count_history`, `create_adjustment`, `request_recount` | Write-offs and adjustments above the limit |
| Fulfillment | Short picks, orders at risk of missing ship date, address problems | `get_order`, `find_alternate_stock`, `reallocate_order`, `hold_order` | Splitting or cancelling an order; substitutions |
| Damage and claims | Damaged goods at receiving or reported by customers | `get_shipment`, `get_photos`, `open_carrier_claim`, `record_damage` | Filing a carrier claim; disposing of goods |
| Billing | Explains charges, checks them against the brand's contract, drafts dispute responses | `get_invoice`, `get_rate_card`, `get_activity_log`, `draft_credit` | Any credit or refund |
| Brand support | Answers brands' questions in the portal and by email | `get_inventory`, `get_order`, `get_tracking`, `get_invoice`, `escalate`, `send_reply` | Every reply (decision 0015); refunds and disputes go to a person |
| Operations briefing | Daily summary of open exceptions, risks, agent performance | `get_open_exceptions`, `get_metrics` | Nothing; read only |

## Governance model

Every tool is assigned a permission tier, enforced by the harness before the tool runs. Each 3PL sets its own limits and enabled actions.

| Tier | Rule | Examples |
|---|---|---|
| Read | Always allowed, within the run's tenant and brand | Look up an order, inventory, brand rules |
| Act within limits | Runs automatically under the configured limit, and is logged | Small inventory adjustment; request a recount |
| Act with approval | Pauses the run until an authorized person approves or rejects | Large write-off, credit, carrier claim, any message to a brand |
| Forbidden | Never available to any agent | Deleting records, changing permissions, cross-tenant access |

Also: every run records instructions version, model, tools called, and approvals. Each run has a turn and cost limit; each 3PL has a monthly AI budget. When a limit is hit, the run stops and hands off to a person with a summary.

The harness is where governance is enforced; the policies themselves belong to the business (each 3PL). Keep that separation visible in the code.

## The harness: ten components

The harness is built from scratch (no agent framework for the core loop). Governance, observability, and multi-agent orchestration plug into it at specific points: hooks, the event stream, and sub-agents. Evals are just running the harness against test cases and scoring the results. Harness code lives in `src/dockhand/harness/`.

| # | Component | What it does | Where it shows up in Dockhand |
|---|---|---|---|
| 1 | Agent loop | Calls the model, runs requested tools, repeats until done | Every exception becomes a run |
| 2 | Model client | Provider API calls, streaming, retries, one interface across providers | Routine work to fast models, judgment calls to strong ones; cost by tenant |
| 3 | Tool system | Registry with name, description, input schema; validates, runs, formats results | Warehouse functions as tools; later exposed through MCP |
| 4 | Context manager | Builds the system prompt, keeps context under the token limit, trims or summarizes | Pulls only the relevant procedures and brand rules (RAG) |
| 5 | Stop conditions and budgets | Final answer, max turns, token or dollar limit, timeout | Per-exception caps and per-tenant monthly budget |
| 6 | Error handling | Feeds tool failures back to the model, retries transient errors, handles malformed requests | Survives a slow or failing warehouse system |
| 7 | Hooks and permissions | Code before and after each tool call: allow, block, or pause for approval | The governance tiers above |
| 8 | Event stream | Record of every step: model call, tool call, result, tokens, time | Audit trail, traces, cost and override dashboards |
| 9 | State and persistence | Saves a run so it can pause and resume, or survive a crash | Approval given hours later from a phone resumes the run |
| 10 | Sub-agents | One agent hands a focused task to another with its own instructions, tools, context | Supervisor routes to specialists |

Basics: the model has no memory between calls, so the harness resends the conversation every time; the conversation must fit in the context window and longer conversations cost more; the model only suggests actions, and the harness decides whether to carry them out.

### Component notes

- **7. Hooks and permissions: drive it from a policy file.** Which tier each tool belongs to is not written into code. It lives in a policy file (for example `policies/default.yaml`) that assigns every tool one of the four tiers (`read`, `act_within_limits`, `act_with_approval`, `forbidden`), with a reason for each rule. Dollar limits and enabled actions come from the 3PL's settings, so the same policy works for every tenant with different numbers. The pre-tool hook loads the policy and checks every tool call before anything runs. A tool the policy does not mention is treated as forbidden, so a new tool cannot run until someone decides its tier. Every decision the hook makes (the tool, the rule matched, the outcome) is recorded in the event stream (component 8). Why: policies change without code changes, the governance is visible in the demo, and per-tenant policies in Phase 5 build on the same file.

### Known gaps to decide on

The Databricks article "What is an AI agent harness?" (https://www.databricks.com/blog/ai-harness) lists three things the ten components do not cover. Do not add them without asking me; each might fit an existing component or be left out with a stated reason.

- **Self-verification:** the harness checks the work before the run finishes, for example that a proposed adjustment matches the ASN and receipt (possibly an after-tool hook in component 7 or a stop check in component 5). A narrow form is built (decision 0011): `create_adjustment` only applies the difference the exception's latest count found, on its own shelf. Built for receiving and inventory (decision 0036, `docs/harness/self-verification.md`): plain code checks the final answer's findings against the exception record and the run's tool results; a mismatch gets one correction turn, then the run ends `check_failed` and the console flags it. Checks for other agents still need asking.
- **Memory across sessions:** recalling earlier runs, for example earlier exceptions for the same brand (components 4 and 9 cover memory within a run and saved runs). Built for receiving (decision 0037, `docs/harness/memory.md`): the `get_history` read tool returns the brand's earlier shortages from the same supplier in 90 days, as facts code writes from the warehouse's records (never model-written notes), walled to the run's 3PL and brand in SQL; the receiving procedure says two or more make a repeat issue. Memory for other agents still needs asking.
- **Sandbox:** an isolated place to run code the agent writes. Probably not needed while tools are fixed warehouse functions.

## Phased build plan

Each phase ends with something working that can be demoed and explained.

| Phase | What gets built | Demo at the end |
|---|---|---|
| 0. Foundation | Repo with docs conventions; CI with a basic spec-to-pull-request workflow; simulated warehouse system with a demo 3PL, invented brands, and a generator for orders, receipts, and exceptions | The warehouse runs on its own and produces exceptions |
| 1. Working agent | Components 1 to 3; receiving agent with `get_asn`, `get_receipt`, `get_brand_rules` | Agent investigates a receiving shortage and proposes a resolution |
| 2. Robust agent | Components 4 to 6; retrieval over procedures and brand rules; first eval scenarios; inventory and fulfillment agents | Agents follow brand rules, stay in budget, recover from tool failures |
| 3. Governance and observability | Components 7 and 8; permission tiers and approval limits; audit trail, traces, cost dashboard | A large write-off pauses for approval; every step traced and costed |
| 4. Multi-agent | Components 9 and 10; supervisor routing; damage, billing, brand support, briefing agents | Exception routed, worked, approved later from a phone, completed |
| 5. SaaS product | Two-level tenancy; operations console and brand portal; tenant admin; demo requests and pretend billing; marketing website; public demo deployment | A visitor requests a demo, explores the demo, asks the brand support agent a question |
| 6. Platform extras | Model routing; evals that block releases when quality drops; MCP server; complete software factory pipeline | Lower cost per exception, a bad change caught by evals, an outside AI tool querying Dockhand via MCP |

### Project 2: the harness in LangGraph

LangChain and LangGraph are widely used agent frameworks. After the ten components are built by hand, the same agents are rebuilt with LangGraph and the two are compared.

- **Order:** starts only after component 10 is finished. Building both at once would blur which ideas are mine and which come from the framework.
- **Same agents, same tools, same eval scenarios,** so the comparison is fair.
- **Separate code:** lives in its own package or repository and never changes the hand-built harness.
- **What each library is for:** LangChain provides building blocks (one interface across model providers, tool definitions, prompts, connectors). LangGraph provides agent control flow as a graph of steps with shared state, human-in-the-loop interrupts, checkpointing and subgraphs. LangSmith (optional) provides tracing and evaluation.
- **Check the current documentation before building.** These libraries change often; do not rely on remembered APIs.
- **One comparison doc per component** in `docs/comparison/`: the LangGraph equivalent, lines of code in each version, what the framework made easier, what it made harder or hid, what could not be controlled, and a Mermaid diagram.

Planned mapping, to be checked against the documentation:

| # | Component | LangChain / LangGraph equivalent |
|---|---|---|
| 1 | Agent loop | A graph with a model node, a tool node and a conditional edge (or the prebuilt agent) |
| 2 | Model client | LangChain chat model classes |
| 3 | Tool system | Tool definitions with schemas generated from function signatures |
| 4 | Context manager | Message trimming and summarization utilities |
| 5 | Stop conditions and budgets | Step limit (`recursion_limit`); dollar budgets still hand-written |
| 6 | Error handling | Retry settings plus own code |
| 7 | Hooks and permissions | `interrupt()` for human approval |
| 8 | Event stream | Streaming events and LangSmith tracing |
| 9 | State and persistence | Checkpointers |
| 10 | Sub-agents | Subgraphs or the supervisor pattern |

## Scope limits

- Dockhand is not a warehouse management system. It does not run receiving, picking, or shipping; it works alongside the system that does.
- The demo connects only to Dockhand's own simulated warehouse system. A real connector comes later, with a design-partner 3PL.
- All demo data (brands, products, customers) is invented.

## Decisions made

Recorded in `docs/decisions/0001-stack.md`, with the reasons.

| Area | Choice |
|---|---|
| Harness and backend | Python 3.12+, FastAPI, managed with `uv` |
| Frontend | Next.js + React in TypeScript, in `web/`, built in Phase 5 |
| Model provider | Anthropic Claude first, behind a provider-neutral model client; a second provider later to prove it |
| Database | PostgreSQL (row-level security for tenancy, pgvector for retrieval), run locally with Docker Compose |
| Database access | `psycopg` with plain SQL, no ORM; warehouse tables in their own `warehouse` schema (decision 0002) |
| Sign-in (Phase 5) | Built by us: email and password, argon2id via `argon2-cffi`, sessions in PostgreSQL; five roles (decision 0019) |
| Styling (Phase 5) | Tailwind CSS (decision 0019) |
| Charts (Phase 5) | Recharts, for the console's dashboards (decision 0020) |
| Model access (development) | Headless Claude Code (`claude -p`) on the owner's subscription; tests use a scripted fake model; the public demo will need an API key (decision 0003) |
| Model routing (Phase 6) | `policies/models.toml`: a catalog of pinned models with prices, tiers `fast` (Claude Haiku 5.5), `standard` (Claude Sonnet 5.5), `strong` (Claude Opus 5.5), and one route per agent; costs computed from the catalog (decision 0027) |
| MCP server (Phase 6) | The official MCP Python SDK (`mcp`, pinned to an exact version); Streamable HTTP at `/mcp` on the FastAPI app, personal access tokens and OAuth with Dockhand as its own authorization server (decisions 0030, 0031) |
| Embeddings (retrieval) | `fastembed` running `BAAI/bge-small-en-v1.5` locally (384 numbers per vector), stored in pgvector; tests use a fake embedder (decision 0004) |
| Tools | Ruff for linting and formatting, pytest for tests, GitHub Actions for CI |
| Hosting (Phase 5) | Vercel: two projects (website from `web/`, FastAPI from the root); database on Neon through the Vercel Marketplace (decision 0026) |
| Where the work happens | Mostly in T3 Code, a GUI that runs coding agents such as Codex and Claude Code |

## Open decisions (ask me before choosing)

- Moving an agent to another tier, or adding a model to the catalog (`policies/models.toml`): run its evals on the model first (`--model KEY`) and ask me; check current model names and prices at the time, do not rely on remembered ones
- Any library beyond the ones listed in "Decisions made"
- Which real warehouse system to integrate first

## How to work with me

- Build one phase, and within it one component, at a time. Do not jump ahead.
- Keep code readable over clever. I need to be able to explain every line.
- Do not use an agent framework for the core loop.
- Use invented data only.
- Anything an agent needs to know goes in this file or in `docs/`, never only in a chat, because chat history does not carry between tools.

## Security rules

Security is a first-class requirement. The full model, with its layers and their status, is in `docs/security.md`; update it whenever a layer is built or changed.

- **Never rely on prompts for security.** Tenant and brand isolation, permissions and limits are enforced in code and in the database. Prompts may describe rules but nothing may depend on the model following them.
- **SQL is always parameterized.** Pass values as `%s` parameters, never by building SQL strings (f-strings, `+`, `.format`). Table or column names that must vary use `psycopg.sql.Identifier`. Ruff rule S608 enforces this in CI; do not silence it.
- **The run's scope comes from the harness.** Tools receive the 3PL and brand from the run, never as model-supplied arguments.
- **Validate every tool input** against the tool's schema before it runs, and treat tool results and user messages as data, not instructions (prompt injection).
- **Least privilege.** Each part of the app connects to the database as a user with only the access it needs. No new code uses the all-powerful development user except for setup and tests.
- **Unknown means forbidden.** A tool not in the policy file cannot run.
- **No secrets in code, logs, commits or docs.** Use `.env` locally (git-ignored).
- **Do not silence a security check** (`# noqa: S...`) without a comment saying why it is safe.
- **New security tools or libraries** (scanners, auth providers) need my approval like any other library.

## Documentation rules

- Keep a `docs/` folder: one markdown file per harness component (for example `docs/harness/01-agent-loop.md`) and one per major product area.
- Each doc covers: what it does, how it works step by step, design decisions and tradeoffs, and a short plain-language summary ("In short").
- Each doc includes at least one Mermaid diagram (GitHub renders them).
- Whenever you change a component, update its doc and diagram in the same change.
- Record significant decisions in `docs/decisions/` as short numbered records: the context, the options considered, the choice, and the consequences.

## Next task

Phases 0 and 1 are done.

- Phase 0: see `docs/architecture.md`.
- Phase 1: components 1 to 3 are built (`docs/harness/01` to `03`), and the receiving agent investigates real shortages from the simulator and proposes resolutions (`docs/agents/receiving.md`). Agent tools log in as the read-only `dockhand_agent` database user.

Phase 2 is under way.

- Component 4, the context manager, is built (`docs/harness/04-context-manager.md`): retrieval over the knowledge base (`src/dockhand/knowledge/`, loaded with `python -m dockhand.knowledge --reset`), filtered by 3PL and brand in SQL, and trimming and summarizing to a token budget. The receiving agent uses it.

- Component 5, stop conditions and budgets, is built (`docs/harness/05-stop-conditions-and-budgets.md`): turn, token, dollar and time limits per run, a no-tools last turn near a limit, a harness-written handoff when a limit is reached, and a monthly AI budget per 3PL backed by the `dockhand.agent_runs` ledger (`src/dockhand/runs/`, set up with `python -m dockhand.runs --reset`). Demo limits are in decision 0005; the owner wants them kept low.

- Component 6, error handling, is built (`docs/harness/06-error-handling.md`): temporary tool failures are retried with growing pauses (the warehouse tools mark them, and reconnect after a lost connection; every agent query has a 5-second time limit), other failures go back to the model as fixed error messages that never include the raw error, an unusable model reply gets one repair turn, and three tool errors in a row or an unreachable model stop the run with a handoff, so every run is recorded. Numbers in decision 0006. Demo: `--fault get_receipt:flaky` or `:down` on the receiving agent.

- The first evals are built (`docs/evals.md`, decision 0007): 8 receiving scenarios in `src/dockhand/evals/scenarios/receiving/` (TOML: a situation plus an answer key), run with `python -m dockhand.evals receiving` on their own `dockhand_eval` database with its own $5 monthly budget. The agent's final answer carries structured `findings`, compared with the answer key by plain code. Baseline: 8 of 8, 48 of 48 checks, $0.99. Run the evals after changing instructions, knowledge, the model or the harness. CI tests the eval code with a fake model only.

- The inventory agent is built (`docs/agents/inventory.md`, decision 0008): it investigates cycle counts that do not match the system (the simulator now counts shelves and sometimes misplaces a case) and proposes relocate, recount or adjust, with the approver by value and whether the brand must be told. It only reads (`get_count_history`, `get_inventory`, `get_brand_rules`). Every agent now runs through `src/dockhand/agents/common.py`; an agent is a definition (instructions, tool names, task text, knowledge limit). Evals are per agent: 7 inventory scenarios, baseline 7 of 7, 27 of 27 checks, $0.92; receiving still 8 of 8 ($0.97).

- The fulfillment agent is built (`docs/agents/fulfillment.md`, decision 0009): it investigates short picks (the simulator now holds about 3% of orders when the picker finds a shelf short, and six products have reserve stock) and proposes reallocate, wait for an incoming truck, or hold, with what to ask the brand under its rules. It only reads (`get_order`, `find_alternate_stock`, `get_brand_rules`). The agent user reads `orders` column by column, never the customer's name. Evals: 7 fulfillment scenarios, baseline 7 of 7, 38 of 38 checks, $0.91.

Phase 2 is done.

Fixed after Phase 2: a stalled model call once ran 569 seconds against the 120-second run limit, because `claude` starts child programs (a shell and a console window) that kept the call's output open after the timeout ended `claude` itself. A timeout now ends the whole process tree (`run_command` in `src/dockhand/harness/model_client.py`, `docs/harness/02-model-client.md`).

Phase 3 is under way.

- Component 7, step 1 is built (`docs/harness/07-hooks-and-permissions.md`, decision 0010): `policies/default.toml` gives every tool a tier and a reason, and `PermissionHook` (`src/dockhand/harness/permissions.py`) checks every tool call before it runs: allow, block, or hold for a person. A tool not in the policy is blocked; every run has a policy. Every current tool is `read`, so behaviour is unchanged. Each run's decisions are kept in `RunResult.decisions` and printed by the agents.

- Component 7, step 2 is built (decision 0011): the inventory agent's `request_recount` and `create_adjustment` (`src/dockhand/tools/actions.py`), both `act_within_limits`. A correction worth up to the 3PL's `auto_adjust_limit` ($200 for the demo 3PL, value measured from the database) runs at once; a bigger one is saved as an approval request, and `python -m dockhand.approvals approve APR-... --by NAME` runs exactly the recorded call. The adjustment is tied to the exception's shelf and its latest count. Writes go through the `dockhand_actor` user; settings are in `dockhand.action_settings` and `dockhand.action_limits`; requests, decisions and outcomes are append-only (`src/dockhand/approvals/`, set up with `python -m dockhand.approvals --reset` after `python -m dockhand.runs --reset`). The simulator carries out requested recounts. Inventory evals: 7 of 7, 51 of 51 checks, $1.20; they also check what the agent did in the database. Acting runs use all 5 turns and up to $0.19 of the $0.20 run limit, so there is no slack (decision 0011).
- The eval database's budget was raised for December 2026 only (now $18, see Phase 6). In January set it back: `UPDATE dockhand.ai_budgets SET monthly_usd = 5.00` on `dockhand_eval`.

- Component 8, the event stream, is built (`docs/harness/08-event-stream.md`, decision 0012): every step of every run (model calls with tokens, cost and time, tool requests, permission decisions, retries by error type only, tool results capped at 4,000 characters, approval requests, harness notes, how the run ended) is saved as it happens to the append-only `dockhand.run_events` table, tagged with the 3PL and brand. Each run has an id (`R-` plus 12 hex characters) shared by its events, its ledger row and its approval requests, and records fingerprints of its instructions (full text saved once per version in `dockhand.instruction_versions`) and policy. A failing sink never stops a run. Read back with `python -m dockhand.events trace RUN_ID` and `python -m dockhand.events costs` (cost, tokens and human override rate by agent). The web dashboard waits for the operations console (Phase 5).

Phase 3 is done. Acting inventory runs used all 5 turns and up to the $0.20 run limit; on 2026-12-16 the owner raised the demo 3PL's run limits to 90,000 tokens and $0.30 (decision 0032), after damage claim runs wound down on tokens. Held runs no longer have this problem (component 9).

Phase 4:

- Component 9, state and persistence, is built (`docs/harness/09-state-and-persistence.md`, decision 0013): the loop saves the run's state (full conversation, system prompt, use, error counters) after every step through a checkpoint function, into the append-only `dockhand.run_checkpoints` table (`src/dockhand/runs/checkpoints.py`). The loop decides each step from the conversation's last entry (an unanswered tool call means run that tool). A call held for a person pauses the run (status `paused`); `python -m dockhand.approvals approve|reject` records the decision, runs the call if approved, and resumes the run (`src/dockhand/agents/resume.py`) with the decision as the held call's answer. The resumed part has its own budget from the 3PL's `resume_max_*` settings (2 turns, 30,000 tokens, $0.10, 60 s); after a rejection it gets no tools. A crashed run (newest checkpoint `running` and older than its time limit plus 60 s) is carried on with `python -m dockhand.runs resume RUN_ID`, with what was left of its limits; an action interrupted by the crash is never redone (handoff). Each part has a ledger row (`agent_runs.part`); one run keeps one id and one trace (`run_paused`, `run_resumed`). Inventory `action_status` is now `done`, `rejected` or `not_taken`; evals approve paused runs (approver "eval") and score the finished run. Scenarios 04 and 05 pass (14 of 14 checks, $0.35); the full inventory eval was not rerun because the eval budget had $1.03 left for December: rerun it in January.

- Component 10, sub-agents, is built (`docs/harness/10-sub-agents.md`, decision 0014, `docs/agents/supervisor.md`): the simulator writes free-text messages from floor staff and brands (`warehouse.messages`, about 3 a day). The supervisor (`src/dockhand/agents/supervisor.py`) reads one, with the sender's open exceptions in its task, and routes it with one tool call (`src/dockhand/tools/routing.py`): `assign_agent` hands it to the specialist for one open exception, with a brief, or `route_to_person` gives the reason. Typed exceptions still go to their specialist by code. Code checks every hand-off (the exception is open and the sender's, the specialist matches its type, one route and one hand-off per message, append-only in `dockhand.message_routes` and `dockhand.message_handoffs`). A routing tool ends the supervisor's run (`ends_run`, stop reason `handed_off`); the harness then starts the specialist (`src/dockhand/messages/route.py`) with the message added as information, and the specialist pauses for approval on its own. A message the supervisor does not route goes to a person. The two runs link to each other in their traces. Supervisor limits: 3 turns, $0.08 (about $0.03 a routing). Commands: `python -m dockhand.messages` and `python -m dockhand.messages route [MSG-...]`. Supervisor evals: 7 of 7, 22 of 22 checks, $0.20. Specialists by name and type are in `src/dockhand/agents/registry.py`.

- The damage and claims agent is built (`docs/agents/damage.md`, decision 0015, which also records the owner's plan for the remaining Phase 4 agents). The simulator gives every shipment a carrier (trucks a freight carrier, orders a parcel carrier and tracking number); about 5% of trucks bring damaged units and about 1% of deliveries are reported damaged, each with a damage report, written photo descriptions and a `damage` exception. Tools (`src/dockhand/tools/damage.py`): `get_shipment` and `get_photos` (read), `record_damage` (`act_within_limits`, the 3PL's `auto_adjust_limit`, dock damage only, writes `damaged_goods`) and `open_carrier_claim` (`act_with_approval`, the first tool in that tier; amount and carrier from the database). Procedure in `damaged-goods.md`; each brand has a damage rule. A run can pause twice (record over $200, then the claim). The supervisor routes damage messages to it. Knowledge limit 12 (measured). Evals: 7 of 7, 64 of 64 checks, $1.03.
- Decided for the remaining Phase 4 agents (decision 0015): one pull request each, in the order billing, brand support, operations briefing. Brand support replies are drafts a person approves before sending (`send_reply`, `act_with_approval`); in Phase 5 each 3PL can let routine answers send on their own.
- The billing agent is built (`docs/agents/billing.md`, decision 0016). The simulator invoices each brand weekly (Monday 00:00) with four lines (receiving, storage, orders, extra units) priced from its rate card (`rate_cards`: prices and two contract terms, Kettle Ridge not charged receiving on damaged units, Switchgrass 2 free pallets), plants a mistake in about 30% of invoices, and raises `billing_dispute` exceptions; some also arrive as brand emails the supervisor routes. Pricing is one plain function, `price` in `src/dockhand/warehouse/billing.py`, shared by the simulator, the credit tool and the evals. Tools (`src/dockhand/tools/billing.py`): `get_invoice`, `get_rate_card`, `get_activity_log` (read) and `draft_credit` (`act_with_approval`, any amount; takes only the line and a reason; the credit is billed minus what code re-prices, a correct line is refused). Procedure in `billing-disputes.md`; each brand has a "Billing" section. Knowledge limit 12 (measured). Eval scenarios can now say `decision = "rejected"`. Evals: 7 of 7, 62 of 62 checks, $1.15.
- The brand support agent is built (`docs/agents/brand-support.md`, decision 0017). It is the first agent that works a brand's message instead of an exception: the supervisor's new `assign_brand_support` hands it a brand's question about no open exception (code refuses a floor staff note), and `run_message_agent` (`src/dockhand/agents/common.py`) sets its scope from the message record. It reads with `get_order`, `get_tracking` (new; the simulator now delivers parcels two days after shipping, `orders.delivered_at`), `get_inventory` and `get_invoice`, and drafts a reply with `send_reply` (`act_with_approval`; takes only the text, goes only to the message's brand, once, after a person approves) into the brand's outbox, `dockhand.brand_replies`. A refund, credit or dispute goes to a person with `escalate` (`act_within_limits`, on for the demo 3PL), plus a holding reply that promises nothing. Tools in `src/dockhand/tools/brand_support.py`. Routes, hand-offs, escalations and replies now live in `src/dockhand/messages/schema.sql` (`python -m dockhand.messages --reset`, which keeps the run ledger; `python -m dockhand.runs --reset` recreates them too). Its knowledge search uses fixed words, never the brand's text (limit 8, measured). The simulator's brand questions are now about orders, stock, invoice charges or refunds. Evals: first full run 6 of 7 ($0.72); after narrowing when to escalate, scenarios 04 to 07 rerun and passed. Supervisor evals: 8 of 8, 30 of 30, $0.23.
- The operations briefing agent is built (`docs/agents/briefing.md`, decision 0018). Run on demand with `python -m dockhand.briefing`; each finished briefing is saved in `dockhand.briefings` (`src/dockhand/briefing/`) with the figures it was written from, for the Phase 5 console. Code counts, the model explains: its two `read` tools (`src/dockhand/tools/briefing.py`), `get_open_exceptions` and `get_metrics`, take no input and return figures counted in code (open exceptions by state: not yet worked, worked by an agent, waiting for a person; `needs_attention` in order; late orders; unrouted messages; each agent's runs, stops and override rate; approvals waiting; the budget), never text a brand or model wrote. `run_warehouse_agent` runs it with the scope set to the 3PL alone, no brand, not checkpointed; `AgentDefinition.works_on` is `exception`, `message` or `warehouse`. The agent user now reads a few of Dockhand's records column by column (no free text). `simulator_clock.reset_at` records the warehouse's last reset; Dockhand records from before it are about an earlier warehouse and are left out. No resolution time yet (nothing resolves an exception). Evals: 5 of 5, 34 of 34 checks, $0.47.
- The eval database's budget for December 2026 is now $18 (see Phase 6 below). In January set it back to $5, and rerun every agent's evals.

Phase 4 is done: components 9 and 10 and all eight agents are built.

Phase 5 is under way, in seven steps, one pull request each (decision 0019): 1. logins and tenant walls; 2. operations console; 3. brand portal; 4. tenant admin; 5. sign-up and billing (built as demo requests and pretend billing, decision 0024); 6. marketing website; 7. public demo deployment. Decided at their own step: hosting (step 7), how the public demo reaches the model (step 7; the subscription cannot serve visitors, decision 0003: an API key with a small hard cap, or replays of recorded runs), and payments (step 5: Stripe in test mode or pretend billing). The web pages use Tailwind CSS.

- Step 1, logins and tenant walls, is built (`docs/product/accounts-and-tenancy.md`, decision 0019). Email and password sign-in built by us: argon2id hashes (`argon2-cffi`), sessions as random tokens in an `HttpOnly`, `Secure`, `SameSite=Strict` cookie, stored only as fingerprints (12 hours, 2 hours idle), a lockout after 5 wrong passwords per email in 15 minutes. Users, sessions and sign-in attempts live in the `accounts` schema (`src/dockhand/accounts/`, `python -m dockhand.accounts --reset` adds the demo users with `DEMO_USER_PASSWORD` from `.env`; run commands with `uv run --env-file .env`). Five roles (admin, supervisor, account manager, viewer, brand user), permissions listed in `src/dockhand/accounts/roles.py`, deny by default. The API (`src/dockhand/api/`) signs in as `dockhand_auth` (the only user that reads password hashes) and reads data as `dockhand_web`, read only, with each request's transaction scoped to the user's 3PL and brand (`*` for staff); row-level security on every warehouse table with `threepl_id` enforces it (`web_tenant_wall`), and queries filter in code too. Agent users keep seeing every row (`harness_scoped`) and rely on the run scope. Non-GET requests need `X-Requested-With: dockhand`. A second, quiet demo 3PL, Harbor Point Logistics (one brand, Tidewater Candle Co.), proves the wall; the simulator works only for Red Clay. Endpoints: sign-in, sign-out, `/api/me`, `/api/brands`, `/api/inventory`, `/api/exceptions`. Not yet: password reset, email verification, two-factor sign-in, a per-IP rate limit, a connection pool.

- Step 2a, the operations console's core, is built (`docs/product/operations-console.md`, decision 0020): a Next.js app in `web/` (Tailwind, exact pinned versions, `agentRules: false`) with sign-in, the exceptions queue (state, agent, proposed resolution; one page per exception) and approvals (what the agent asked, why it was held, what it looked up; Approve and Reject, phone-friendly). Next.js passes `/api` through to FastAPI (`src/dockhand/api/console.py`). Who may decide which held tool is set by role in `accounts/roles.py` (`DECIDE_PERMISSION_BY_TOOL`). A click only records the decision, as `dockhand_approver` (can add a decision on its own 3PL's request, nothing else); the worker (`python -m dockhand.worker`, `src/dockhand/worker/`) runs approved calls as `dockhand_actor` and carries on paused runs, so the web server never changes the warehouse or calls the model. `dockhand_web` now also reads `agent_runs`, `run_events` and the approval tables, all behind row-level security; the shared `tenancy.web_can_see` and the web roles live in `src/dockhand/tenancy.sql`, a schema no reset drops. CI also type-checks and builds the web app and runs `npm audit`.

- Step 2b, the console's audit trail, dashboards and briefings, is built (`docs/product/operations-console.md`, decision 0021, API in `src/dockhand/api/insights.py`): a page per run with every recorded step, the model, the policy version and the exact instructions text (`dockhand_web` reads `instruction_versions`, the one Dockhand table without a wall, since it holds only the agents' own instructions); a dashboard for any month (budget and spent for the whole month; cost by agent and day, runs, held actions, override rate and stopped runs since the later of the month's start and the last reset; exceptions per simulated day by type; Recharts 3.11.1); and the saved briefings with their figures. "Write today's briefing" (admin and supervisor, `request_briefing`) only adds a row to `dockhand.briefing_requests` as `dockhand_approver`; the worker writes it (about $0.10, about 20 seconds) and records the outcome. One open request per 3PL (a lock in the API and the insert policy) and none without budget left. Briefings, requests, outcomes and `ai_budgets` are walled for the 3PL's staff only.

Step 3, the brand portal, is in two pull requests (decision 0022): 3a read-only pages, 3b questions. Decided: a portal question goes to the supervisor first (as emails do), and each brand may have at most 3 questions waiting and ask 10 a day.

- Step 3a is built (`docs/product/brand-portal.md`, API in `src/dockhand/api/portal.py`, pages in `web/app/portal/`): brand users (`use_brand_portal`) see their own stock with shelves, orders (status filter; lines, carrier, tracking, delivery) and invoices (lines, credits, owed). `dockhand_web` reads `orders` without the customer's name, `order_lines`, `invoices`, `invoice_lines`, and `credits` without the reason or approval; the two line tables are walled through their order or invoice. Another brand's record answers 404. Brand users are sent from the console to `/portal`, staff the other way.

- Step 3b is built (`docs/product/brand-portal.md`, decision 0022): the portal's Questions page. A brand user's question becomes a `warehouse.messages` row (`source = 'portal'`, `asked_by`, `asked_at` set by the database), added by `dockhand_portal`, which can only add a question for the signed-in brand (1 to 1,000 characters, at most 10 per brand in a day, in its insert policy); the API also allows at most 3 waiting per brand, behind a lock. The worker routes portal questions with no route through the supervisor, like a brand email (a routing error sends it to a person, never retried); the simulator's emails stay on the command line. Brand support's reply waits for a person's approval in the console as before. The page shows each question as received, being answered, with the team, or answered with the reply; the brand never sees the supervisor's brief or reason (`message_routes` granted column by column; routes, hand-offs and replies now have row-level security). Live: one question, $0.15 in all.

Step 3 is done.

Step 4, tenant admin, is in two pull requests (decision 0023): 4a users, roles and the change log; 4b enabled agent actions, the approval limit and the monthly AI budget. Decided: a new user gets a temporary password, shown once, and must choose their own at first sign-in; routine brand replies still all wait for a person (not yet a per-3PL switch); hard caps in the database for 4b: monthly AI budget at most $25, a run at most $1 and 10 turns.

- Step 4a is built (`docs/product/tenant-admin.md`, API in `src/dockhand/api/admin.py`, rules in `src/dockhand/accounts/admin.py`, page `web/app/(console)/admin/`): admins (`manage_tenant`) add users, change roles and brands, turn logins off and on, and issue temporary passwords, all through `dockhand_admin`, which row-level security limits to the admin's own 3PL and to other people (an admin can never change their own login). While `must_change_password` is set, every permission-checked route answers 403 and the web app sends the person to `/change-password` (`POST /api/auth/change-password`). A password change ends every other session through `users.password_version`, copied into each session at sign-in (not a time: the database container's clock can step backwards). Every change goes into the append-only `accounts.admin_changes` (ADM- numbers) in the same transaction, never with a password.

- Step 4b is built (`docs/product/tenant-admin.md`, decision 0023, rules in `src/dockhand/accounts/agent_settings.py`, page `web/app/(console)/admin/AgentSettings.tsx`): on the Admin page, admins switch four actions (`request_recount`, `create_adjustment`, `record_damage`, `escalate`; off means a person approves each request, the permission hook's rule; routing tools are not switchable), set the approval limit (`auto_adjust_limit`, at most $1,000) and the AI budget (month at most $25, run at most $1 and 10 turns; tokens, time and resume limits stay as set up). The caps are CHECK constraints on `ai_budgets` and `action_limits`, so every connection is held to them (tests and evals fit inside). `dockhand_admin` reaches only its own 3PL's settings; `action_settings` and `action_limits` now have row-level security (the recorder reads all). A budget below this month's spending is allowed, after a warning. Every change goes into `accounts.admin_changes`. New runs use new numbers; runs already going keep theirs.

Step 4 is done.

Note on pull requests: Phase 5's pull requests were stacked, and each was merged into the branch below it after that branch had already been merged, so steps 3a to 4a never reached PR #27 (`phase5/logins-and-tenancy` into `main`). The owner chose to bring steps 1 to 4b to `main` in the step 4b pull request, which makes PR #27 redundant. From now on, open each pull request against `main`, and stack only when the owner asks.

- Step 5 is built as demo requests and pretend billing (`docs/product/demo-requests-and-billing.md`, decision 0024). The owner decided there is no self-service sign-up and no real payment: Dockhand won't run as a service people can buy. Visitors fill in `/request-demo` (public, `POST /api/demo-requests`), added as `dockhand_public`, which can add a request and read only arrival times (its insert policy takes at most 30 an hour from everyone; a hidden `website` field catches simple bots; nothing is emailed). The owner lists requests and sets up a 3PL with `python -m dockhand.sales` (`show`, `setup DRQ-... --id ID`): one transaction creates the 3PL, a $5 budget, every action off, a $200 limit, the Starter plan for the requested warehouses, and the first admin with a temporary password printed once. Admins get a Billing page (`api/subscription.py`, `sales/billing.py`): plans per warehouse per month (Starter $499 / 300 exceptions, Growth $999 / 1,000, Scale $1,999 / 3,000; $1.50 per extra exception, invented), usage as distinct `EXC-` numbers the agents worked each month (UTC), invoices worked out and never stored, and choosing next month's plan (starts on the first of next month, same warehouses, logged in `accounts.admin_changes`). Everything is in the `sales` schema (`python -m dockhand.sales --reset`). 3PLs set up by hand disappear on a warehouse reset.

- Step 6, the marketing website, is built (`docs/product/marketing-website.md`, decision 0025): six public pages in the same Next.js app, in the route group `web/app/(site)/` (Home at `/`, How it works, For brands, Pricing, Security, Built in the open), plus the demo request form inside the site's frame. `/` is now the home page, not a redirect to `/exceptions`. Pricing reads the plans from `sales.plans` through a public `GET /api/plans` (`src/dockhand/api/plans.py`, as `dockhand_public`, which may now read that table), the same rows the Billing page charges from. Screenshots of the real console and portal on invented data are in `web/public/screenshots/` (retake them when those pages change much). Copy stays honest: everything shown is invented, no customers or quotes, Pricing says no payment is taken, Security lists what isn't built. No live demo link until step 7 (the owner's choice).

- Step 7, the public live demo, is built (`docs/product/live-demo.md`, decision 0026). Hosted on Vercel in two projects from this repository (team `red-tree-labs`): the website from `web/` at https://dockhand-nu.vercel.app and the FastAPI backend from the root at https://dockhand-api.vercel.app (`index.py` hands Vercel `dockhand.api.main:app`; `.vercelignore` keeps `private/`, `web/`, tests, docs and `.env` files out of the upload). The database is Neon (free plan, `iad1`) from the Vercel Marketplace, filled by `python -m dockhand.hosting roles` (database users with new random passwords, written to the git-ignored `.env.hosted`; writing desks read-only; agent users can't log in) and `load --replace` (a snapshot of the local demo database without sessions, sign-in attempts, demo requests or checkpoints, every password replaced). `HOSTED_OWNER_URL` in `.env` is the Neon owner connection. The owner chose: look, don't act (no model calls in the demo, no API key), Neon, and one-click roles. `DEMO_MODE=true` makes the API refuse every change except `POST /api/demo/enter` (role `supervisor`, `admin` or `brand`; at most 300 demo sessions an hour), sign-out and demo requests; password sign-in is off; `/api/me` carries `demo_mode` and the console and portal show a banner. The website's `/demo` page has the three buttons, linked from the menu and the home page. The public request desk's setting is now `REQUEST_DESK_DATABASE_URL` (Vercel refuses secrets named `PUBLIC_*`). Both Vercel projects are connected to GitHub: every merge to `main` deploys the backend (root) and the website (root folder `web`); `vercel.json` in each folder skips every other branch, so pull requests get no preview.

Phase 5 is done.

Phase 6 is under way: platform extras (model routing, evals that block releases, the MCP server, the complete software factory pipeline), one pull request each. Explain each plan and ask before building.

- Model routing is built (`docs/harness/model-routing.md`, decision 0027, `src/dockhand/harness/routing.py`). Agents never name a model: `policies/models.toml` holds a catalog (provider, pinned model id, input, output, cache write and cache read prices per million tokens), three tiers (`fast` = Haiku 5.5, `standard` = Sonnet 5.5, `strong` = Opus 5.5), the escalation order, and one route per agent (tier, optional effort, `escalate`, `step_up_above_limit`, reason), checked when loaded. A new model is a catalog entry plus evals; a price change is an edit; ids are pinned, never aliases. A run starts on its route's tier, one tier up when the exception (`short_value_cents`, `damaged_value_cents` or `billed_cents`) is worth more than the 3PL's `auto_adjust_limit`; `RoutedModel` moves the rest of a run up a tier after an unusable reply or an unreachable model (not near a limit). Each call is priced from the catalog for every model Claude Code reports, with Claude Code's own figure kept beside it (they matched on Sonnet). Programs pass a `ModelRouter` where a model went; tests pass scripted models. Events `model_routed` and `model_escalated`, the model on every `model_call`, and a Cost by model table on the console dashboard. Evals take `--model KEY`. On Haiku (2026-12-11): supervisor 8 of 8, receiving 8 of 8, fulfillment 7 of 7, brand support 7 of 7, briefing 5 of 5 moved to `fast` (about $0.20 against $3.30 on Sonnet for their scenarios); inventory 4 of 7, damage 4 of 7, billing 6 of 7 stay on `standard`.
- Agent instructions are written for any 3PL (decision 0028): no instructions name a 3PL. The 3PL's name is a blank (`{threepl_name}`) that `instructions_for` in `src/dockhand/agents/common.py` fills in from `warehouse.threepls` when a run starts; procedures and limits come from the 3PL's knowledge base and settings. `dockhand_agent` reads `threepls` (id and name) for this. Still to do: move the damage agent's $50 minimum claim from its instructions into the procedure, after fixing the damage evals' dates (the scenarios' trucks arrive on simulated dates that the model compares with the real date, so since 2026-12-10 it thinks the 9-day claim window has closed; damage evals 3 of 7 on 2026-12-15 for that and other reasons, see decision 0028).
- Agents' instructions live in prompt files (decision 0029, `docs/agents/prompt-files.md`): one Markdown file per agent in `src/dockhand/agents/prompts/<agent>.md`, loaded once at start by `load_prompt` (`src/dockhand/agents/prompt_files.py`); a missing or empty file stops the program. The agent's Python file keeps its tool names, task wording and settings. To change an agent's instructions, edit its prompt file and run its evals. The move changed no text (every fingerprint identical).
- The MCP server is built (decision 0030, `docs/product/mcp-server.md`): `/mcp` on the FastAPI app (Streamable HTTP, stateless, `mcp` 2.3.0), six read-only tools in `src/dockhand/mcp/server.py` (`list_open_exceptions`, `get_exception`, `list_waiting_approvals`, `get_order`, `get_stock`, `get_invoice`) that check the person's role and read through the shared service layer (`src/dockhand/services/`, which the console and portal endpoints now use too) as `dockhand_web` behind row-level security; never the agents' tools in `src/dockhand/tools/`. Callers send a personal access token (`python -m dockhand.accounts token create|list|revoke`; `dh_pat_` prefix, fingerprint only, 30 days by default, at most 90). `mcp/endpoint.py` refuses requests with an `Origin` header, unknown hosts (`MCP_ALLOWED_HOSTS`, local by default) and bad tokens, and answers 404 in the live demo. Every call is logged in `accounts.mcp_calls`. Decided next (decision 0031, the owner's choices): call limits per token, 30 a minute and 500 a day, counted from the log (built: `CALL_LIMITS` in `accounts/tokens.py`, outcome `limited`); a Tokens page in the console (`/tokens`) and portal (`/portal/tokens`), where anyone makes (password again, shown once, at most 10 working) and revokes their own tokens and admins see and revoke their 3PL's and read its call log (built: `src/dockhand/api/tokens.py`, `web/components/TokensPanel.tsx`; a trigger keeps a revoked token revoked; `MCP_URL` sets the address the page shows); OAuth with Dockhand as its own authorization server (built: the MCP library's `/register`, `/authorize`, `/token`, `/revoke` and description files in `src/dockhand/mcp/oauth.py`, storage in `src/dockhand/accounts/oauth.py`, the website's Allow page `/connect` with its API in `src/dockhand/api/oauth.py`; every app a public client with PKCE, return addresses https or localhost, codes and refresh keys single-use with reuse revoking the connection, access keys 1 hour, refresh 30 days; connections (`CON-`) on the Tokens page, and the call limits count per connection; settings `MCP_URL`, `WEB_URL`, `MCP_ALLOWED_HOSTS`). On the hosted demo `/mcp` takes only OAuth keys and the Allow page offers the demo roles. The MCP server's tables are in `src/dockhand/accounts/mcp_schema.sql` (run by `python -m dockhand.accounts --reset`, or alone with `python -m dockhand.hosting mcp-tables` on the hosted database).
- Every agent is told the warehouse's date and time (decision 0032, `src/dockhand/agents/clock.py`): the shared runner and the supervisor add one sentence to the end of each task, read from the warehouse's clock (`simulator_clock.sim_time`; the real time without one), never from the model's sense of today, and not used in the knowledge search. Each eval loader sets the eval warehouse's clock to an hour after its scenario (`set_warehouse_clock`). The damage agent's instructions no longer name the $50 claim minimum (it is only in the damaged goods procedure), and its task gives the damage's value as a total. Run limits for the demo 3PL (and the default for new 3PLs) are now 5 turns (6 since decision 0037), 90,000 tokens, $0.30, 120 seconds; damage no longer steps up to Opus above the approval limit (`policies/models.toml`).
- Evals block merges (decision 0033, `src/dockhand/evals/gate.py`, `.github/workflows/evals.yml`): every pull request into `main` runs, in CI on the owner's subscription (`CLAUDE_CODE_OAUTH_TOKEN`), the evals of the agents its changed files could affect (rules in `gate.py`: an agent's own files, tool files by the tools each agent uses, knowledge documents for the six agents that search, the harness and other shared code for all eight, unknown files under `src/dockhand/` for all eight; web, API, docs and tests for none). A failed scenario is retried once; an agent passing fewer scenarios than its baseline in `src/dockhand/evals/baselines.toml` fails the check. Only branches of this repository opened by the owner or the Claude app run evals; each run has a fresh ledger capped at $10. `python -m dockhand.evals.gate --list` shows the affected agents. Raise a baseline when an agent improves; lowering one is the owner's decision. `evals` is a required check on `main`.
- An AI review comments on every pull request into `main` (decision 0034, `.github/workflows/ai-review.yml`): Claude Code, on the owner's subscription, reads the change against this file's rules (security, new libraries, docs, evals, likely bugs) and posts up to 10 line comments and a summary starting "AI review (advisory)". Advisory only: not a required check, read and comment only, never approves or merges. It runs when a pull request opens or leaves draft, for the owner's and the Claude app's branches; add the `re-review` label to run it again.
- Large specs can be split (decision 0035, `.github/workflows/decompose-spec.yml`): the owner adds the `decompose` label to a spec issue, and Claude Code splits it into 2 to 6 small spec issues (label `spec`, "Part K of N of #P", the Spec form's sections) and comments a checklist on the large spec in build order. It only reads the code and creates and comments on issues, and never adds `ready-to-build`: the owner reads each small spec and labels the ones to build. With this, the Phase 6 software factory pipeline is complete.
- Self-verification is built for receiving and inventory (decision 0036, `docs/harness/self-verification.md`, `src/dockhand/harness/checks.py`, `src/dockhand/agents/checks.py`): before a run ends, plain code compares the final answer's findings with the exception record (short SKUs and their numbers; the count's SKU, shelf, quantities and difference) and with the run's tool results (a document not listed as unchecked was read). A mismatch gets one correction turn with the problems named; an answer still wrong ends the run `check_failed`, kept and flagged in the exceptions queue. Event `answer_checked`. Tests switch checks off unless marked `answer_checks`.
- Memory across sessions is built for receiving (decision 0037, `docs/harness/memory.md`): `get_history` (`read`, no input; the exception, 3PL and brand come from the run's scope) returns how many earlier receiving shortages this brand had from the same supplier in the 90 days before the exception, how many on the same SKUs, and the 5 most recent, all from the warehouse's records. The receiving procedure (`receiving-shortages.md`) makes two or more a repeat issue; findings gain `earlier_shortages` (checked against the tool's result by self-verification) and `repeat_issue`. Receiving evals now have 10 scenarios: 10 of 10, 66 of 66 checks, $0.10. Every agent's reply instructions now say it has no tools of its own (the model had sometimes tried to run one inside the Claude Code call, got "No such tool available" and given up). The owner raised the default run limit to **6 turns** (`RunLimits`, the demo 3PLs and new 3PLs), because four lookups and an answer left no turn for a correction.
- Guardrails, part 1 of 2, a personal-data filter, is built (decision 0038, `docs/guardrails.md`, `src/dockhand/privacy.py`): plain rules find card numbers (Luhn checksum), Social Security numbers, bank account numbers, email addresses and phone numbers. The portal refuses a question holding a card, Social Security or bank account number; every message is masked when loaded for an agent (`messages/store.py`), so none of it reaches the model, checkpoints or events (the warehouse's copy stays as received); the approval page warns about personal data in a draft, and `send_reply` refuses sensitive numbers even after approval. Brand support eval scenario 08 checks the model never saw planted contact details (`model_never_saw`); baseline 8. Part 2 is built too (decision 0039, `docs/agents/checkers.md`): two checker agents with no tools on the shared harness (`works_on = "review"`, `run_review_agent`), both on `fast`. The message screen (`agents/message_screen.py`) reads each brand's message before the supervisor and sends abuse, off-topic text and manipulation to a person, so no agent runs. The reply checker (`agents/reply_check.py`) reads each draft brand support pauses on, with the message and its lookups, and gives `ok` or `check` with problems; the approval page shows it with a code numbers check (`reply_numbers.py`). Both only advise or hand a message to a person; `route_message` runs them when given a `checker` model factory (the worker and the messages command pass their router). Evals: reply checker 8 of 8, message screen 9 of 9, both in the gate.
- The software factory page is built (decision 0040, `docs/software-factory.md`, "The factory page"): `/factory` on the public website shows the factory at work, read from the public GitHub repository by `GET /api/factory` (`src/dockhand/factory/`, `src/dockhand/api/factory.py`, no database): a board (Idea, Ready, Building, Checks, Review, Done; session-built pull requests join at Checks), each factory agent's current step or last run, check results, the eval gate's scores per agent and the AI review's summary on each card, and 7-day totals. One snapshot, rebuilt at most once a minute, serves every visitor. The eval gate now prints its scores as a GitHub annotation (`gate.notice`), and the build and decompose workflows name runs `Build spec #N` / `Decompose spec #N`. Settings `FACTORY_REPO` and `GITHUB_READ_TOKEN` (fine-grained, public repositories only, no permissions; set it on the hosted API). The `ready-to-build` label stays the only thing that starts a build. The same cards are on a public GitHub Projects board, "Dockhand software factory" (decision 0041): `.github/workflows/project-board.yml` runs `python -m dockhand.factory.project_board sync` on issue, pull request and factory workflow events and hourly, setting a "Stage" field with the page's own column code; a card dragged by hand moves back. It edits the board with `PROJECT_TOKEN` (an Actions secret: a classic token with only the `project` scope, since fine-grained tokens can't edit a personal account's board; it expires, renew it). Both the board and the page show only the owner's and the factory's issues and pull requests, plus specs the owner labelled `ready-to-build` (`board.factory_work`).
- The eval database's budget is $18 for December 2026 (raised from $15 for the damage reruns, decision 0032). In January set it back to $5, and rerun every agent's evals: every task changed in decision 0032 (only damage was rerun), and the full inventory and brand support evals were already due.

## Working with the software factory

Small, well-defined pieces of work can be written as a spec (GitHub issue, Spec template) and built by the build-from-spec workflow when the owner adds the `ready-to-build` label. A larger spec can first be split into small specs with the `decompose` label (decision 0035). Design-heavy work, and anything that needs a decision from the owner, is done interactively instead.

## Future ideas (not planned yet; do not build without asking)

- **A kanban board for project tasks.** Built (decisions 0040 and 0041): the Factory page on the website and a GitHub Projects board kept in step with it. Moving a card does not start a build; the `ready-to-build` label does (the owner's choice).
