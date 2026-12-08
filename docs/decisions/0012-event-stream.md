# 0012: The event stream (component 8)

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Component 8 records every step of a run, for the audit trail, traces and cost dashboards (Phase 3). Three choices needed the owner: when events are saved, how much of a tool's result to keep, and what to deliver for the dashboard before the operations console exists (Phase 5).

## Options considered

| Question | Options | Choice |
|---|---|---|
| When events are saved | All at once when the run ends, with the ledger row (simpler; a run that fails partway leaves no steps); each as it happens (about 20 small inserts per run) | **As they happen.** Survives a failure partway through, allows a live view later, prepares component 9 |
| How much of a tool result to keep | The input and the result's size only (no warehouse data in Dockhand's tables, but the trail cannot show the evidence); the full result, capped | **The full result, capped at 4,000 characters.** The audit trail shows what the agent based its decision on |
| Dashboard in Phase 3 | Terminal commands; also a generated web page; wait for Phase 5 | **Two terminal commands**, `events trace` and `events costs`, reading the tables a web dashboard will use |

Made while building, without needing a decision:

- A short run id (`R-` and 12 hex characters) made when the run starts, shared by its events, its ledger row (`agent_runs.run_id`, unique) and its approval requests.
- Instructions and the policy file are recorded by fingerprint (the first 12 characters of a SHA-256 hash); each version of an agent's instructions is saved once in `dockhand.instruction_versions`.
- Events, instruction versions and the ledger are written by the existing `dockhand_recorder` user, append-only. No new database user.
- A sink that fails is logged and skipped; the run goes on.
- Errors are recorded by type name only.

## Decision

The choices above, approved by Mike on 2026-12-08.

## Consequences

- Every run, in the demo and in evals, now leaves a complete, append-only record in its own database.
- Dockhand's tables hold copies of warehouse data the agents read (never customer names). Row-level security, when built, must cover `dockhand.run_events` too.
- The run ledger's table gained a column, so existing local databases need it added (fresh setups get it from `python -m dockhand.runs --reset`).
- The operations console (Phase 5) can show traces, costs and override rates from these tables without changing the harness.
