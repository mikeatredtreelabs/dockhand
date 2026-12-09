# 0021: The operations console's audit trail, dashboards and briefings

- **Status:** Accepted
- **Date:** 2026-12-09

## Context

Phase 5 step 2b finishes the operations console (decisions 0019 and 0020): an audit trail per run, dashboards (AI cost by agent, exception volume, override rate) and the saved operations briefings (decision 0018). Three choices needed the owner.

## Options considered

| Question | Options | Choice |
|---|---|---|
| A "Write today's briefing" button | Yes, through the worker; no, briefings only from the command line | **Yes, through the worker**: the click adds a request, the worker writes it |
| Who sees the dashboards | All 3PL staff; admins and supervisors only | **All 3PL staff** (`view_console`) |
| How far back | Since the warehouse's last reset; everything | **Since the last reset**, except the budget |

Made while building, without needing a decision:

- **Recharts 3.11.1**, pinned exactly, as approved in decision 0020. Bar charts only; one colour per exception type from a palette colour-blind readers can tell apart.
- **Briefing requests:** `dockhand.briefing_requests` (added by `dockhand_approver`, which may set only the 3PL and the requester's name from the login) and `dockhand.briefing_request_outcomes` (added by the worker as the recorder). Append-only. A new permission, `request_briefing`, for admins and supervisors.
- **One open request per 3PL**, so clicking cannot run up cost: FastAPI takes a transaction lock per 3PL (`pg_advisory_xact_lock`) while it checks, and the insert policy refuses a second open request even if the app's check were skipped. A request is also refused with no budget set or none left this month. The briefing run keeps its own limits (decision 0018).
- **The worker** writes open requests after carrying out decisions, oldest first, and records "Saved as BRF-…", or "Not saved" with how the run ended, or a fixed message if it failed (the error goes to the worker's log, never to the page).
- **Walls:** row-level security on `briefings`, both request tables and `ai_budgets`, visible only to the 3PL's own staff (a brand user never sees them). `instruction_versions` is readable by the web without a wall: each row is an agent's instructions, the same for every 3PL; the wall test lists it as an allowed exception next to the simulator's clock.
- **The budget counts the whole month**, before or after a reset, because money spent is spent; every other figure counts from the later of the month's start and the last reset.
- **Override rate:** rejected out of decided held actions; a dash with nothing decided, because no decisions is not the same as no overrides.
- **The briefing reset drops all three briefing tables in one statement:** the tables point at each other (a key one way, the insert policy the other), so dropping them one at a time fails.
- **Found while testing live:** old copies of the API and worker from step 2a were still running and answered with the old code; stop them before testing a new step.

## Consequences

- Every step of every run since the last reset can be read in the browser, with the model, the policy version and the exact instructions text, so a person can check why an agent did what it did.
- Staff see what the agents cost against the budget and how often people overrule them, per agent.
- A briefing costs about $0.10 and appears about 20 seconds after the click (live: BRF-000002, $0.107).
- The web server still never calls the model or changes the warehouse; the worker does both.
- Not yet: resolution time (nothing resolves an exception yet), live updates (pages poll), exporting the audit trail.
