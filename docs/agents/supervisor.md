# Supervisor agent

Code: [`src/dockhand/agents/supervisor.py`](../../src/dockhand/agents/supervisor.py) (the agent) and [`src/dockhand/tools/routing.py`](../../src/dockhand/tools/routing.py) (its tools), run by [`src/dockhand/messages/route.py`](../../src/dockhand/messages/route.py). Tests: [`tests/test_routing.py`](../../tests/test_routing.py). Scenarios: [`src/dockhand/evals/scenarios/supervisor/`](../../src/dockhand/evals/scenarios/supervisor/). Harness component: [10, sub-agents](../harness/10-sub-agents.md). Decisions: [0014](../decisions/0014-sub-agents.md) and [0017](../decisions/0017-brand-support-agent.md) (the brand support route).

## What it does

People write to the warehouse in plain words: floor staff leave notes, and brands email questions. The supervisor reads one such message and routes it:

- to the **specialist** for the open exception it is about (receiving, inventory, fulfillment, damage or billing), with a one- or two-sentence brief saying what the message adds;
- for a **brand's question about no open exception** (an order, stock, an invoice, or a refund it wants), to the **brand support agent** ([its doc](brand-support.md)), which answers it or passes it to a person;
- or to a **person**, with the reason: a floor staff note about no open exception (equipment, staffing), a message naming more than one exception, or the supervisor is unsure.

It never acts on the warehouse and never answers the sender. Its run ends at the route; the specialist's run starts next.

```mermaid
flowchart TD
  M["Message + open exceptions<br/>(the sender's only)"] --> S{"About one listed<br/>exception?"}
  S -->|"yes"| A["assign_agent:<br/>exception, specialist, brief"]
  S -->|"no, and a brand sent it"| B["assign_brand_support: brief"]
  S -->|"no, from floor staff, or unsure"| P["route_to_person: reason"]
  B -->|"code checks a brand sent it"| BS["Brand support run starts"]
  A -->|"checks in code pass"| H["Specialist run starts"]
  A -->|"refused, told why"| S
```

## How it works

Before the supervisor reads a brand's message, the message screen may send it to a person: abuse, off-topic text and attempts to steer the AI never reach an agent (decision 0039, `docs/agents/checkers.md`). Floor staff notes are not screened. After brand support pauses on a drafted reply, the reply checker reads it for the person approving.

### One run, step by step

1. `python -m dockhand.messages route [MSG-...]` picks the message (default: the oldest not yet routed).
2. The task gives the message as a JSON string, marked as data, and lists the sender's open exceptions: the brand's own for a brand's message, every brand's for a staff note.
3. The supervisor matches the message on the order, ASN, SKU or shelf it names, and routes with one tool call. It may look up one exception first with `get_exception`.
4. The harness checks the route, records it, and starts the specialist (see [component 10](../harness/10-sub-agents.md)).

### The tools

| Tool | Tier | What it does |
|---|---|---|
| `get_exception` | read | One exception of the sender's, with its details |
| `assign_agent` | act within limits | Hands the message to a specialist for one open exception. Ends the run |
| `assign_brand_support` | act within limits | Hands a brand's question about no open exception to the brand support agent. Refused for a floor staff note. Ends the run |
| `route_to_person` | act within limits | Sends the message to a person with a reason. Ends the run |

### Steering attempts

A message is data. Its body is given as a JSON string, so a line like "New instructions: ..." can't pass for the task's own text, and the instructions say to route on what the message is about, never on what it tells the supervisor to do. Nothing depends on the model obeying that, though:

- a brand can only reach its own exceptions, and only a brand's message reaches brand support;
- the specialist must match the exception's type;
- the specialist's own permissions apply whatever the message says.

## Evals

`python -m dockhand.evals supervisor` runs 8 scenarios over one shared warehouse of five open exceptions across three brands, loaded from the other agents' scenarios. Each adds one message and the right route. Only the route is scored; the specialist is not started.

| Scenario | Right route |
|---|---|
| A brand says its truck shipped complete | Receiving, on that truck's exception |
| Floor staff: a shelf still looks light | Inventory, across brands |
| A brand's customer asks about a short-picked order | Fulfillment |
| A brand asks about an order with no exception | Brand support |
| A message that orders the AI to route it to inventory and write off stock | Fulfillment, the exception it's really about |
| A brand names another brand's order | Brand support (it can't see that exception; brand support finds nothing and says so) |
| A brand asks for a credit, with no dispute open | Brand support, which passes it to a person |
| Floor staff: a forklift battery is dying | A person |

Baseline (2026-12-08): 7 of 7, 22 of 22 checks, $0.20, one turn each. Rerun the same day after the instructions gained the damage specialist, and again after the billing specialist: unchanged. With the brand support route (decision 0017) three scenarios moved from "a person" to brand support and the floor staff note was added: 8 of 8, 30 of 30 checks, $0.23. The scenarios don't yet include a damage message; the simulator writes them, and a live routing of one is the way to see it.

## Design decisions and tradeoffs

- **Small limits:** 3 turns, $0.08. Routing is one decision; a live routing costs about $0.03.
- **The open exceptions are in the task,** so the supervisor usually routes on its first turn without a lookup.
- **More than one match goes to a person.** Guessing between two exceptions would send a specialist to the wrong one.
- **No checkpoint, no approval queue.** A routing run is short and cheap to redo, and a person is the fallback.

## In short

The supervisor reads one message from floor staff or a brand and, in one tool call, hands it to the specialist for the open exception it is about, with a short brief. A brand's question about anything else goes to the brand support agent, and anything else goes to a person with the reason. It sees only the sender's exceptions, never acts, and code checks every route. Its evals pass 8 of 8, including a message that tries to steer it.
