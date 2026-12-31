# Receiving agent

Code: [`src/dockhand/agents/receiving.py`](../../src/dockhand/agents/receiving.py) (the agent) and [`src/dockhand/tools/warehouse.py`](../../src/dockhand/tools/warehouse.py) (its tools). Tests: [`tests/test_receiving_agent.py`](../../tests/test_receiving_agent.py). Since Phase 2 it also reads the knowledge base through the context manager ([component 4](../harness/04-context-manager.md)).

## What it does

When a truck arrives with fewer units than the supplier's advance ship notice (ASN) promised, the warehouse system records a receiving-shortage exception. The receiving agent investigates that exception and proposes what to do about it, following the brand's own rules. It is the first working agent and the Phase 1 demo.

In Phase 1 it only **proposes**. It has read-only tools, so it cannot adjust anything or contact a brand. A person reviews the proposal. Acting within limits and pausing for approval arrive with permissions in Phase 3.

Run it on an open exception from the simulator:

```bash
uv run python -m dockhand.warehouse --reset --seed 42 --steps 72   # make some exceptions
uv run python -m dockhand.knowledge --reset                        # load procedures and brand rules
uv run python -m dockhand.runs --reset                             # run ledger and the demo AI budget
uv run python -m dockhand.agents.receiving                         # oldest open shortage
uv run python -m dockhand.agents.receiving EXC-000002              # a specific one
uv run python -m dockhand.agents.receiving --context-budget 1500   # a tiny budget, to see the context manager work
uv run python -m dockhand.agents.receiving --fault get_receipt:flaky   # fails once; the retry hides it
uv run python -m dockhand.agents.receiving --fault get_receipt:down    # always fails; the agent says what it could not check
```

## How it works

An agent is the shared harness plus its own instructions and tools. Since the inventory agent arrived, the steps below live in [`agents/common.py`](../../src/dockhand/agents/common.py) and every agent runs through them; `receiving.py` holds only the receiving agent's tool names and task text, and loads its instructions from its prompt file, `agents/prompts/receiving.md` (see [inventory.md](inventory.md), decision 0008, and [prompt-files.md](prompt-files.md), decision 0029). Starting a run (`investigate`):

1. **Read the exception** (`load_exception`) through the read-only agent connection.
2. **Set the run's scope from the exception record**: its 3PL and brand. The model never chooses it.
3. **Bind the three tools** to that scope with the tool system (component 3), and bind a **knowledge base search** to the same scope.
4. **Give the run its budget** (component 5): the 3PL's per-run limits, capped by what is left of its monthly budget, from the run ledger.
5. **Run the agent loop** (component 1) with the receiving instructions and a task naming the exception, ASN and receipt, using the Claude Code model client (component 2). The context manager (component 4) searches the knowledge base with the task once, and puts the closest five chunks (the warehouse's procedures and this brand's rules) into the instructions.

