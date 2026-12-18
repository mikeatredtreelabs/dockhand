# The agent harness

The model only produces text. Sometimes that text is a request to call a tool. The harness is all the code around the model that makes it an agent: it sends the model a task, reads the reply, runs any tool the model asked for, sends the result back, and repeats until the job is done. It also decides what the model sees, what it is allowed to do, when to stop, and records everything.

```mermaid
flowchart TD
    Start(["Exception arrives"]) --> Build["Build the request:<br/>instructions + conversation + tool list"]
    Build --> Call["Call the model"]
    Call --> Reply{"What did the<br/>model reply?"}
    Reply -- "Final answer" --> Done(["Proposed resolution"])
    Reply -- "Tool request" --> Check{"Allowed?<br/>(permission tier)"}
    Check -- "Yes" --> Run["Run the tool"]
    Check -- "Needs approval" --> Wait["Pause for a person"]
    Wait --> Run
    Check -- "No" --> Refuse["Tell the model it was refused"]
    Run --> Append["Add the result to the conversation"]
    Refuse --> Append
    Append --> Build
```

## The ten components

Each component gets its own doc here when it is built.

| # | Component | Phase | Doc |
|---|---|---|---|
| 1 | Agent loop | 1 | [`01-agent-loop.md`](01-agent-loop.md) (built) |
| 2 | Model client | 1 | [`02-model-client.md`](02-model-client.md) (built); which model each run uses: [`model-routing.md`](model-routing.md) (Phase 6) |
| 3 | Tool system | 1 | [`03-tool-system.md`](03-tool-system.md) (built) |
| 4 | Context manager | 2 | [`04-context-manager.md`](04-context-manager.md) (built) |
| 5 | Stop conditions and budgets | 2 | [`05-stop-conditions-and-budgets.md`](05-stop-conditions-and-budgets.md) (built) |
| 6 | Error handling | 2 | [`06-error-handling.md`](06-error-handling.md) (built) |
| 7 | Hooks and permissions | 3 | [`07-hooks-and-permissions.md`](07-hooks-and-permissions.md) (built) |
| 8 | Event stream | 3 | [`08-event-stream.md`](08-event-stream.md) (built) |
| 9 | State and persistence | 4 | [`09-state-and-persistence.md`](09-state-and-persistence.md) (built) |
| 10 | Sub-agents | 4 | [`10-sub-agents.md`](10-sub-agents.md) (built) |

Beyond the ten: [`self-verification.md`](self-verification.md), plain code checking an agent's answer against trusted records before the run ends (decision 0036, Phase 6), and [`memory.md`](memory.md), memory across sessions: the receiving agent's lookup of earlier shortages from the same supplier, as facts from the records (decision 0037, Phase 6).

Where the rest of the platform plugs in: governance at the hooks (7), observability and the audit trail at the event stream (8), and multi-agent orchestration at sub-agents (10). Evals run the harness against test cases and score the results (see [`../evals.md`](../evals.md)).
