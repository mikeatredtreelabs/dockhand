# Receiving agent

Code: [`src/dockhand/agents/receiving.py`](../../src/dockhand/agents/receiving.py) (the agent) and [`src/dockhand/tools/warehouse.py`](../../src/dockhand/tools/warehouse.py) (its tools). Tests: [`tests/test_receiving_agent.py`](../../tests/test_receiving_agent.py).

## What it does

When a truck arrives with fewer units than the supplier's advance ship notice (ASN) promised, the warehouse system records a receiving-shortage exception. The receiving agent investigates that exception and proposes what to do about it, following the brand's own rules. It is the first working agent and the Phase 1 demo.

In Phase 1 it only **proposes**. It has read-only tools, so it cannot adjust anything or contact a brand. A person reviews the proposal. Acting within limits and pausing for approval arrive with permissions in Phase 3.

Run it on an open exception from the simulator:

```bash
uv run python -m dockhand.warehouse --reset --seed 42 --steps 72   # make some exceptions
uv run python -m dockhand.agents.receiving                         # oldest open shortage
uv run python -m dockhand.agents.receiving EXC-000002              # a specific one
```

## How it works

An agent is the shared harness plus its own instructions and tools. Starting a run (`investigate`):

1. **Read the exception** (`load_exception`) through the read-only agent connection.
2. **Set the run's scope from the exception record**: its 3PL and brand. The model never chooses it.
3. **Bind the three tools** to that scope with the tool system (component 3).
4. **Run the agent loop** (component 1) with the receiving instructions and a task naming the exception, ASN and receipt, using the Claude Code model client (component 2).

The instructions tell the agent to get the ASN, the receipt and the brand's rules, and then to work out each short SKU's units, percentage and dollar value. It compares each percentage with the brand's tolerance and answers in a fixed shape: summary, findings, brand rule applied, proposed resolution.

```mermaid
sequenceDiagram
    participant Cmd as receiving command
    participant H as Harness (loop + tools)
    participant M as Claude (Sonnet, subscription)
    participant DB as Warehouse DB (read-only user)
    Cmd->>DB: load_exception: EXC-000002, switchgrass, ASN-000004
    Cmd->>H: investigate: scope = red-clay / switchgrass
    H->>M: instructions, task, 3 tools
    M-->>H: get_asn(ASN-000004)
    H->>DB: ASN lines, filtered by the run's scope
    H->>M: ...result
    M-->>H: get_receipt(ASN-000004)
    H->>DB: receipt lines, filtered by the run's scope
    H->>M: ...result
    M-->>H: get_brand_rules()
    H->>DB: rules for the scope's brand
    H->>M: ...result
    M-->>H: final answer: the proposal
    H-->>Cmd: proposal for a supervisor
```

### The tools

| Tool | Model supplies | Returns |
|---|---|---|
| `get_asn` | `asn_number` (format `ASN-000000`) | Supplier, dates, status, and each line's SKU, description, expected quantity and unit cost in cents |
| `get_receipt` | `asn_number` | The receipt for that ASN and each line's received quantity |
| `get_brand_rules` | nothing | The run's brand: name, shortage tolerance (%), handling rules |

Every query filters by the run's 3PL and brand. A document that belongs to another brand is reported as "not found", exactly like one that does not exist, so a tool never reveals that another brand's document exists.

### The read-only database user

The tools log in as `dockhand_agent`, not the all-powerful development user (security rule: least privilege). Writing is blocked twice, once by the user's permissions and once by the session:

```mermaid
flowchart LR
    tools["Agent tools"] --> conn["connect_agent()<br/>read-only session"]
    conn --> role["dockhand_agent user<br/>SELECT only"]
    role --> ok["brands, products, asns, asn_lines,<br/>receipts, receipt_lines, exceptions"]
    role -. "no permission" .-> no["inventory, orders, order_lines,<br/>clock; and no writes anywhere"]
```

The user is created by `schema.sql` on every warehouse reset, with a password for local development only. Tests confirm it cannot write and cannot read `inventory`.

## Demo runs

Recorded on 2026-12-07 against the simulator (`--reset --seed 42 --steps 72`), model Claude Sonnet on the subscription:

| Exception | Brand (tolerance) | What the agent found | What it proposed | Turns, model time |
|---|---|---|---|---|
| EXC-000001 | Kettle Ridge (2%) | Decaf 60 expected, 57 received: 3 short, 5.0%, $21.60 | Over tolerance: report to the brand within one business day, then adjust the expected quantity | 4, 13 s |
| EXC-000002 | Switchgrass (0%) | Three SKUs short, 11 units, $378.00 in total | Report every line; leave expected quantities unchanged until the brand confirms (the brand's rule) | 4, 13 s |

Each run reported about $0.12 as the API-equivalent cost, which was not billed because it ran on the subscription. The figures were checked against the database by hand.

**Things noticed in the runs:**
- The agent also flagged a brand storage rule (tents stored off the floor).
- It pointed out that the receipt's date was later than today's real date. That happens because the simulator's clock starts at the current hour and moves forward one hour per step.

## Design decisions and tradeoffs

- **Scope from the record, not the model.** The exception row decides the 3PL and brand; the model's inputs are only document numbers. Combined with the tool system's rule that tools cannot accept `threepl_id` or `brand_id`, a model cannot steer a run to another brand.
- **"Not found" for other brands' documents.** Saying "that belongs to another brand" would leak that it exists.
- **A dedicated read-only user, built now.** Phase 1 is the first time new code reads the database for an agent, and the security rules forbid using the development user for that. Row-level security (the database filtering by tenant itself) is still planned. Until then, isolation rests on the scoped queries plus the narrow permissions.
- **All SQL is constant text.** The scope filter is written out in each query rather than pasted in, so Ruff's S608 check passes without being silenced.
- **Instructions in code, with a fixed answer shape.** The proposal is predictable for a supervisor to read and, later, for evals to score. Moving instructions to versioned files arrives with the event stream (every run records its instructions version).
- **Proposals only.** The agent has no tools that change anything. `adjust_expected_qty` and `notify_brand` arrive once permission tiers and approvals exist (Phase 3).

## In short

The receiving agent takes one receiving-shortage exception, looks up what was promised, what arrived and what the brand's rules say, does the math per SKU, and proposes a resolution for a person to approve. It can only read, it can only see its own brand's documents, and it logs in as a database user that cannot write anything. This completes Phase 1: a working agent on a hand-built harness, investigating real exceptions from the simulated warehouse.
