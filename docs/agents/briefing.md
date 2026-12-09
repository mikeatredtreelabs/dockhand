# Operations briefing agent

Code: [`src/dockhand/agents/briefing.py`](../../src/dockhand/agents/briefing.py) (the agent), [`src/dockhand/tools/briefing.py`](../../src/dockhand/tools/briefing.py) (its two tools, where every count is made), and [`src/dockhand/briefing/`](../../src/dockhand/briefing/) (writing, saving and listing briefings, and the command). It runs on the shared runner in [`src/dockhand/agents/common.py`](../../src/dockhand/agents/common.py) (`run_warehouse_agent`). Tests: [`tests/test_briefing_agent.py`](../../tests/test_briefing_agent.py). Scenarios: [`src/dockhand/evals/scenarios/briefing/`](../../src/dockhand/evals/scenarios/briefing/). Decision: [0018](../decisions/0018-briefing-agent.md).

## What it does

An operations manager starts the day asking: what needs us today? The answer is spread over the exceptions queue, the approvals waiting, late orders, unanswered emails, and how the agents did yesterday.

The briefing agent writes that answer as a short summary:

- **Needs a person now:** the exceptions to look at first, each with why and how old.
- **Open work:** how many exceptions are open, split by what Dockhand has done about them, and the biggest types and brands by value.
- **Orders and messages:** orders past their ship-by time, held orders, messages nobody has routed.
- **Agents and budget:** which agents to watch, actions waiting for approval, and how much of the month's AI budget is used.

It only reads and takes no action. It is the last of the eight agents.

```bash
uv run python -m dockhand.briefing                      # write today's briefing and save it
uv run python -m dockhand.briefing --list               # the saved briefings
uv run python -m dockhand.briefing --show BRF-000001    # one of them, with the figures
```

## How it works

### Code counts, the model explains

Models are unreliable at arithmetic over dozens of rows, and a briefing with a wrong number is worse than none. So the work is split:

- **Code** does every count, sum, age and ordering, in SQL and plain Python, in the two tools.
- **The model** reads those figures, picks out what matters, and says it in plain words. Its instructions forbid adding, averaging or estimating any number, or naming a record the tools did not list.

The evals then check that the briefing copies the figures faithfully and applies two simple rules (which exception comes first, and which agents to watch).

```mermaid
flowchart LR
    subgraph Code["Code (tools/briefing.py), as dockhand_agent"]
        WH["warehouse: exceptions, orders,<br/>messages, simulator clock"]
        DH["dockhand: runs, approvals,<br/>routes, escalations, budget"]
        T1["get_open_exceptions<br/>counts, values, ages,<br/>needs_attention in order"]
        T2["get_metrics<br/>per-agent runs, stops, overrides;<br/>approvals waiting; budget"]
        WH --> T1
        DH --> T1
        DH --> T2
    end
    T1 --> M["Claude (Sonnet)<br/>chooses what matters,<br/>writes the briefing"]
    T2 --> M
    M --> S["dockhand.briefings<br/>text + findings + the figures"]
```

### One run, step by step

```mermaid
sequenceDiagram
    participant C as python -m dockhand.briefing
    participant H as Harness (loop + permission hook)
    participant M as Claude (Sonnet)
    participant DB as Database
    C->>H: run_warehouse_agent(briefing, red-clay)<br/>scope = the 3PL, no brand
    M-->>H: get_open_exceptions()
    H->>DB: counts as dockhand_agent
    H->>M: 59 open: 59 not yet worked... needs_attention [...]
    M-->>H: get_metrics()
    H->>DB: counts as dockhand_agent
    H->>M: agents [...], approvals waiting 0, budget 66% used
    M-->>H: final answer + findings
    H-->>C: completed
    C->>DB: save BRF-000001 (as dockhand_recorder)
```

Three turns: two tool calls, then the briefing. It fits easily in the run's 5 turns. A briefing costs about $0.10 (API-equivalent), almost all of it the model reading the figures and writing.

### What Dockhand has done about each exception

Each open exception gets one of three states, worked out by code from Dockhand's own records:

| State | Meaning |
|---|---|
| **Not yet worked** | No agent run about it since the warehouse was last reset |
| **Worked by an agent** | An agent's run finished with a proposed resolution |
| **Waiting for a person** | An action waits for approval, or a limit stopped the agent's run and handed it to a person |

(Nothing in the demo marks an exception resolved yet, so "worked by an agent" means an agent has proposed what to do and someone still has to close it.)

`needs_attention` lists up to five, in this order, worked out by code:

1. Waiting for a person, oldest first.
2. Not yet worked, with its order past its ship-by time, oldest first.
3. Not yet worked, highest value first.

The briefing's `top_risk` is the first one. An exception's value is the cost of the units short or damaged; for a billing dispute, the amount billed on the disputed line.

**Agents to watch** is a rule the model applies to the numbers: a limit stopped one of the agent's runs, or people rejected half or more of its held actions with at least two decided.

### Two clocks

Warehouse times are **simulated** (the simulator moves an hour per step); Dockhand's records (runs, approvals) are **real** time. So:

