# 0013: State and persistence (component 9)

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Component 9 saves a run so it can pause for a person's approval and carry on later, or survive a crash. Until now a held action ended the run: approving it ran the action, but the agent never heard the outcome. Acting inventory runs already use nearly all of their 5 turns and $0.20 before they reach the hold (decision 0011), so a resumed run needs a budget from somewhere. Three choices needed the owner.

## Options considered

| Question | Options | Choice |
|---|---|---|
| Budget after a decision | A small allowance of its own; one limit for the whole run, raised (about 7 turns, $0.30); today's limits, so resumed runs often stop with a handoff | **A small allowance of its own:** 2 turns, 30,000 tokens, $0.10, 60 seconds by default, stored per 3PL in `ai_budgets` (`resume_max_*`). The first part's limits are unchanged; a run with an approval costs at most about $0.30 |
| After a rejection | One last turn with no tools; carry on with tools | **No tools.** The agent writes up the outcome and next steps; a person's "no" cannot turn into the agent trying something else |
| Crash recovery | A manual `runs resume` command; automatic on the next agent start; leave crashes for later | **A manual command,** and `runs` lists stuck and paused runs. An action interrupted by a crash is never redone: the run stops with a handoff |

Made while building, without needing a decision:

- A checkpoint after every step, each a new row in `dockhand.run_checkpoints` (append-only, written by `dockhand_recorder`), holding the full conversation. Not rebuilt from the event stream, because events cap tool results at 4,000 characters.
- The loop decides its next step from the conversation's last entry: a tool call with no result means run that tool.
- A run counts as crashed once its newest checkpoint is `running` and older than its time limit plus 60 seconds.
- A run has parts. Each part has a ledger row (`agent_runs.part`, `UNIQUE (run_id, part)`, status `paused` allowed), and the cost report counts a run once.
- A resumed part saves its first checkpoint before anything else; the table refuses a duplicate (run, part, step), so only one resume can start.
- On resume, the 3PL and brand are worked out again from the exception record and must match the checkpoint and the approval request.
- New events: `run_paused` and `run_resumed`. A resumed part's events carry on the run's numbering.
- The inventory agent's `action_status` is now `done`, `rejected` or `not_taken` (no more `awaiting_approval`). Evals approve a paused run as a supervisor would (approver "eval") and score the finished run; answer keys can say `adjustment = "approved"`.

## Decision

The choices above, approved by Mike on 2026-12-08.

## Consequences

- The Phase 4 demo's core works from the command line: an exception is worked, paused for approval, approved later, and completed. Approving from a phone waits for the console (Phase 5) and will call the same resume code.
- Pausing saves money: part 1 stops at the hold instead of spending a turn writing "waiting for approval". Live: part 1 $0.13, part 2 $0.04, against $0.17 to $0.19 for a held run before.
- Checkpoints hold full tool results, so each row carries its 3PL and brand. Row-level security, when built, must cover `dockhand.run_checkpoints`.
- Checkpoints grow by about 10 rows per run. Pruning old ones is left for later.
- Existing local databases need the new table and columns (fresh setups get them from `python -m dockhand.runs --reset`).
