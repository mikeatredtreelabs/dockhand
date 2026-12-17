# 0028: Agent instructions written for any 3PL

## Context

Every agent's instructions began "You are the … agent for Red Clay Fulfillment", and brand support was told to sign replies "Red Clay Fulfillment". Red Clay is the only 3PL whose warehouse the simulator runs, so this never showed. But Dockhand is multi-tenant: with a second active 3PL, its agents would be told they work for Red Clay, and its brands would get replies signed with another company's name. Isolation was never at risk (a run's scope comes from the database record, not from the instructions), but the instructions were tenant data written into code.

## Options

1. **One copy of the instructions per 3PL.** Simple to read, but every new 3PL needs a code change, and fixes must be made eight times per 3PL.
2. **Generic wording with no name** ("you work for a 3PL"). Works, but a reply to a brand must be signed with the 3PL's name.
3. **Instructions written once, with a blank for the 3PL's name, filled in from the 3PL's record when a run starts.** Anything else that differs by 3PL (procedures, thresholds, limits) comes from its knowledge base and settings, which already exist per 3PL.

## Choice

Option 3. `THREEPL_NAME = "{threepl_name}"` and `instructions_for(instructions, conn, threepl_id)` in `agents/common.py` fill the blank from `warehouse.threepls`; `_run` (every specialist) and `route_message` (the supervisor) call it before fingerprinting, saving and running. A test checks that every agent's instructions contain the blank and name no 3PL.

## Consequences

- One agent definition serves every tenant; a new 3PL needs no code change.
- The audit trail records the text this 3PL's agent was actually given: its fingerprint and full text in `dockhand.instruction_versions`. Each 3PL therefore has its own instructions version, and every existing version changes once.
- `dockhand_agent` can now read `threepls` (id and name only). The harness reads it; no tool does. Every other warehouse table was already readable by that user.
- A resumed run keeps the system prompt it was saved with, so runs paused before this change resume unchanged.
- For Red Clay the filled-in text is word for word what its agents had before, so their behaviour is unchanged and no evals needed rerunning.
- **Done in decision 0032:** the eval dates were fixed by stating the warehouse's clock in every task, and the $50 moved out of the damage agent's instructions. What this said before: the damage agent's instructions still said to claim from the carrier only when the damage is worth $50 or more. That number belongs to the 3PL's damaged goods procedure (which states it too), not the instructions. Moving it changes the agent's behaviour, so it needs the damage evals, and those fail at the moment for another reason: the scenarios' trucks arrive on simulated dates the model compares with the real date, so after 9 days it thinks the claim window has closed. Fix the eval dates first, then move the threshold.
