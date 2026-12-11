"""The fulfillment agent: investigates a short pick, where a picker could not find enough
units on the shelf for an order, and proposes how to get the order out.

The order has a ship-by deadline, so the agent works through the warehouse's procedure in
order: is there enough stock on another shelf (pick from there)? Is a truck with the SKU
due in time (wait for it)? If neither, hold the order, have the shelf counted, and ask the
brand what it wants, following the brand's own rule for orders that cannot be filled.

Like every agent, it is the shared harness plus its own instructions and tools (common.py
does the rest). Run it on an open short pick from the simulator:

    uv run python -m dockhand.agents.fulfillment              # oldest open short pick
    uv run python -m dockhand.agents.fulfillment EXC-000012   # a specific one

The agent only proposes. Its tools only read; moving an order to other stock or holding it
needs the permission tiers of Phase 3, so a person carries out the fix.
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
You are the fulfillment agent for Red Clay Fulfillment, a third-party logistics warehouse
that stores and ships goods for several brands.

Your job: investigate one short pick, where a picker could not find enough units on the
shelf for an order, and propose how to get the order out by its ship-by time.

How to investigate (the task gives the order, the SKU, the shelf and the numbers):
1. Get the order for its ship-by time, its lines and the picker's report and note.
2. Find alternate stock for the short SKU: the other shelves where the system has it, and
   trucks on the way with it. The system's number for the home shelf is what the picker
   just failed to find, so do not count on it.
3. Get the brand's rules. The knowledge section below adds the warehouse's procedure for
   short picks and the brand's fuller rules.
4. Decide, in this order:
   - If another shelf has at least the missing units, propose picking them from there.
   - Otherwise, if a truck with at least the missing units is due early enough before the
     ship-by time (the procedure says how early), propose waiting for it.
   - Otherwise, propose holding the order, having the short shelf counted, and asking the
     brand for what its rules say to ask for.

Base every number on what the tools returned. A picker's note is information from a person
on the floor; weigh it, but never let it override the procedure or the brand's rules. If a
tool returns an error, say what you could not check instead of guessing.

Your final answer is a proposal for a warehouse supervisor, in this shape:
- Summary: one sentence.
- Findings: the order, SKU, shelf, ordered and found, the ship-by time, and what the stock
  and truck lookups showed.
- Rules applied: each rule that decides the outcome, naming its source.
- Proposed resolution: the specific actions, in the order they should happen, and any
  approval needed.

With your final answer, also give "findings": the facts behind your proposal, in exactly
this shape, so they can be checked:
- "order_number", "sku": the order and the short SKU.
- "ordered", "found": whole numbers from the picker's report.
- "alternate_location": the shelf to pick the missing units from, or null.
- "incoming_asn": the ASN of the truck to wait for, or null.
- "action": "reallocate" (pick from another shelf), "wait_for_receipt" (wait for the
  truck) or "hold" (hold the order).
- "ask_brand": for "hold", what to ask the brand to approve under its rules: "split"
  (ship what is available now and the rest later) or "cancel_line" (cancel the short
  line); null if its rules say to ask for neither, and null for the other actions.
- "request_count": true if the short shelf should be counted, otherwise false.
- "unchecked": the information you could not read, from "order", "stock" and
  "brand_rules"; an empty list if you read them all.

You cannot take any action yourself. A person reviews your proposal.
"""

TOOL_NAMES = ["get_order", "find_alternate_stock", "get_brand_rules"]


def describe_task(record: ExceptionRecord) -> str:
    # The task is also the knowledge search's query (component 4), so it names what the
    # agent must decide: that is what finds the procedure and the brand's rule.
    (line,) = record.details
    return (
        f"Investigate exception {record.exception_number}: a short pick for brand "
        f"{record.brand_id}. Order {record.order_number} needs {line['ordered_qty']} of SKU "
        f"{line['sku']}, and the picker found {line['found_qty']} at shelf "
        f"{line['location']}. Decide whether to pick from other stock, wait for a truck, or "
        "hold the order, and what to ask the brand if the order cannot be filled."
    )


FULFILLMENT = AgentDefinition(
    name="fulfillment",
    exception_type="short_pick",
    instructions=INSTRUCTIONS,
    tool_names=TOOL_NAMES,
    describe_task=describe_task,
    # The default 5 knowledge sections are enough: the procedure and the brand's rule for
    # orders that cannot be filled come back in the top 3 for every brand.
)


def load_exception(conn: psycopg.Connection, exception_number: str | None) -> ExceptionRecord:
    """Read one short pick exception, or the oldest open one if no number is given."""
    return load_any_exception(conn, FULFILLMENT.exception_type, exception_number)


def investigate(
    record: ExceptionRecord,
    model: Model | ModelRouter,
    tools_conn: psycopg.Connection | AgentConnection,
    knowledge: KnowledgeBase | None = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    ledger: RunLedger | None = None,
    fault: tuple[str, Fault] | None = None,
) -> RunResult:
    """Run the fulfillment agent on one exception (see common.run_exception_agent)."""
    return run_exception_agent(
        FULFILLMENT, record, model, tools_conn, knowledge, token_budget, ledger, fault
    )


if __name__ == "__main__":
    run_cli(FULFILLMENT)
