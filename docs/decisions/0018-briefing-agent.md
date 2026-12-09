# 0018: The operations briefing agent

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

The operations briefing agent is the last Phase 4 agent (decision 0015): a daily summary of open exceptions, risks and agent performance, read only. It is the first agent that works on a whole 3PL rather than one exception or message, and the first that reads Dockhand's own records (the run ledger and approvals) rather than only the warehouse's. Four choices needed the owner.

## Options considered

| Question | Options | Choice |
|---|---|---|
| When it runs | On demand by a command, saved for the console; on a schedule | **On demand, saved** (`python -m dockhand.briefing`, `dockhand.briefings`) |
| Who does the arithmetic | Code counts and the model explains; the model reads rows and counts | **Code counts, the model explains** |
| Resolution time | Report it; leave it out | **Leave it out:** nothing resolves an exception yet. Report "not yet worked", "worked by an agent" and "waiting for a person" instead |
| Evals now | About 5 scenarios within the $0.53 left in December; wait for January | **Now, within $0.53** |

Made while building, without needing a decision:

- **A warehouse run.** `run_warehouse_agent` (agents/common.py) runs an agent with the scope set to the 3PL alone, no brand, and no acting user, approval queue or knowledge search. `AgentDefinition.works_on` (`exception`, `message` or `warehouse`) replaces telling message runs apart by `exception_type is None`. A warehouse run is not checkpointed: it only reads and cannot pause.
- **Two tools, both `read`, taking no input:** `get_open_exceptions` and `get_metrics` (tools/briefing.py). Both refuse a run scoped to one brand.
- **Column-level read access for `dockhand_agent`** to `agent_runs`, `ai_budgets`, and the number and time columns of `approval_requests`, `approval_decisions`, `message_routes` and `escalations`, plus `simulator_clock`. Never `tool_input`, reasons, briefs, approver names or notes, reply bodies, events or checkpoints. The exception query reads only the number fields of `details`, never a dispute's complaint.
- **`simulator_clock.reset_at`.** Resetting the warehouse restarts its numbers, but the ledger keeps its runs: on the demo database on 2026-12-08, three ledger runs about "EXC-000005" were about a damage exception from an earlier warehouse. The clock now records the real time of the last reset, and the briefing leaves out Dockhand records from before it. Per-agent figures cover the calendar month, or since the last reset if later; the budget always counts the whole month.
- **The work states and order:** waiting for a person (a pending approval, or a run a limit stopped), worked by an agent (a finished run), not yet worked (no run since the reset). `needs_attention` puts waiting first (oldest first), then unworked short picks whose order is past ship-by, then unworked by value. Agents to watch: a stopped run, or at least half of two or more decided actions rejected.
- **Saving:** `dockhand.briefings` (briefing/schema.sql), written by the recorder after a finished run: the text, the findings, and the figures taken from the tools' results in the run's own conversation. `python -m dockhand.runs --reset` puts the table back.
- **Evals:** 5 scenarios that describe a whole day (exceptions with states, late orders, unrouted messages, agent history). Setup writes runs and approvals into the eval ledger at $0 with the model name `eval-setup`, and deletes the previous scenario's. The scenario frame's `brand` is now optional. The runner empties the approval queue before setup instead of after, so setup's approvals survive.

## Decision

The four choices above, approved by Mike on 2026-12-08; the rest made while building.

## Consequences

- Briefing evals: 5 of 5, 34 of 34 checks, $0.47 (about $0.09 each). December's eval budget has about $0.06 left.
- A briefing costs about $0.10 and takes about 15 seconds, 3 turns.
- The agent user can now see the `dockhand` schema. Each tool filters by `threepl_id`, as warehouse tools do; row-level security in Phase 5 will enforce it in the database.
- Adding a figure to the briefing means changing the tools' code, not the instructions.
- Existing local databases need `simulator_clock.reset_at` and the new grants. `python -m dockhand.warehouse --reset` adds the column; `python -m dockhand.runs --reset`, `python -m dockhand.approvals --reset` and `python -m dockhand.messages --reset` add the grants. To keep data instead, apply the `ALTER TABLE` and `GRANT` statements from the schema files by hand, and set `reset_at` to the real time of the last warehouse reset.
- Phase 4's eight agents are all built. Component 10 and the agents are done; Phase 5 is next.
