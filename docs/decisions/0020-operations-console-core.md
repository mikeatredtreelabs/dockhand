# 0020: The operations console's core: queue, approvals and the worker

- **Status:** Accepted
- **Date:** 2026-12-09

## Context

Phase 5 step 2 is the operations console (decision 0019): exceptions queue, approvals, audit trail, dashboards and briefings. Approving from the console must carry on the paused agent run, which calls the model and takes up to a minute. Four choices needed the owner.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Size | One pull request; two (2a: web app, sign-in, queue and approvals; 2b: audit trail, dashboards, briefings) | **Two** |
| Carrying on after a decision | A separate worker; inside the web request | **A separate worker** (`python -m dockhand.worker`) |
| Who may approve | By role; by role plus dollar caps per role now | **By role**; dollar caps can come with tenant admin (step 4) |
| Charts (2b) | Hand-made bars with Tailwind and SVG; Recharts | **Recharts** (approved library, added in 2b) |

Made while building, without needing a decision:

- **Libraries for the web app**, pinned to exact versions at least two weeks old: `next` 16.4.6, `react` and `react-dom` 19.3.1, `tailwindcss` and `@tailwindcss/postcss` 4.3.5, `postcss` 8.5.33, `typescript` 6.0.3 (TypeScript 7 is newer than this Next.js release line), and React and Node type definitions. All are covered by decisions 0001 and 0019.
- **A decision desk:** `dockhand_approver` can add a decision (`approval_number`, `decision`, `decided_by`, `note`) and read requests and decisions, behind row-level security. Its insert policy accepts only a request it can see.
- **Role table:** `DECIDE_PERMISSION_BY_TOOL` in `accounts/roles.py`. Warehouse actions need `decide_approvals` (admin, supervisor); brand replies, credits and escalations need `decide_brand_matters` (admin, supervisor, account manager). An unlisted tool can be decided by nobody.
- **Split approve:** `approvals/store.py` now has `run_approved` (run an approved call once, record the outcome; if the policy has since forbidden the tool, nothing runs and the outcome says so) and `still_allowed`. The command line's `approve` uses both, unchanged.
- **Worker:** carries out decisions that are approved with no outcome, or whose run's newest checkpoint is still paused on them, oldest first, every 5 seconds; one at a time (advisory lock 20020).
- **Walls on Dockhand's tables:** row-level security on `agent_runs`, `run_events`, `approval_requests`, `approval_decisions` and `approval_outcomes`, with `harness_scoped` policies for the recorder and agent users. A test checks that every table the web users can read has row-level security, except `simulator_clock`.
- **The `tenancy` schema:** `tenancy.web_can_see` and the two web roles moved to `src/dockhand/tenancy.sql`, created (if missing) before every reset. A function in the warehouse schema would have taken every policy that uses it down with it on a warehouse reset.
- **"Done" means the run moved on:** a decided request shows "carrying out" until its call has an outcome (or it was rejected) and its run has ended or paused again after resuming. Found live: an earlier version said "done" as soon as the run started resuming.
- **Security headers in Next.js:** a Content Security Policy (scripts, styles and data only from the site; no framing), `nosniff`, `DENY` framing, `no-referrer`. CI runs `npm audit` for high-severity issues, a type-check and a production build.
- **Next.js agent rules off:** Next.js 16.4 writes an `AGENTS.md` into `web/` on start; `agentRules: false` keeps the root `AGENTS.md` the only rule file.
- **The demo database** was migrated in place (tenancy schema, new policies, decision desk) to keep its history.

## Decision

The console records decisions only. A separate worker runs approved calls as the acting user and carries on paused runs, so the web server never changes the warehouse or calls the model. Who may decide is set per tool by role in `accounts/roles.py`; which 3PL's requests someone can see and decide is enforced by row-level security on Dockhand's own tables.

## Consequences

- Approving from a phone returns at once; the agent's closing answer appears a few seconds later.
- The worker must be running for decisions to be carried out; until it runs, they wait safely.
- If the worker dies between running a call and saving its outcome, the next pass runs it again; the acting tools refuse repeats, except a recount request.
- Dollar caps per role, and per-tenant changes to the role table, wait for tenant admin (step 4).