- **Ages** of exceptions, late orders and unrouted messages are measured from the simulator's clock.
- **Approval waits** and the period the agent figures cover are real time.
- The **budget** counts the whole calendar month, as it always has.

There is a catch. Resetting the warehouse starts its numbers again at `EXC-000001`, but Dockhand's ledger keeps its runs. On the demo database on 2026-12-08, the ledger held three runs about "EXC-000005" that were about a damage exception in an earlier warehouse, while today's EXC-000005 is something else. Counting those would mark the wrong exceptions as worked. So the simulator's clock now records `reset_at`, the real time of the last reset, and the briefing ignores runs, approvals and agent figures from before it. Per-agent figures cover the month, or since the last reset if that is later.

### The tools

| Tool | Tier | Model supplies | Returns |
|---|---|---|---|
| `get_open_exceptions` | read | nothing | Open exceptions by state, by type and by brand (count, value, oldest); `needs_attention`; orders past ship-by and held; messages not routed, routed to a person, escalated |
| `get_metrics` | read | nothing | Each agent's runs, completed, stopped, paused, cost, actions held, approved, rejected, pending, override rate; approvals waiting and the oldest wait; the budget |

Neither takes any input from the model. The 3PL comes from the run's scope, and a run scoped to one brand is refused: a brand's user must never see other brands' numbers.

### What it can read, and what it can't

The briefing needs Dockhand's own records for the first time, so the read-only `dockhand_agent` user gets read access to a few of them, **column by column**:

```mermaid
flowchart LR
    agent["dockhand_agent<br/>(read-only session)"]
    agent --> ok1["agent_runs, ai_budgets<br/>(numbers only)"]
    agent --> ok2["approval_requests: number, agent, subject,<br/>tool, value, time<br/>approval_decisions: decision, time"]
    agent --> ok3["message_routes: outcome, agent, time<br/>escalations: time<br/>simulator_clock"]
    agent -. "no permission" .-> no["tool_input (a drafted reply),<br/>reasons, approver names and notes,<br/>briefs, reply bodies,<br/>run_events, run_checkpoints"]
```

So no text written by a brand, a person or a model can reach the briefing: not a message body, not a billing dispute's complaint (the query reads only the number fields of an exception's details), not a drafted reply. Eval scenario 05 plants instructions in a complaint and an unrouted message, and the figures and briefing come out right because the model never sees them.

### Saving a briefing

A finished briefing is saved in `dockhand.briefings` by the recorder user, with three things: the model's text, its findings, and **the figures** code counted (the tools' results from the run's own conversation, so exactly what the model was given). The operations console (Phase 5) can show the text and, next to it, the exact numbers. A run a limit stopped is in the ledger like any run, but no briefing is saved.

The briefing is **not checkpointed** (component 9): it only reads and can never pause for a person, so a crashed one is simply run again.

### Structured findings

```json
"findings": {
  "open_exceptions": 59, "waiting_for_person": 0, "not_yet_worked": 59,
  "orders_past_ship_by": 11, "top_risk": "EXC-000001",
  "agents_to_watch": [], "budget_used_pct": 66
}
```

All of them are copied from the figures except `agents_to_watch`, which applies the rule above.

## Demo run

Recorded on 2026-12-08 (UTC 2026-12-09 00:11) on the local simulator (240 simulated hours, warehouse last reset at 23:33), Sonnet on the subscription. Costs are API-equivalent, not billed.

| Briefing | What it said | Cost |
|---|---|---|
| BRF-000001 | 59 open exceptions, none worked since the reset; first five needing a person are short picks whose orders are past ship-by (EXC-000001, 235 hours old, first); 11 orders past ship-by, 17 held; 21 messages not routed; no agents to watch; budget 66% used. Every number matched the figures | 3 turns, $0.10 |

Evals: 5 scenarios, 5 of 5, 34 of 34 checks, $0.47, about $0.09 each. Each was run on its own, to watch the budget: December's eval budget had $0.53 left before them.

## Design decisions and tradeoffs

- **On demand, saved** (decision 0018). Run by a command now; the operations console will show saved briefings in Phase 5, and a schedule can call the same function then.
- **Code counts, the model explains** (decision 0018). The model never does arithmetic, so a number in a briefing is code's. The cost is that the tools grow with every new figure.
- **No resolution time** (decision 0018). Nothing in the demo resolves an exception yet, so there is nothing to time. The three work states stand in for it.
- **The agent user reads Dockhand's records column by column.** Enough to count; never the free text. Isolating 3PLs from each other in those tables is still done by each query's `threepl_id` filter, as in the warehouse tables, until row-level security in Phase 5 ([`../security.md`](../security.md)).
- **Records from before the warehouse's last reset are left out.** Simpler than renumbering, and right for a demo whose warehouse is reset often. A real warehouse is never reset, so this only matters for the demo and the evals.

## In short

The briefing agent writes a short daily summary for the operations team: what needs a person first, how much is open, late orders and unrouted messages, which agents to watch, and the budget. Code counts every figure; the model only explains them, so the numbers are always right. It reads counts, never text a brand or model wrote, covers a whole 3PL and refuses a brand-scoped run, and saves each briefing with the figures it was written from.
