# 5. Stop conditions and budgets

Code: [`src/dockhand/harness/budgets.py`](../../src/dockhand/harness/budgets.py), used by the loop in [`loop.py`](../../src/dockhand/harness/loop.py), with each 3PL's budget and the run records in [`src/dockhand/runs/`](../../src/dockhand/runs/). Tests: [`tests/test_budgets.py`](../../tests/test_budgets.py), [`tests/test_runs.py`](../../tests/test_runs.py).

## What it does

An agent keeps going until it decides it is done. A confused or stuck agent can loop, and every turn costs money and time. Stop conditions and budgets are the rules the harness enforces, in code, for when a run has to stop whether the agent is finished or not.

The need showed up while building the context manager: a run got stuck re-fetching the same ASN for 10 turns and ended with no answer, at $0.51 API-equivalent, when a normal run costs $0.12. Only the turn cap stopped it, and nobody was told what had happened.

It does four things:

1. **Limits every run**: turns, tokens, dollars and time.
2. **Winds down** a run that is close to a limit: one last turn, with no tools, for the agent's best answer.
3. **Hands off** a run that reaches a limit: the run stops and the harness writes a summary for a person.
4. **Enforces each 3PL's monthly budget**: a run cannot start when the month's budget is used up, and cannot spend more than what is left.

## How it works

### The limits

The limits are set by the business and enforced by the harness. Each 3PL's numbers live in Dockhand's `dockhand.ai_budgets` table. The harness only sees a `RunLimits` object and never decides the numbers itself. Demo values ([decision 0005](../decisions/0005-run-limits-and-monthly-budget.md)):

| Limit | Demo value | A normal receiving run (measured) |
| Turns per run | 6 (5 until decision 0037) | 4 (5 with `get_history` since decision 0037) |
| Turns per run | 5 | 4 |
| Tokens per run | 90,000 (60,000 until decision 0032) | 37,616 |
| Dollars per run (API-equivalent) | $0.30 ($0.20 until decision 0032) | $0.12 |
| Time per run | 120 s | 21 s |
| Wind-down starts at | 80% of tokens, dollars or time, or the last allowed turn | n/a |
| Monthly budget, demo 3PL | $5.00 | about 40 runs |

**Dollars** are what each call would cost with an API key, as reported by Claude Code. Nothing is billed on the subscription, but the limits mean the same thing now as they will with real money. **Tokens** count everything the model read or wrote, including cached tokens. Unlike dollars, a token count does not change when prices do.

### Where the checks sit in the loop

```mermaid
flowchart TB
    S["Turn begins"] --> V["Context manager builds the copy (a summary call, if any, is counted)"]
    V --> B{"Budget: room for this turn?"}
    B -->|"stop: month used up, or turns, tokens, dollars or time reached"| H["Stopped: harness writes the handoff"]
    B -->|"wind down: last turn, 80% used, or context could not be shrunk"| W["Add a harness note, offer no tools"]
    B -->|go| C["Model call, told how many seconds the run has left"]
    W --> C
    C --> R["Record the call's tokens and dollars"]
    R --> A{"Reply?"}
    A -->|"final answer"| D["Completed (final_answer, or wound_down after a last turn)"]
    A -->|"tool request on the last turn"| H
    A -->|"tool request, but that call used up a limit"| H
    A -->|"tool request"| T["Run the tool"]
    T --> S
```

1. **Before each turn**, the budget decides (`Budget.before_turn`):
   - **stop** if the 3PL's month is used up, or the run has reached its turns, tokens, dollars or time;
   - **wind down** if this is the last allowed turn, 80% of tokens, dollars or time is used, or the context manager reported a conversation it could not shrink to fit;
   - otherwise **go**.
2. **Wind down:** the loop adds a `HarnessNote` to the conversation ("Your budget for this run is nearly used up... give your best final answer now... say clearly what is unfinished") and offers the model **no tools**, so all it can do is answer. An answer then ends the run with stop reason `wound_down`, so a supervisor knows it was given under budget pressure. A tool request instead ends the run as stopped.
3. **After each model call**, its tokens and dollars are added to the run (`Budget.record`), along with any summary call the context manager made that turn. If the call itself used up a limit, its tool request is not run, since nothing would follow it.
4. **Time:** every model call is told how many seconds the run has left. The Claude Code client gives each attempt only that long, does not retry once the run's time is up, and raises `OutOfTime`, which stops the run with `time_limit`. Without this, one stuck call could take 3 attempts × 3 minutes. A timed-out call's whole process tree is ended, so the limit holds even when `claude`'s own child programs would keep the call open (see `02-model-client.md`).

### The handoff

A stopped run gets a summary written by the harness, not the model. There is no extra model call after a budget has run out, and the summary cannot fail. A real one from the demo:

```
Stopped: dollar limit ($0.05) reached, all that was left of the 3PL's monthly budget
after 2 turns, 8 s, $0.06 API-equivalent.
Task: Investigate exception EXC-000003: a receiving shortage for brand barkwell ...
Done so far: get_asn(ASN-000005), get_receipt(ASN-000005)
Not done: no proposal.
Needs: a person to review this exception.
```

`RunResult` now says how a run ended: `status` (`completed` or `stopped`), `stop_reason` (`final_answer`, `wound_down`, `turn_limit`, `token_limit`, `cost_limit`, `time_limit`, `context_limit`, `monthly_budget`, and from component 6 `tool_failures` and `model_error`), the `handoff` text, and the run's `tokens`, `cost_usd` and `seconds`.

