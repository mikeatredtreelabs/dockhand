# 8. Event stream

Code: [`src/dockhand/harness/events.py`](../../src/dockhand/harness/events.py) (the stream), emitted from the loop in [`loop.py`](../../src/dockhand/harness/loop.py); saving and reading in [`src/dockhand/events/`](../../src/dockhand/events/); tables in [`runs/schema.sql`](../../src/dockhand/runs/schema.sql). Tests: [`tests/test_events.py`](../../tests/test_events.py). Decision: [0012](../decisions/0012-event-stream.md).

## What it does

Before this component, a run left one row in the run ledger (how it ended, what it cost) and printed its steps to the terminal, where they were gone once the window closed. The **event stream** records every step of every run as it happens: each model call, tool request, permission decision, tool result, approval request, harness note, and how the run ended, with tokens, cost and time.

An **event** is one small record of one step: what happened, when, in which run, with its details. The events of a run, kept for good, are its **audit trail**: anyone can later see exactly what the agent saw, asked for, was allowed to do and did. Laid out as a timeline they are a **trace**. Added up, they are the cost and override reports.

```mermaid
flowchart LR
  L["Agent loop<br/>(hook, context, error handling)"] -->|"emit(event)"| S["EventStream<br/>(one per run)"]
  S --> M["In memory:<br/>RunResult.events"]
  S -->|"a sink"| D[("dockhand.run_events<br/>append-only")]
  D --> T["events trace RUN_ID"]
  D --> C["events costs"]
  D -.-> A["Audit trail and dashboards<br/>(console, Phase 5)"]
```

## How it works

### The events

| Event | Emitted when | Main details |
|---|---|---|
| `run_started` | The run begins (by `agents/common.py`) | Agent, exception, 3PL and brand, model, **instructions version**, **policy version**, tools, limits, the task |
| `knowledge_retrieved` | The knowledge search ran | The sections found, or that the search failed |
| `model_call` | Every model call, including summaries of earlier turns | Purpose (`turn` or `context`), turn, tokens in, out and cached, cost, time; since model routing, the **model** that answered and the client's own cost figure beside the harness's |
| `model_routed` | Right after `run_started`, when the run's model comes from the routing policy ([model routing](model-routing.md)) | Tier, model, effort, the rule that chose it and why, whether it started a tier up, whether it may escalate, the routing policy's fingerprint |
| `model_escalated` | A struggling run moved up a tier ([model routing](model-routing.md)) | From and to (tier and model), why (`unusable_reply` or `model_unreachable`) |
| `harness_note` | The harness told the model something | Why (`wind_down` or `repair`) and the text |
| `tool_requested` | The model asked for a tool | Turn, tool, input |
| `permission_decision` | The permission hook decided (component 7) | Outcome, rule, reason, the value it measured |
| `tool_retry` | A tool failed in a way that may pass (component 6) | Try number and the kind of error (its type name only) |
| `tool_result` | A tool finished, or the hook answered instead | Whether it ran, error or not, time, the result up to 4,000 characters |
| `approval_requested` | A held call was saved (component 7) | The request number |
| `run_paused` | The run paused for a person's decision (component 9) | The request, and what this part used |
| `run_resumed` | The run carried on after a decision or a crash (component 9) | The part, who decided, this part's limits, the decision as the agent got it |
| `handed_off` | The supervisor's route was checked and the specialist's run is starting (component 10). Saved after the supervisor's `run_ended` | The specialist, the exception, the specialist's run id |
| `handoff_refused` | The exception the supervisor chose failed the harness's second check (component 10) | The exception, the reason |
| `message_routed` | The supervisor ended without a route, so the harness sent the message to a person (component 10) | The reason |
| `run_ended` | The run finished, however it ended | Status, stop reason, turns, tokens, cost, time, the answer and findings |

### One run's stream, step by step

```mermaid
sequenceDiagram
  participant C as common.py
  participant L as Loop
  participant H as Permission hook
  participant S as EventStream
  participant DB as run_events (recorder user)
  C->>S: run_started (run id, instructions and policy versions)
  S->>DB: insert
  L->>S: knowledge_retrieved
  loop each turn
    L->>S: model_call
    L->>S: tool_requested
    L->>H: before_tool
    L->>S: permission_decision
    L->>S: tool_result (capped at 4,000 characters)
  end
  L->>S: run_ended
  Note over S,DB: each event is inserted as it is emitted
```

