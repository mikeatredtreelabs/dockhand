# Operations console

## What it does

The operations console is the website a 3PL's staff use every day. Step 2a (decision 0020) builds its core loop:

- **Exceptions queue:** every open exception, which agent worked it, where it stands (not yet worked, worked by an agent, waiting for a person), and the start of the agent's proposed resolution; an exception whose answer failed the harness's check against the records is flagged "Answer does not match the records: check it" (decision 0036). One page per exception shows what the warehouse recorded, every agent run on it, its approvals, and the full answer.
- **Approvals:** every action an agent asked a person to approve, waiting ones first. One page per request shows what the agent asked to do, why the policy held it, what the agent looked up first, warnings about personal data in the text (decision 0038), and for a drafted reply the checks on it: numbers not found in the lookups and the reply checker's verdict (decision 0039), with **Approve** and **Reject** buttons that work on a phone.

Step 2b (decision 0021) adds what a manager or auditor looks at:

- **Audit trail:** every agent run since the warehouse's last reset, and one page per run with every step the harness recorded (component 8), in order: knowledge retrieved, each model call with tokens and cost, each tool request, the permission decision, the result, approvals, pauses and resumes, and how it ended. It names the model, the policy version and the instructions version, and shows the exact instructions text behind that version.
- **Dashboard:** for a chosen month, the AI budget and what is spent, AI cost by agent, by day and by model (which model answered each call, decision 0027), exceptions raised per simulated day by type, runs, held actions and the override rate per agent, and the runs that stopped before finishing. Charts use Recharts.
- **Briefings:** the saved operations briefings (decision 0018), each with the figures code counted for it, and a **Write today's briefing** button for admins and supervisors.

It's a Next.js app in `web/`, styled with Tailwind CSS, on top of the FastAPI backend and the sign-in and tenant walls from step 1 ([accounts-and-tenancy.md](accounts-and-tenancy.md)).

## How it works

### Pages and data

| Page | Backend call | Who |
|---|---|---|
| `/sign-in` | `POST /api/auth/sign-in` | Anyone |
| `/exceptions` | `GET /api/console/exceptions` | 3PL staff (`view_console`) |
| `/exceptions/EXC-…` | `GET /api/console/exceptions/{number}` | 3PL staff |
| `/approvals` | `GET /api/console/approvals` | 3PL staff |
| `/approvals/APR-…` | `GET /api/console/approvals/{number}` | 3PL staff |
| Approve or Reject button | `POST /api/console/approvals/{number}/decision` | The roles that may decide that tool |
| `/runs` | `GET /api/console/runs` | 3PL staff |
| `/runs/R-…` | `GET /api/console/runs/{run_id}`, and `GET /api/console/instructions/{version}` for the text | 3PL staff |
| `/dashboard` | `GET /api/console/dashboard?month=YYYY-MM` | 3PL staff |
| `/briefings` | `GET /api/console/briefings` | 3PL staff |
| `/briefings/BRF-…` | `GET /api/console/briefings/{number}` | 3PL staff |
| Write today's briefing button | `POST /api/console/briefings/request` | Admin, supervisor (`request_briefing`) |

The browser only ever talks to the Next.js app. Next.js passes every `/api/...` request through to FastAPI (`web/next.config.ts`), so the session cookie stays on one site and no cross-site permissions are needed. Pages reload their data every few seconds, so the queue stays current while agents and the worker change things. Brand users can sign in but see no console; their portal is step 3.

### Who may decide what

| Held tool | Who may approve or reject |
|---|---|
| `request_recount`, `create_adjustment`, `record_damage`, `open_carrier_claim` (warehouse actions) | Admin, supervisor |
| `send_reply`, `draft_credit`, `escalate` (what is said or paid to a brand) | Admin, supervisor, account manager |
| Anything else | Nobody |

The table lives in `src/dockhand/accounts/roles.py` (`DECIDE_PERMISSION_BY_TOOL`). The decision is recorded with the person's name and user number from their login, never typed.

