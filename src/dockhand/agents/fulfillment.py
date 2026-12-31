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
from dockhand.agents.prompt_files import load_prompt
from dockhand.harness.context import DEFAULT_TOKEN_BUDGET
from dockhand.harness.faults import Fault
from dockhand.harness.loop import Model, RunResult
from dockhand.harness.routing import ModelRouter
from dockhand.knowledge.store import KnowledgeBase
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse.db import AgentConnection

# The job description Claude reads first, in its own prompt file (decision 0029)
INSTRUCTIONS = load_prompt("fulfillment")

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
    cites_sources=True,  # checked citations (decision 0042)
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
