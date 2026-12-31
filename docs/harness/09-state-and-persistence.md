# 9. State and persistence

Code: [`src/dockhand/harness/state.py`](../../src/dockhand/harness/state.py) (the saved state), saved from the loop in [`loop.py`](../../src/dockhand/harness/loop.py); stored in [`src/dockhand/runs/checkpoints.py`](../../src/dockhand/runs/checkpoints.py); resumed by [`src/dockhand/agents/resume.py`](../../src/dockhand/agents/resume.py). Tests: [`tests/test_state.py`](../../tests/test_state.py). Decision: [0013](../decisions/0013-state-and-persistence.md).

## What it does

Before this component, a run that hit an action needing a person's approval saved the request, wrote "waiting for APR-000001" and **ended**. Approving it later ran the action, but the agent never heard about it, so nobody closed the loop. And a run whose program crashed was simply lost.

Now the harness saves a run's **state** after every step: the conversation so far, the instructions the model read, what the run has used, and its error counters. Each saved copy is a **checkpoint**. With checkpoints a run can:

- **Pause.** A tool call held for a person stops the run with status `paused`. The waiting time doesn't count against its time limit.
- **Resume after a decision.** Approving or rejecting the call carries on the same run. The decision becomes the answer to the held call, and the agent writes its final answer knowing what happened.
- **Resume after a crash.** A run that died partway carries on from its last checkpoint.

Resuming is simpler than it sounds because the model remembers nothing between calls anyway: the loop already sends the whole conversation every turn (component 1). Carrying on means loading the saved conversation and asking the model again. There is no session to restore anywhere else.

```mermaid
flowchart LR
  R["Run in progress"] -->|"after every step"| CP[("run_checkpoints<br/>append-only")]
  R -->|"call held for a person"| P["Paused"]
  P -->|"approve or reject,<br/>hours later"| RES["Resume from<br/>the newest checkpoint"]
  CRASH["Crash"] -.->|"runs resume R-..."| RES
  CP --> RES
  RES --> DONE["Agent finishes:<br/>final answer"]
```

## How it works

### The state and where it is saved

`RunState` (harness/state.py) holds everything the loop needs to carry on: the run id, which **part** of the run this is (1, then one more each time it resumes), the checkpoint's step number, the status (`running`, `paused` or `ended`), the system prompt as the model read it (including the knowledge retrieved at the start), the task, the full conversation, this part's limits and use, error handling's counters, how many events the run has recorded, for a paused run the approval request it waits for, and the labels of the knowledge excerpts the run was given (`sources`, so a resumed run's cited sources are checked against them; decision 0042).

The loop calls a `checkpoint` function with the state after every step, the same way it hands events to sinks (component 8). The agents pass one that inserts a row into `dockhand.run_checkpoints`, with the run's 3PL, brand, agent and exception in their own columns. Every save is a new row, written by the `dockhand_recorder` user, which can add rows but never change or delete them. The newest row of a run is its state. A failed save is logged and the run goes on, like a failed event; that run just cannot resume from that step. The operations briefing is not checkpointed (decision 0018): it only reads and can never pause, so a crashed one is simply run again.

**Why not rebuild a run from the event stream?** Events cut tool results at 4,000 characters (decision 0012). To carry on, the model must see exactly what it saw before, so the checkpoint keeps the whole conversation.

### The loop reads its position from the conversation

The loop now looks at the last entry of the conversation to decide what to do:

- a tool call with no result yet: run that tool (after the permission hook);
- anything else: ask the model for the next action.

That one rule is what lets a resumed run pick up exactly where it stopped, whatever stopped it.

### Pause and resume, step by step