### A decision, start to finish

```mermaid
sequenceDiagram
    participant P as Supervisor (phone)
    participant W as Next.js
    participant A as FastAPI
    participant DD as Decision desk<br/>(dockhand_approver)
    participant K as Worker<br/>python -m dockhand.worker
    participant T as Tool, as dockhand_actor
    participant M as Model
    P->>W: Approve APR-000002
    W->>A: POST /api/console/approvals/APR-000002/decision
    A->>A: role may decide this tool? policy still allows it?
    A->>DD: INSERT decision (only on a request of my 3PL)
    A-->>P: 202: carrying out
    K->>K: every 5 s: decisions not yet carried out
    K->>T: run exactly the recorded call
    T-->>K: result, saved as the outcome
    K->>M: carry on the paused run with the decision
    M-->>K: final answer
    P->>W: page reloads
    W-->>P: Done, with the outcome and the agent's answer
```

1. **The click.** FastAPI checks that the user's role may decide this tool, and, for an approval, that the policy still allows the tool. It then adds the decision as **`dockhand_approver`**, a database user that can add a decision and do nothing else. Its row-level security policy accepts a decision only on a request it can see, which means one of the signed-in user's own 3PL. The request returns at once.
2. **The worker** (`src/dockhand/worker/`) checks every 5 seconds for decisions not yet carried out: approved with no outcome, or with the run still paused on it. For an approval it runs exactly the recorded call through the tool system, as `dockhand_actor`, and records the outcome. Then it carries on the paused run with the decision (component 9). That calls the model. Only one worker can run at a time (a PostgreSQL advisory lock).
3. **The page** checks every 3 seconds. A decided request shows "Carrying out…" until the call has run and the run has ended or paused again, then "Done", with the outcome and the agent's final answer.

The web server never changes the warehouse and never calls the model. Nothing is carried out twice: once the call has an outcome and the run has moved on, the decision no longer counts as waiting.

### What the dashboard counts

