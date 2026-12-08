"""The receiving agent: investigates a receiving shortage and proposes a resolution.

An agent is the shared harness plus three things of its own: instructions, a set of tools,
and (from Phase 3) permissions. This file supplies the first two and starts runs.

Starting a run:

1. Read the exception from the warehouse system.
2. Set the run's scope (3PL and brand) from the exception record itself. The model never
   chooses it.
3. Bind the receiving tools to that scope and run the agent loop with the exception as the
   task.

Run it from the command line on an open exception from the simulator:

    uv run python -m dockhand.agents.receiving              # oldest open shortage
    uv run python -m dockhand.agents.receiving EXC-000003   # a specific one

In Phase 1 the agent only proposes. It has no tools that change anything, so nothing in
the warehouse is adjusted and no brand is contacted.
"""

import argparse
import json
import sys
from dataclasses import dataclass

import psycopg

from dockhand.harness.loop import Model, RunResult, ToolCall, ToolResult, run_agent
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.harness.tools import RunScope, ToolRegistry
from dockhand.tools.warehouse import warehouse_tools
from dockhand.warehouse.db import connect_agent

INSTRUCTIONS = """\
You are the receiving agent for Red Clay Fulfillment, a third-party logistics warehouse
that stores and ships goods for several brands.

Your job: investigate one receiving exception, where the warehouse counted fewer units than
the supplier's advance ship notice (ASN) promised, and propose how to resolve it.

How to investigate:
1. Get the ASN to see what was promised for each SKU, and each SKU's unit cost.
2. Get the receipt to see what was actually counted.
3. Get the brand's rules: its shortage tolerance and handling rules.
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
- Brand rule applied: the tolerance and the rule that decides the outcome.
- Proposed resolution: the specific actions (for example: adjust the expected quantity in
  the warehouse system; notify the brand with the ASN number and the missing quantity by
  SKU; hold the adjustment until the brand confirms), in the order they should happen.

You cannot take any action yourself. A person reviews your proposal.
"""

TOOL_NAMES = ["get_asn", "get_receipt", "get_brand_rules"]


@dataclass(frozen=True)
class ExceptionRecord:
    exception_number: str
    threepl_id: str
    brand_id: str
    asn_number: str | None
    receipt_number: str | None


def load_exception(conn: psycopg.Connection, exception_number: str | None) -> ExceptionRecord:
    """Read one open receiving shortage, or the oldest one if no number is given."""
    if exception_number is None:
        row = conn.execute(
            """
            SELECT exception_number, threepl_id, brand_id, asn_number, receipt_number
            FROM exceptions
            WHERE type = 'receiving_shortage' AND status = 'open'
            ORDER BY created_at, exception_number
            LIMIT 1
            """
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT exception_number, threepl_id, brand_id, asn_number, receipt_number
            FROM exceptions
            WHERE exception_number = %s AND type = 'receiving_shortage'
            """,
            (exception_number,),
        ).fetchone()
    if row is None:
        raise LookupError("No matching receiving exception was found.")
    return ExceptionRecord(*row)


def investigate(record: ExceptionRecord, model: Model, tools_conn: psycopg.Connection) -> RunResult:
    """Run the receiving agent on one exception."""
    # The scope comes from the exception record, never from the model
    scope = RunScope(threepl_id=record.threepl_id, brand_id=record.brand_id)
    registry = ToolRegistry()
    for spec in warehouse_tools(tools_conn):
        registry.register(spec)

    task = (
        f"Investigate exception {record.exception_number}: a receiving shortage for brand "
        f"{record.brand_id} on ASN {record.asn_number} (receipt {record.receipt_number})."
    )
    return run_agent(model, INSTRUCTIONS, task, registry.bind(scope, TOOL_NAMES))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the receiving agent on one exception.")
    parser.add_argument("exception", nargs="?", help="e.g. EXC-000003; default: oldest open")
    args = parser.parse_args()
    # The answer can contain symbols such as the multiplication sign; Windows terminals default
    # to an older encoding that cannot print them
    sys.stdout.reconfigure(encoding="utf-8")

    model = ClaudeCodeModel()
    with connect_agent() as conn:
        record = load_exception(conn, args.exception)
        print(f"Investigating {record.exception_number} ({record.brand_id})...\n")
        result = investigate(record, model, conn)

    for entry in result.conversation:
        if isinstance(entry, ToolCall):
            print(f"-> {entry.tool} {json.dumps(entry.input)}")
        elif isinstance(entry, ToolResult) and entry.is_error:
            print(f"   ! {entry.output}")
    print(f"\nStatus: {result.status} after {result.turns} turns\n")
    print(result.answer or "No answer: the run stopped before the agent finished.")
    seconds = sum(call.duration_ms for call in model.calls) / 1000
    cost = sum(call.api_equivalent_cost_usd for call in model.calls)
    print(f"\nModel time {seconds:.0f}s; API-equivalent cost ${cost:.2f} (not billed)")


if __name__ == "__main__":
    main()
