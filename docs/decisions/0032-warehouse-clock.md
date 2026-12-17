# 0032: The warehouse's clock in every task

## Context

A model has no clock. When a rule has a deadline, such as "claims must be filed within 9 days of delivery" or "tell the brand within one business day", the model compares the record's dates with whatever date it believes is today. Through Claude Code that is the computer's date.

The damage evals showed what goes wrong. Their trucks arrive on 1 December 2026 in simulated time. From 10 December in real time the agent refused carrier claims, saying for example "the 9-day filing window closed on 2026-12-10 and today is 2026-12-11". The damage evals fell to 4 of 7 on 2026-12-11 and 3 of 7 on 2026-12-15. The live demo has the same weakness: the simulator's clock runs at its own pace, so it rarely matches the real date.

In a real deployment the same mistake would mean an agent deciding a claim was too late, or not late, on a guess.

## Options

1. **Move the eval scenarios' dates to the real date.** Fixes the evals for a while, but they would break again as time passes, the scores would depend on the day they run, and the live demo would still be wrong.
2. **Tell the model in its instructions to ignore its own date.** It still has no date to use instead, and a prompt can't supply a fact.
3. **The harness states the warehouse's date and time in every task, from the warehouse's own clock.** Code reads the time from the system of record and adds it as a fact. The model never decides what "today" is.

## Choice

Option 3. `agents/clock.py` reads the warehouse's time (`simulator_clock.sim_time`, the simulator's clock; the real time when there is no clock row) and adds one sentence to the end of the task: "When this run started, the warehouse's date and time was Tuesday 2026-12-01 15:00 UTC. Use it, not your own sense of today's date, for every date and deadline." The weekday is there because some rules count business days.

Every agent gets it: `_run` in `agents/common.py` (every specialist and the briefing) and `route_message` (the supervisor). It isn't added to the knowledge search's query, so what is retrieved doesn't change. A resumed run keeps its original task, so it says when the run *started*.

The evals set the clock: each agent's loader moves the eval warehouse's clock to an hour after its scenario's events (`set_warehouse_clock` in `evals/setup.py`). Brand support and the briefing already happen at the start time and keep it.

At the same time, the damage agent's instructions stop naming the $50 minimum for a carrier claim (decision 0028's open item). They now say to claim when the damage reaches "the procedure's minimum for a claim" and the procedure's time limit hasn't passed. The number lives only in the 3PL's damaged goods procedure, so another 3PL's procedure can set its own.

### What the first eval run found, and two more changes

The first damage run with the clock (2026-12-16) scored 4 of 7, $1.15. The agent now reasoned from the warehouse's date ("delivered 2026-12-01, today is the same day"), and scenario 05, which had failed on the date, passed. Three failures were left, none about dates:

- **03: the value read as a unit price.** The task said "5 x SKU KRC-HOUSE-12 ($32.50) damaged"; the agent took $32.50 as one bag's price, valued the damage at $162.50 and claimed it. The task now says "5 units of SKU KRC-HOUSE-12 damaged, worth $32.50 in all". Rerun: passed.
- **01: the token limit.** Filing a claim takes 4 to 5 turns, and each damage turn resends about 17,000 tokens (instructions, 12 knowledge sections, the conversation). After three turns the run passed 48,000 tokens, 80% of the 60,000 per run, and wound down before the claim. It had used only $0.11 of its $0.20.
- **04: Opus and the dollar limit.** Damage worth more than the approval limit stepped up to Opus (decision 0027), about $0.07 a turn, and the run reached $0.20 after three turns. The part after an approval ($0.10) is too small for Opus as well.

The owner chose to raise the demo 3PL's run limits to **90,000 tokens and $0.30** (turns and time unchanged; these are also the defaults a new 3PL gets), and to turn off the damage agent's step up to Opus (`step_up_above_limit = false`): recording damage over the limit and every claim already wait for a person, so the stronger model buys little. Reruns of 01 and 04: both passed.

The full damage evals afterwards (2026-12-17): **7 of 7, 64 of 64 checks, $1.02**, 4.1 turns and 37 seconds on average, every run on Sonnet.

## Consequences

- Deadlines are judged by the warehouse's dates in the demo, the evals and, later, a real deployment. A real warehouse connector will supply the warehouse system's own clock.
- Eval scores no longer depend on the day the evals run.
- Acting runs have room again: the open concern from decision 0011 (inventory runs using all of $0.20) is eased by the same change.
- Every agent's task gains one sentence, so every agent's behaviour may shift slightly. Damage was rerun at once (results in `docs/evals.md`). The other agents' evals are to be rerun in January 2027, in the new budget month (the owner's choice; the December eval budget went from $15 to $18 for the damage runs).
- `dockhand_agent` already reads `simulator_clock`; no new access.
- The damage agent's instructions changed, so its instructions version (fingerprint) changed.