| Figure | Counted from | Period |
|---|---|---|
| Budget and spent | `ai_budgets` and every `agent_runs` row this month | The whole calendar month (UTC), even before a reset: money spent is spent |
| Cost, tokens, runs, stopped runs by agent | `agent_runs` | The month, from the last reset if that is later |
| Cost, tokens and calls by model | `model_call` events in `run_events` (each names its model; calls from before model routing take their run's recorded model) | The same |
| Held, approved, rejected, override rate | `approval_requests` and `approval_decisions` | The same |
| Exceptions per day by type | `warehouse.exceptions`, by simulated day | Since the last reset (a reset deletes the warehouse's exceptions) |

The override rate is the share of decided held actions a person rejected. With nothing decided it shows a dash, not 0%, because no decisions is not the same as no overrides. Every figure is counted by SQL in FastAPI; the browser only draws it.

### A briefing on request

```mermaid
sequenceDiagram
    participant P as Supervisor
    participant A as FastAPI
    participant DD as Decision desk<br/>(dockhand_approver)
    participant K as Worker
    participant B as Briefing agent
    P->>A: POST /api/console/briefings/request
    A->>A: role has request_briefing? budget left?
    A->>DD: lock the 3PL, any open request? if not, INSERT request
    A-->>P: 202: being written
    K->>K: every 5 s: requests without an outcome
    K->>B: write_briefing for that 3PL (about $0.10)
    B-->>K: saved as BRF-… or not saved, with why
    K->>K: record the outcome (recorder)
    P->>A: page reloads every 5 s
    A-->>P: the new briefing at the top
```

The click only adds a request, like an approval decision; the worker runs the briefing agent (decision 0018) and records the outcome as the recorder user. A 3PL can have only one open request at a time, so repeated clicks cannot run up cost: FastAPI takes a lock per 3PL while it checks, and the database's insert policy refuses a second open request anyway. A request is refused when the 3PL has no budget set or none left this month, and the run itself still has its own limits.

### What the web app can read

Everything the console reads is behind the tenant walls. `dockhand_web` now also reads `dockhand.agent_runs`, `dockhand.run_events` and the three approval tables, each with row-level security (`web_tenant_wall`). Decisions and outcomes have no 3PL column, so a row is visible when its request is. It also reads `warehouse.simulator_clock`, which holds no tenant's data: the console counts only Dockhand records from after the warehouse's last reset (decision 0018). A test fails if the web users can read any table without row-level security, the clock aside.

Step 2b adds `dockhand.briefings`, `dockhand.briefing_requests`, `dockhand.briefing_request_outcomes` and `dockhand.ai_budgets`, all behind walls that let only the 3PL's own staff in (a briefing and a budget are about the whole 3PL, so no brand user sees them). It also adds `dockhand.instruction_versions` without a wall: each row is an agent's instructions text, the same for every 3PL, and holds nothing a 3PL or brand wrote. The wall test lists it as the second allowed exception.

The function every wall calls, `tenancy.web_can_see`, now lives in its own `tenancy` schema (`src/dockhand/tenancy.sql`), which no reset drops. Before, it lived in the warehouse schema, and dropping that schema on a warehouse reset would silently have dropped every policy that uses it, including those on Dockhand's own tables.

### Running it

```bash
uv run --env-file .env uvicorn dockhand.api.main:app --reload   # the API, port 8000
uv run --env-file .env python -m dockhand.worker                # carries out decisions
cd web && npm install && npm run dev                            # the console, http://localhost:3000
```

## Design decisions and tradeoffs

- **A separate worker, not the web request** (decision 0020). A click returns at once, a closed tab can't interrupt a run, and the web server holds no warehouse-changing user and never calls the model. The cost is one more program to run, and up to 5 seconds before a decision starts.
- **A decision-only database user.** The data desk stays read-only. The decision desk can add a decision and nothing else, and the database checks the 3PL, so even an app bug can't decide another 3PL's request.
- **Role check in the app, tenant check in the database.** Which role may decide which tool is checked in FastAPI only. Putting it in the database too would mean keeping a second copy of the table in SQL.
- **Crash between the call and its outcome.** If the worker dies after running an approved call but before saving the outcome, the next pass runs the call again. The acting tools refuse repeats (one adjustment per count, one claim per damage report, one credit per line, one reply per message), except a recount request, which could be asked twice.
- **Agent answers shown as plain text**, with `**bold**` made bold by splitting the text, never by inserting HTML, so nothing an agent or a brand wrote can run in the browser.
- **Polling, not live updates.** Simple and enough for a demo; server-sent events can come later.
- **Briefings through the worker** (decision 0021). Same pattern as decisions: the web server never calls the model. One open request per 3PL caps what clicking can cost.
- **Dashboards for all 3PL staff, counted since the last reset.** Cost and override figures are not secret inside a 3PL, and a viewer may need them. Runs from before the reset are about an earlier warehouse, so they are left out, except from the budget.
- **The trail shows the recorded data as text.** Tool results and answers can hold words a brand or the model wrote; they are shown with React's plain text, never as HTML.
- **Next.js agent rules switched off.** Next.js 16.4 writes its own `AGENTS.md` into `web/`; the project keeps one rule file at the root (`agentRules: false`).

## In short

The console shows a 3PL's staff every open exception, which agent worked it and what it proposed, and every action waiting for a person, with what the agent looked up first. A click on Approve or Reject only records the decision, through a database user that can do nothing else and only for the user's own 3PL. A separate worker then runs the approved call and lets the agent finish its run, so the web server never changes the warehouse or calls the model.

Step 2b adds the audit trail (every step of every run, with the model and the exact instructions it ran on), a dashboard of cost, budget, exception volume and how often people overrule the agents, and the saved briefings, with a button that asks the worker to write a new one.
