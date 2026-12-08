"""Read-only inventory tools for the inventory agent: get_count_history and get_inventory.
(It also uses get_brand_rules, from warehouse.py.) The exception's own count is in the
history, with the counter's note, so there is no separate tool for one count.

They follow the same rules as the receiving tools:
- They read through the read-only `dockhand_agent` user (with the 5-second query limit,
  and a connection that reopens if it is lost).
- Every query filters by the run's scope (the 3PL, and the brand when the run has one),
  which the harness passes in. The model only supplies a SKU.
- Another brand's SKU is reported as not found, exactly like one that does not exist.
- Database failures that may pass are raised as TemporaryToolError, so the harness retries.

They only read. Changing the warehouse (adjusting a quantity, ordering a recount) needs the
permission tiers of Phase 3.
"""

from typing import Any

import psycopg

from dockhand.harness.tools import Field, RunScope, ToolSpec
from dockhand.tools.warehouse import scope_params, temporary_failures
from dockhand.warehouse.db import AgentConnection

SKU = Field(
    "sku",
    "string",
    "The SKU, for example KRC-DECAF-12",
    max_length=20,
    pattern=r"[A-Z0-9]+(-[A-Z0-9]+){1,3}",
)

# How many earlier counts get_count_history returns at most
HISTORY_LIMIT = 20


def inventory_tools(conn: psycopg.Connection | AgentConnection) -> list[ToolSpec]:
    """The inventory agent's own tools, reading through `conn`."""

    def get_count_history(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        rows = conn.execute(
            """
            SELECT count_number, location, expected_qty, counted_qty, note, counted_at
            FROM cycle_counts
            WHERE sku = %s
              AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
            ORDER BY counted_at DESC, count_number DESC
            LIMIT %s
            """,
            (tool_input["sku"], *scope_params(scope), HISTORY_LIMIT),
        ).fetchall()
        if not rows:
            return f"No cycle counts were found for SKU {tool_input['sku']} for this brand."
        return {
            "sku": tool_input["sku"],
            "counts": [
                {
                    "count_number": number,
                    "location": location,
                    "expected_qty": expected,
                    "counted_qty": counted,
                    "difference": counted - expected,
                    "counter_note": note,
                    "counted_at": counted_at,
                }
                for number, location, expected, counted, note, counted_at in rows
            ],
        }

    def get_inventory(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        product = conn.execute(
            """
            SELECT sku, description, unit_cost_cents, case_qty, home_location
            FROM products
            WHERE sku = %s
              AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
            """,
            (tool_input["sku"], *scope_params(scope)),
        ).fetchone()
        if product is None:
            return f"No SKU {tool_input['sku']} was found for this brand."
        shelves = conn.execute(
            "SELECT location, on_hand FROM inventory WHERE sku = %s ORDER BY location",
            (product[0],),
        ).fetchall()
        return {
            "sku": product[0],
            "description": product[1],
            "unit_cost_cents": product[2],
            "case_qty": product[3],
            "home_location": product[4],
            # What the warehouse system believes, before any correction
            "system_on_hand": [{"location": loc, "on_hand": qty} for loc, qty in shelves],
        }

    return [
        ToolSpec(
            "get_count_history",
            f"Get the most recent cycle counts of a SKU at every shelf (up to {HISTORY_LIMIT}, "
            "newest first), each with what the system expected, what was counted and the "
            "counter's note. Shows earlier counts, recounts, and units of the SKU found on "
            "shelves where the system did not expect any.",
            [SKU],
            temporary_failures(conn, get_count_history),
        ),
        ToolSpec(
            "get_inventory",
            "Get a SKU's description, unit cost in cents, case size, home shelf, and where the "
            "warehouse system believes its units are.",
            [SKU],
            temporary_failures(conn, get_inventory),
        ),
    ]
