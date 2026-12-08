# 0006: Error handling limits

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Component 6 (error handling) retries failures that may pass and stops runs that cannot usefully continue. Each of those needs a number. Retries make a run slower, and a repair turn after an unusable model reply is a real model call (about $0.03 for the receiving agent). Run limits are kept low for the demo (decision 0005).

## Options considered

| Setting | Lower | Suggested | Higher |
|---|---|---|---|
| Tries per tool on a temporary failure | 1 (no retry: every blip reaches the agent) | 3, pauses 0.5 s and 1 s | 5 (a dead system costs several seconds per call) |
| Time limit per warehouse query | 2 s (risks cancelling a normal query) | 5 s | 30 s (a hung query uses a quarter of the run's time) |
| Tool errors in a row before stopping | 2 (an agent fixing its input once is stopped) | 3 | 5 (up to 5 turns, the whole run, on a dead tool) |
| Pauses between model retries | none (as before) | 2 s, then 4 s | longer (eats the 120 s run limit) |
| Repair turns after an unusable reply | 0 (stop at once) | 1 per run | 2 or more (each costs a model call) |

Also considered: a fault switch for the demo, or showing failure recovery only in tests.

## Decision

The suggested column, approved by Mike on 2026-12-08, and a `--fault TOOL:flaky|down` switch on the receiving agent's command line. The numbers are harness settings in `ErrorPolicy` (errors.py) and `ClaudeCodeModel.retry_delays`, not per-3PL business settings: they describe how hard the harness tries, not how much a 3PL is willing to spend.

## Consequences

- A tool that is down adds about 1.5 s to a run before the agent is told; a model that is down adds about 6 s of pauses plus the failed tries. Both stay inside the run's time limit.
- A repair turn uses one of the run's 5 turns and its dollars; the budget still decides whether it can happen.
- Two new stop reasons, `tool_failures` and `model_error`, appear in the ledger and handoffs.
- If these settings ever need to differ by 3PL (for example a 3PL with a slow warehouse system), `ErrorPolicy` can be read from the 3PL's settings the way `RunLimits` is.
