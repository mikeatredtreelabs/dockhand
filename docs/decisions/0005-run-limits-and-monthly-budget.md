# 0005: Run limits and the monthly AI budget

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Component 5 (stop conditions and budgets) needs numbers for each run's limits and for each 3PL's monthly AI budget, and a way to know what a 3PL has spent this month. Measured normal receiving runs: 4 turns, 37,616 tokens, 21 seconds, $0.12 API-equivalent.

Development runs on the Claude subscription (decision 0003), so the only cost figure is what Claude Code reports a call would have cost with an API key.

## Options considered

**Limits.** First proposed: 10 turns, $0.50, 150,000 tokens and 5 minutes per run, with $25 a month. Mike found that too high for a demo. A second proposal (6 turns, $0.25, 3 minutes, $10 a month) was also lowered.

**Monthly budget.**

| Option | For | Against |
|---|---|---|
| Build now, with a run ledger | Completes component 5 as planned; starts the run record Phases 3 and 4 build on | Dockhand's first tables and a new database user |
| Later, with the event stream (Phase 3) | Smaller change now; everything recorded once, in one place | Phase 2 ends without a monthly budget |

## Decision

Per run: **5 turns, 60,000 tokens, $0.20, 120 seconds**; wind-down at 80%. (Raised on 2026-12-16 to 90,000 tokens and $0.30, decision 0032: a damage run that files a claim needs about 17,000 tokens a turn and wound down before the claim. Turns raised to 6 on 2026-12-17, decision 0037: the receiving agent's fourth lookup left no turn for a correction.) Monthly budget for the demo 3PL: **$5.00**. Set by Mike on 2026-12-08 ("10 turns at .50 is too high for me especially for a demo"; "make the limits even lower"); the token limit was set after measuring a real run.

They are just above a normal run: a limit of 4 turns would cut every normal run off on its answer turn (the last allowed turn has no tools), and a dollar limit of $0.15 would start the wind-down at $0.12, about what a normal run costs.

The monthly budget is built now, with a `dockhand.agent_runs` ledger and a `dockhand_recorder` database user that can only add and read run rows. Dollars are API-equivalent.

## Consequences

- Each 3PL's numbers live in `dockhand.ai_budgets`; Phase 5's settings page will write them. A 3PL without a row cannot start runs.
- A run whose costs grow (a longer investigation, a pricier model) will start winding down. Raising the numbers is a data change, not a code change.
- A limit can be overshot by one model call, and two simultaneous runs can overspend the month by up to one run (see `docs/harness/05-stop-conditions-and-budgets.md`).
- When the public demo moves to an API key, the same limits apply to real money.