The instructions tell the agent to get the ASN, the receipt, the brand's rules and the history (the brand's earlier shortages from the same supplier, decision 0037), and then to work out each short SKU's units, percentage and dollar value. It compares each percentage with the brand's tolerance and answers in a fixed shape: summary, findings, rules applied (naming each rule's source), proposed resolution.

With the text it gives **structured findings**: each short SKU (expected, received, units short, above tolerance or not), whether the brand must be notified, whether a second-person recount is required, whether the adjustment must wait for the brand, how many earlier shortages the history showed and whether they make a repeat issue under the procedure, and which documents it could not read. The command line prints them under the answer, and the evals score them (see [`../evals.md`](../evals.md)).

Before the run ends, the harness checks the short SKUs against the shortage the warehouse system recorded (every short SKU listed, no other, with exact expected, received and units short; none at all if the ASN or receipt couldn't be read), that a document missing from `unchecked` was read successfully, and that `earlier_shortages` is the count `get_history` returned. A mismatch gets one correction turn; an answer still wrong ends the run `check_failed` and is flagged in the console (decision 0036, [`../harness/self-verification.md`](../harness/self-verification.md)).

```mermaid
sequenceDiagram
    participant Cmd as receiving command
    participant H as Harness (loop + tools)
    participant M as Claude (Sonnet, subscription)
    participant DB as Warehouse DB (read-only user)
    Cmd->>DB: load_exception: EXC-000002, switchgrass, ASN-000004
    Cmd->>H: investigate: scope = red-clay / switchgrass
    H->>DB: knowledge search: task text, scope's procedures and brand rules
    H->>M: instructions + knowledge, task, 4 tools
    M-->>H: get_asn(ASN-000004)
    H->>DB: ASN lines, filtered by the run's scope
    H->>M: ...result
    M-->>H: get_receipt(ASN-000004)
    H->>DB: receipt lines, filtered by the run's scope
    H->>M: ...result
    M-->>H: get_brand_rules()
    H->>DB: rules for the scope's brand
    H->>M: ...result
    M-->>H: get_history()
    H->>DB: earlier shortages: same 3PL, brand and supplier, 90 days
    H->>M: ...result
    M-->>H: final answer: the proposal
    H-->>Cmd: proposal for a supervisor
```

When the run ends, one row with its cost, tokens, turns and stop reason is added to the ledger (`dockhand.agent_runs`). A run that hits a limit stops with a handoff summary for a person instead of a proposal; see [component 5](../harness/05-stop-conditions-and-budgets.md) for the limits and demo runs. A failing tool or model is retried, reported to the agent, or ends the run with a handoff; see [component 6](../harness/06-error-handling.md). The tools read through a connection that reopens if it is lost, and every query has a 5-second time limit.

### The tools

| Tool | Model supplies | Returns |
|---|---|---|
| `get_asn` | `asn_number` (format `ASN-000000`) | Supplier, dates, status, and each line's SKU, description, expected quantity and unit cost in cents |
| `get_receipt` | `asn_number` | The receipt for that ASN and each line's received quantity |
| `get_brand_rules` | nothing | The run's brand: name, shortage tolerance (%), handling rules |
| `get_history` | nothing | Memory across sessions: the brand's earlier receiving shortages from this exception's supplier in the 90 days before it: how many, how many on the same SKUs, and the 5 most recent (number, date, ASN, SKUs and units short). Facts from the warehouse's records, never text a model wrote (see [`../harness/memory.md`](../harness/memory.md)) |

Every query filters by the run's 3PL and brand. A document that belongs to another brand is reported as "not found", exactly like one that does not exist, so a tool never reveals that another brand's document exists.

### The read-only database user

The tools log in as `dockhand_agent`, not the all-powerful development user (security rule: least privilege). Writing is blocked twice, once by the user's permissions and once by the session:

```mermaid
flowchart LR
    tools["Agent tools"] --> conn["connect_agent()<br/>read-only session"]
    conn --> role["dockhand_agent user<br/>SELECT only"]
    role --> ok["brands, products, asns, asn_lines,<br/>receipts, receipt_lines, exceptions,<br/>inventory, cycle_counts (inventory agent)"]
    role -. "no permission" .-> no["customer names on orders,<br/>clock; and no writes anywhere"]
```

The user is created by `schema.sql` on every warehouse reset, with a password for local development only. Tests confirm it cannot write, cannot read the customer's name on an order, and cannot read the simulator's clock. Since the inventory agent it can also read `inventory` and `cycle_counts`, and since the fulfillment agent `order_lines` and every column of `orders` except the customer's name. Since Phase 2 it can also read (only read) the two knowledge base tables, `knowledge.documents` and `knowledge.chunks`.

## Demo runs

### With knowledge (Phase 2)

Recorded on 2026-12-08, same warehouse and model, knowledge base loaded:

| Exception | Knowledge retrieved | What changed |
|---|---|---|
| EXC-000001 (Kettle Ridge) | Kettle Ridge shortage rules; four sections of the receiving procedure | Same finding and outcome, now citing sources. It checked the procedure's recount rule and found no recount was needed (5% and $21.60 are under 10% and $250). 4 turns, 15 s |
| EXC-000002 (Switchgrass), budget 1,500 tokens | Switchgrass shortage rules; four sections of the receiving procedure | **Proposes a second-person recount first**: the tent is 10.71% short and the total $378 is over $250, so the written procedure requires one. It also mentions that Switchgrass may ask to keep the ASN open for up to 14 days. 4 turns, 16 s |

Neither rule existed for the Phase 1 agent: they are only in the knowledge base. The tiny budget on the second run also showed a context-manager bug, now fixed (see the component 4 doc).

### Without knowledge (Phase 1)

Recorded on 2026-12-07 against the simulator (`--reset --seed 42 --steps 72`), model Claude Sonnet on the subscription:

| Exception | Brand (tolerance) | What the agent found | What it proposed | Turns, model time |
|---|---|---|---|---|
| EXC-000001 | Kettle Ridge (2%) | Decaf 60 expected, 57 received: 3 short, 5.0%, $21.60 | Over tolerance: report to the brand within one business day, then adjust the expected quantity | 4, 13 s |
| EXC-000002 | Switchgrass (0%) | Three SKUs short, 11 units, $378.00 in total | Report every line; leave expected quantities unchanged until the brand confirms (the brand's rule) | 4, 13 s |

Each run reported about $0.12 as the API-equivalent cost, which was not billed because it ran on the subscription. The figures were checked against the database by hand.

**Things noticed in the runs:**
- The agent also flagged a brand storage rule (tents stored off the floor).
- It pointed out that the receipt's date was later than today's real date. That happens because the simulator's clock starts at the current hour and moves forward one hour per step.

### Messages from the supervisor

Since component 10 the supervisor can hand this agent a message from floor staff or the brand about the exception it works (see [harness/10-sub-agents.md](../harness/10-sub-agents.md)). The message and the supervisor's brief are added to the task as JSON strings, marked as information to check, never instructions. Everything else is unchanged: the same tools, scope, knowledge search and permissions, so a message cannot change what the agent may do.

## Design decisions and tradeoffs

- **Scope from the record, not the model.** The exception row decides the 3PL and brand; the model's inputs are only document numbers. Combined with the tool system's rule that tools cannot accept `threepl_id` or `brand_id`, a model cannot steer a run to another brand.
- **"Not found" for other brands' documents.** Saying "that belongs to another brand" would leak that it exists.
- **A dedicated read-only user, built now.** Phase 1 is the first time new code reads the database for an agent, and the security rules forbid using the development user for that. Row-level security (the database filtering by tenant itself) is still planned. Until then, isolation rests on the scoped queries plus the narrow permissions.
- **All SQL is constant text.** The scope filter is written out in each query rather than pasted in, so Ruff's S608 check passes without being silenced.
- **Knowledge in the prompt, not a search tool.** The context manager fetches the rules once, up front, so they are always in front of the agent. The short `get_brand_rules` tool stays, because it returns the tolerance as a number.
- **Instructions with a fixed answer shape.** The proposal is predictable for a supervisor to read, and its structured findings are scored by the evals (8 scenarios, all passing at $0.99 for a full run; see `../evals.md`). Every run records its instructions version (component 8), and since decision 0029 the instructions live in a prompt file, `agents/prompts/receiving.md` (see [prompt-files.md](prompt-files.md)).
- **Proposals only.** The agent has no tools that change anything. `adjust_expected_qty` and `notify_brand` arrive once permission tiers and approvals exist (Phase 3).

**Checked citations** (decision 0042, [`../harness/self-verification.md`](../harness/self-verification.md)): the findings also carry `sources`, the labels of the knowledge excerpts that decided the outcome (`document title > section`), copied from the excerpts the run was given. The harness checks each one was really given to the run; a label it wasn't given gets one correction turn, then the run ends `check_failed`. The run page in the console shows which excerpts were given and which were cited.

## In short

The receiving agent takes one receiving-shortage exception, looks up what was promised, what arrived and what the brand's rules say, does the math per SKU, and proposes a resolution for a person to approve. Since Phase 2 it also follows the warehouse's written procedures and the brand's fuller rules, retrieved from the knowledge base for each run. It can only read, it can only see its own brand's documents and rules, and it logs in as a database user that cannot write anything.
