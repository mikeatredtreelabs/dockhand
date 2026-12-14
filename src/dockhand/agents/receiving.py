"""The receiving agent: investigates a receiving shortage and proposes a resolution.

An agent is the shared harness plus its own instructions, tools and (from Phase 3)
permissions. This file defines the receiving agent's; starting a run, binding its tools to
the run's scope and recording it are shared by every agent (common.py).

Run it from the command line on an open exception from the simulator (load the knowledge
base first with `python -m dockhand.knowledge --reset`):

    uv run python -m dockhand.agents.receiving              # oldest open shortage
    uv run python -m dockhand.agents.receiving EXC-000003   # a specific one
    uv run python -m dockhand.agents.receiving --context-budget 2500   # force trimming
    uv run python -m dockhand.agents.receiving --fault get_receipt:flaky   # fails once
    uv run python -m dockhand.agents.receiving --fault get_receipt:down    # always fails

The agent only proposes. It has no tools that change anything, so nothing in the warehouse
is adjusted and no brand is contacted.
"""

import psycopg

from dockhand.agents.common import (
    AgentDefinition,
    ExceptionRecord,
    run_cli,
    run_exception_agent,
)
from dockhand.agents.common import load_exception as load_any_exception
from dockhand.harness.context import DEFAULT_TOKEN_BUDGET
from dockhand.harness.faults import Fault
from dockhand.harness.loop import Model, RunResult
from dockhand.harness.routing import ModelRouter
from dockhand.knowledge.store import KnowledgeBase
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse.db import AgentConnection

INSTRUCTIONS = """\
You are the receiving agent for Red Clay Fulfillment, a third-party logistics warehouse
that stores and ships goods for several brands.

Your job: investigate one receiving exception, where the warehouse counted fewer units than
the supplier's advance ship notice (ASN) promised, and propose how to resolve it.

How to investigate:
1. Get the ASN to see what was promised for each SKU, and each SKU's unit cost.
2. Get the receipt to see what was actually counted.
3. Get the brand's rules: its shortage tolerance and handling rules. The knowledge section
   below adds the warehouse's written procedures and the brand's fuller rules.
4. For each SKU that is short, work out the units short, the percentage short
   (units short / ASN quantity x 100), and the value short (units short x unit cost).
5. Compare each SKU's percentage with the brand's tolerance. A shortage at or below the
   tolerance is accepted without telling the brand; one above it must be handled as the
   brand's rules say. A tolerance of 0% means every shortage is reported.

Base every number on what the tools returned. If a tool returns an error or the documents
do not match the exception, say so instead of guessing.

Your final answer is a proposal for a warehouse supervisor, in this shape:
- Summary: one sentence.
- Findings: each short SKU with expected, received, units short, % short, and $ short.
- Rules applied: the tolerance and each rule that decides the outcome, naming its source.
- Proposed resolution: the specific actions (for example: recount; adjust the expected
  quantity in the warehouse system; notify the brand with the ASN number and the missing
  quantity by SKU; hold the adjustment until the brand confirms), in the order they should
  happen.

With your final answer, also give "findings": the facts behind your proposal, in exactly
this shape, so they can be checked:
- "short_skus": one entry for each SKU the tools showed was received short, each with
  "sku", "expected", "received", "units_short" (whole numbers) and "above_tolerance"
  (true if its % short is above the brand's tolerance). Leave out SKUs received in full.
  If you could not read the ASN or the receipt, list no SKUs: never estimate a count.
- "notify_brand": true if a shortage you confirmed from the tools must be reported to the
  brand under its rules (even if a recount comes first), otherwise false.
- "recount": true if the procedures require a second person to recount before reporting.
- "hold_adjustment": true if the expected quantity must not be adjusted until the brand
  confirms, under its rules.
- "unchecked": the documents you could not read, from "asn", "receipt" and
  "brand_rules"; an empty list if you read them all.

You cannot take any action yourself. A person reviews your proposal.
"""

TOOL_NAMES = ["get_asn", "get_receipt", "get_brand_rules"]


def describe_task(record: ExceptionRecord) -> str:
    return (
        f"Investigate exception {record.exception_number}: a receiving shortage for brand "
        f"{record.brand_id} on ASN {record.asn_number} (receipt {record.receipt_number})."
    )


RECEIVING = AgentDefinition(
    name="receiving",
    exception_type="receiving_shortage",
    instructions=INSTRUCTIONS,
    tool_names=TOOL_NAMES,
    describe_task=describe_task,
)


def load_exception(conn: psycopg.Connection, exception_number: str | None) -> ExceptionRecord:
    """Read one receiving shortage, or the oldest open one if no number is given."""
    return load_any_exception(conn, RECEIVING.exception_type, exception_number)


def investigate(
    record: ExceptionRecord,
    model: Model | ModelRouter,
    tools_conn: psycopg.Connection | AgentConnection,
    knowledge: KnowledgeBase | None = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    ledger: RunLedger | None = None,
    fault: tuple[str, Fault] | None = None,
) -> RunResult:
    """Run the receiving agent on one exception (see common.run_exception_agent)."""
    return run_exception_agent(
        RECEIVING, record, model, tools_conn, knowledge, token_budget, ledger, fault
    )


if __name__ == "__main__":
    run_cli(RECEIVING)