1. **A run id from the start.** `EventStream()` makes an id such as `R-56c5b26c7190`. The run's events, its ledger rows and any approval request it makes all carry it, so an approval in the queue links to the run that asked for it. A run that pauses and resumes (component 9) keeps its id, and the resumed part's events carry on the numbering, so one run is one trace.
2. **`run_started` records what the run ran on.** The instructions version is a **fingerprint** of the agent's instructions as this 3PL's agent was given them (its name filled in, decision 0028), so each 3PL has its own version: a hash, so the same text always gives the same 12 characters and any change gives different ones. The full text is saved once per version in `dockhand.instruction_versions`, so a run from months ago can be checked against exactly what that agent was told. The policy file gets a fingerprint the same way.
3. **The loop emits each step** right where it happens. Model calls are recorded in the same place they are counted against the budget, so the event stream and the budget never disagree.
4. **Sinks decide where events go.** A sink is a function called with each event. Every stream keeps its events in memory (`RunResult.events`); with a ledger, `agents/common.py` adds a sink that inserts each event into `dockhand.run_events`, with the run's 3PL and brand, as it happens (decision 0012).
5. **A failed save never stops the run.** If a sink raises, the event stays in memory and the failure is logged. Recording must not break the work it records.

### Reading it back

```
uv run python -m dockhand.events                       # the latest runs and their ids
uv run python -m dockhand.events trace R-56c5b26c7190  # every step of one run
uv run python -m dockhand.events trace R-56c5b26c7190 --full   # with every detail
uv run python -m dockhand.events costs                 # this month, by agent
uv run python -m dockhand.events costs --month 2026-12
```

The tables are created by `python -m dockhand.runs --reset` (events and instruction versions; then `python -m dockhand.approvals --reset` for the queue's run id). A database set up before this component needs the new tables and the two `run_id` columns added; a reset creates them but deletes the run records.

A real trace (inventory agent, 2026-12-08), shortened:

```
   0.0 s  run_started          inventory agent, EXC-000040 (barkwell), sonnet, instructions f147ad909822, policy 3ec262f532ae
   0.0 s  knowledge_retrieved  8 sections: Cycle counts and inventory adjustments > How cycle counts work; ...
   3.8 s  model_call           turn 1: 10,828 tokens, $0.042, 2.2 s
   3.8 s  tool_requested       get_count_history {"sku": "BWP-TREAT-JRK"}
   3.8 s  permission_decision  allow (get_count_history: read)
   3.8 s  tool_result          ok, 37 ms: {"counts": [{"count_number": "CNT-000062", ...
   ...
  18.0 s  tool_requested       request_recount {"location": "C-02-01", "sku": "BWP-TREAT-JRK"}
  18.0 s  permission_decision  allow (request_recount: act_within_limits)
  18.0 s  tool_result          ok, 63 ms: {"request_number": "RCT-000002", ...
  18.0 s  harness_note         last turn, no tools
  29.8 s  model_call           turn 5: 12,480 tokens, $0.056, 10.5 s
  29.8 s  run_ended            completed (wound_down), 5 turns, 59,626 tokens, $0.20, 30 s
```

And the cost report, which adds up the ledger and the approval queue by agent:

```
agent          runs  stopped     tokens     cost   held for approval
inventory         8        0    412,914    $1.29   1 (1 approved, 0 rejected, 0% overridden)
fulfillment       2        0     81,266    $0.27   0
receiving         1        0     39,207    $0.13   0
```

"Overridden" is the share of held actions that a person rejected: the **human override rate** from the operations dashboards in the product brief. The web dashboard in the operations console (Phase 5) will read the same tables.

## Design decisions and tradeoffs

- **Saved as it happens** (decision 0012), not in one batch at the end. The steps of a run that goes wrong are already saved, the console can show a run live later, and component 9 (saving runs to resume them) builds on it. The cost is about 20 small inserts per run.
- **Tool results kept, up to 4,000 characters** (decision 0012). The audit trail can show the evidence the agent based its decision on. The price: Dockhand's own tables now hold copies of warehouse data the agent read. Every event carries its 3PL and brand, so row-level security can filter them like warehouse data, and customer names never appear because the agent cannot read them. The model still gets the whole result; only the record is capped.
- **The harness emits; sinks decide where events go.** The loop has no database code, tests keep events in memory, and a live console can be another sink later.
- **Append-only.** The recorder user can add and read events and instruction versions, never change or delete them, like the ledger and the approvals. An agent's history cannot be rewritten.
- **No raw errors in events.** A retry records the error's type name (for example `OperationalError`), never its message, which can contain SQL or data. The full details still go to the log, for a person (component 6).
- **Only harness code emits events.** What the model writes appears only as the content of its own request or answer, so it cannot forge a step.
- **Two terminal commands, not a dashboard yet.** A trace and a cost report now; the web dashboard comes with the operations console and reads the same tables.
- **Python's log stays.** The log is for a person debugging the harness on this machine; the event stream is the product's record.

## In short

The event stream records every step of every run as it happens: model calls with their tokens and cost, tool requests, permission decisions, tool results, approval requests, and how the run ended. Each run gets an id that its events, its ledger row and its approval requests share, and each records the fingerprints of the instructions and policy it ran on. Events are saved to an append-only table as they happen, never with raw error messages, and a failed save never stops a run. Two commands read them back: a trace of one run, and a monthly cost report by agent with how often people overrode the agents.