```mermaid
sequenceDiagram
  participant A as Agent run
  participant H as Permission hook
  participant DB as Dockhand database
  participant P as Person
  A->>H: create_adjustment -20 (worth $460)
  H->>DB: save approval request APR-000002
  A->>DB: checkpoint, status paused
  Note over A: the run stops and its clock stops
  P->>DB: approve APR-000002
  DB->>DB: run exactly the recorded call (component 7)
  DB->>A: load the newest checkpoint, add the decision as the call's answer
  A->>A: model writes the final answer
  A->>DB: checkpoints, events, ledger row for part 2
```

1. **The hook holds a call** (component 7) and saves the approval request. It tells the loop the request's number, and the loop pauses there: it emits `run_paused`, saves a checkpoint with status `paused`, and returns a result with status `paused`. The held call stays the last entry of the conversation, unanswered. The ledger gets a row for part 1.
2. **A person decides** with `python -m dockhand.approvals approve` (or `reject`), or in the operations console. Approving still records the decision first and then runs exactly the recorded call, as before. From the console, the decision is only recorded, and the worker (`python -m dockhand.worker`) runs the call and carries on the run (decision 0020, `docs/product/operations-console.md`).
3. **The run resumes** (agents/resume.py). The approval request carries the run's id, so the newest checkpoint is found and checked: it must be paused on this very request, and belong to the same 3PL, brand and exception. The scope is worked out again from the exception record, as when the run started, and must match too. The brand support agent works a brand's message rather than an exception, so its scope is worked out from the message record the same way (decision 0017).
4. **The decision becomes the answer to the held call**: *"A person (Dana Ruiz) approved approval request APR-000002, and the harness ran exactly the call you asked for. The tool returned: ..."*, or for a rejection, what was rejected, the person's note, and that no tools are available.
5. **This part gets its own small budget** (decision 0013): the 3PL's resume limits, 2 turns, 30,000 tokens, $0.10 and 60 seconds by default, still capped by the monthly budget. After an approval the agent keeps its tools, so it can check its work. After a rejection it gets **no tools**: one answer, so a person's "no" can never turn into the agent trying something else.
6. **One run, one trace.** The resumed part keeps the run id, and its events carry on numbering where the last part stopped, starting with `run_resumed` (who decided, and this part's limits). The ledger gets a row for part 2.
7. **A resumed part can pause again.** The damage agent can be held twice in one run: recording damage worth more than the limit, then the carrier claim, which always needs a person (decision 0015). Each pause and resume repeats steps 1 to 6, with the same run id, so one run can have three parts. No harness change was needed for this; the eval runner approves pauses in a loop.

### Resuming after a crash

```mermaid
flowchart TD
  S["runs resume R-..."] --> A{"Newest checkpoint?"}
  A -->|"none, ended or paused"| NO["Refused, with the reason"]
  A -->|"running, but saved recently"| WAIT["Refused: it may still be working"]
  A -->|"running and quiet past its time limit"| L["Record the crashed part in the ledger"]
  L --> Q{"Last entry?"}
  Q -->|"a read tool with no result"| REDO["Do the read again, carry on"]
  Q -->|"an action with no result"| HO["Stop with a handoff:<br/>a person checks the warehouse"]
  Q -->|"anything else"| GO["Ask the model, carry on"]
```

- **When a run counts as crashed.** Its newest checkpoint still says `running`, and it is older than the run's time limit plus a minute. Before that it may still be working. `python -m dockhand.runs` lists unfinished runs: paused ones with the request they wait for, and crashed ones with the command to resume them.
- **The crashed part is recorded first.** It never reached the ledger, so a row is added with status `stopped`, reason `crashed`, and what it had used by its last checkpoint. The month's spending stays right, give or take a model call that was under way when it died.
- **It carries on with what was left** of that part's limits.
- **An interrupted action is never redone.** If the run died after asking for a tool that changes the warehouse but before recording its result, the harness cannot tell whether the change happened. It stops with a handoff telling a person to check before doing it again. A read is harmless, so it is done again. (The adjustment tool also refuses to apply the same count twice, so this is a second lock, not the only one.)

### Only one resume at a time

A resumed part saves its first checkpoint (part N+1, step 1) before anything else happens. The table refuses a second row with the same run, part and step, so if two people approve at the same moment, or `runs resume` is typed twice, only one carries on and the other is told the run is already being resumed. (Approving the same request twice was already refused by the approval tables.)

### A real run

The inventory agent on EXC-000037 (2026-12-08). The first run requested a recount; the simulator's recount confirmed 20 units missing ($460, over the $200 limit). The second run, traced with `python -m dockhand.events trace R-0c518798a291`, shortened:

```
  19.3 s  tool_requested       create_adjustment {"change": -20, "location": "C-01-01", ...}
  19.3 s  approval_requested   APR-000002 for create_adjustment
  19.3 s  permission_decision  approval (create_adjustment: act_within_limits, $460.00): ...
  19.3 s  run_paused           waiting for a person: APR-000002 (create_adjustment); this part used 4 turns, $0.13
  27.2 s  run_resumed          part 2: APR-000002 approved by Dana Ruiz
  37.1 s  model_call           turn 1: 13,617 tokens, $0.045, 8.5 s
  37.1 s  run_ended            completed (final_answer), 1 turns, 13,617 tokens, $0.04, 10 s
```

ADJ-000003 took the shelf from 509 to 489, and the final answer said the adjustment was made after Dana Ruiz approved APR-000002, and that Barkwell still had to be told. The pause also saved money: part 1 ended at the hold after 4 turns ($0.13) instead of spending a fifth turn writing "waiting for approval", and part 2 cost $0.04.

### Setting up

`python -m dockhand.runs --reset` creates the checkpoint table and the resume limits with the rest of the run tables. A database set up before this component needs `dockhand.run_checkpoints`, the four `resume_max_*` columns on `ai_budgets`, and the `part` column on `agent_runs` (with `UNIQUE (run_id, part)` instead of a unique `run_id`, and `paused` allowed as a status). A reset creates them but deletes the run records.

## Design decisions and tradeoffs

- **A checkpoint after every step, append-only** (decision 0013). Simple, and like every other Dockhand record it can't be rewritten. The cost is size: each row holds the whole conversation, about 10 rows of up to 50 KB per run. Saving only what changed would be smaller but harder to read and to trust. Old checkpoints of finished runs could be pruned later; the events and ledger keep the history.
- **The loop doesn't know about databases.** It calls a function with the state, as it does for events. Tests pass a list's `append`.
- **The conversation decides the next step.** No separate "where was I" flag that could disagree with the record.
- **A small separate budget after a decision** (decision 0013), from the 3PL's settings. Acting runs used nearly all of the first part's budget, so carrying it over would leave nothing to finish with. A run with an approval costs at most about $0.30.
- **No tools after a rejection** (decision 0013). Enforced by giving the model no tools, not by asking it to stop.
- **Crash recovery by command, not automatic** (decision 0013). A person sees the stuck run and decides. Automatic restarts can come with hosting, when there is a background worker to run them.
- **Never redo an interrupted action.** Doing it twice is worse than asking a person.
- **Scope checked again on resume.** A checkpoint is trusted harness data, written only by the recorder user, but the 3PL and brand are still worked out from the exception record and must match, and an approval must match its run.
- **The supervisor's routing runs have no checkpoint** (component 10). A routing run is one or two turns; after a crash, routing the message again is simpler, and only one route per message can ever be recorded.
- **Without a checkpoint function, a held call is only described to the model**, as in Phase 3. Tests that don't use the database work as before.

## In short

The harness now saves a run's state after every step: the full conversation, the instructions the model read, what the run has used. A tool call held for a person pauses the run; approving or rejecting it carries on the same run, with the decision as the answer to the held call and a small budget of its own, and after a rejection the agent can only write up the outcome. A run that crashed carries on from its last checkpoint with a command, but an action interrupted by the crash is never redone: a person checks first. It works because the model has no memory: resuming is just sending the saved conversation again.