Since component 9 a run can also be `paused` (`awaiting_approval`), and a run has **parts**: the part before a pause and the part after a person's decision. Each part has its own budget and its own ledger row. The part after a decision gets the 3PL's **resume limits** (`resume_max_*` in `ai_budgets`: 2 turns, 30,000 tokens, $0.10 and 60 seconds by default, decision 0013), still capped by the monthly budget. A run resumed after a crash gets what was left of its part's limits, and the crashed part is recorded with `stop_reason` `crashed`. If the crash interrupted an action, the resumed run stops at once with `interrupted` and a handoff (see `09-state-and-persistence.md`).

Since decision 0036 a run can also end `completed` with the stop reason `check_failed`: the agent answered, but its findings still didn't match the records after one correction turn (or no turn was left for it), so a person must check the answer (see `self-verification.md`).

Since component 10 a run can also end `completed` with the stop reason `handed_off`: a tool marked `ends_run` (the supervisor's routing tools) worked, so the run's job is done. The supervisor has its own small limits, 3 turns, 30,000 tokens, $0.08 and 60 seconds (decision 0014), still capped by the monthly budget.

### The monthly budget

```mermaid
flowchart TB
    E["Exception to investigate"] --> L["Ledger: the 3PL's limits, and this month's spending (sum of agent_runs)"]
    L --> B["Budget for this run: dollar limit = the smaller of the per-run limit and what is left of the month"]
    B --> R["Run, with every check above"]
    R --> W["Ledger: add one row with cost, tokens, turns and stop reason"]
```

`RunLedger` (in `dockhand/runs/`) reads the 3PL's row in `dockhand.ai_budgets` and adds up `dockhand.agent_runs` since the start of the calendar month (UTC). It gives the harness a `Budget` whose dollar limit is the smaller of the per-run limit and what is left of the month. When the run ends, the ledger adds one row: 3PL, brand, agent, subject, model, start and end time, status, stop reason, turns, tokens and dollars. Runs that are refused because the month is used up are recorded too, at no cost.

A 3PL without a budget row cannot start runs at all.

**Its own database user.** The ledger connects as `dockhand_recorder`. That user can read budgets, add run rows and read them back, but cannot change or delete a row, so `agent_runs` is an append-only ledger. It cannot see warehouse or knowledge data. The agents' `dockhand_agent` user still cannot write anything. Tests check both.

Set it up and check it:

```bash
uv run python -m dockhand.runs --reset   # creates the tables and the demo budget; deletes run records
uv run python -m dockhand.runs           # this month's spending, limits and recent runs
```

## Design decisions and tradeoffs

- **Wind down before cutting off.** Stopping mid-investigation throws away everything the agent worked out. One last turn without tools costs one call, and in the demo it still produced a sound proposal (EXC-000002, 3 turns, $0.10). The answer is marked `wound_down` rather than passed off as normal.
- **The harness writes the handoff.** A model-written summary reads better but costs another call after a cost limit was hit, and can fail. The wind-down already gives the model its chance to explain.
- **Limits from the business, enforcement in the harness.** `RunLimits` carries numbers; `ai_budgets` holds them per 3PL. Phase 5's settings page writes that table, and the harness code does not change.
- **API-equivalent dollars on the subscription.** They are the only cost figure available, and they keep the limits meaningful when the public demo moves to an API key.
- **The model interface now reports usage.** `Model` must have a `calls` list. A model that reported nothing would make cost limits meaningless, so this is required, not optional. Test fakes report zero.
- **A limit can be overshot by one call.** A call's cost is only known after it returns. The 80% wind-down usually prevents overshooting, but not when a limit is smaller than one call plus the margin. In the demo, a run capped at $0.05 by the monthly budget spent $0.06. Estimating a call's cost before making it would close the gap; the overshoot is at most one call (about $0.03 here).
- **Two runs at once can overspend the month by up to one run.** Both read the same remaining budget. Reserving a run's limit when it starts would fix it; the demo runs one at a time.
- **Turn limit 5, not 4.** The last allowed turn has no tools. A normal run answers on turn 4, so a limit of 4 would mark every normal run `wound_down`.
- **A context the context manager could not shrink starts a wind-down.** Component 4 sends an over-budget package and reports it; component 5 decides what to do. Sending ever-larger packages turn after turn is exactly the cost this component exists to stop.
- **Dockhand's first tables of its own.** `agent_runs` is also the start of the audit trail (component 8) and saved runs (component 9), which will add step-by-step detail.

## Demo runs

2026-12-08, Sonnet through the subscription, warehouse reset with `--seed 42 --steps 72`, knowledge loaded, ledger reset to $5.00:

| Run | Setup | Result | Used |
|---|---|---|---|
| EXC-000001, Kettle Ridge | Defaults | `completed (final_answer)`, 4 turns, same proposal as before | 37,616 tokens, 21 s, $0.12 |
| EXC-000002, Switchgrass | Context budget 1,500 tokens | Turn 3 over the context budget, so the last turn had no tools. `completed (wound_down)`, still proposing the recount and the brand report | 28,236 tokens, 18 s, $0.10 |
| EXC-000003, Barkwell | Monthly budget lowered to $0.27, $0.05 left | Run limit became $0.05. `stopped (cost_limit)` after 2 turns, handoff written | 17,813 tokens, 8 s, $0.06 |
| EXC-000004, Switchgrass | Month used up | `stopped (monthly_budget)` before any model call | 0 tokens, $0.00 |

## In short

Every run has limits on turns, tokens, dollars and time, set by the 3PL and enforced by the harness before every turn. Close to a limit, the agent gets one last turn with no tools to give its best answer, marked as such. At a limit, the run stops and the harness writes a handoff for a person without spending anything more. Every run's cost goes into an append-only ledger, and a 3PL whose monthly budget is used up cannot start another run.
