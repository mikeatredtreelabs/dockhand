"""Read-only fulfillment tools for the fulfillment agent: get_order and find_alternate_stock.
(It also uses get_brand_rules, from warehouse.py.)

They follow the same rules as the other agents' tools:
- They read through the read-only `dockhand_agent` user (with the 5-second query limit,
  and a connection that reopens if it is lost).
- Every query filters by the run's scope (the 3PL, and the brand when the run has one),
  which the harness passes in. The model only supplies an order number or a SKU.
- Another brand's order or SKU is reported as not found, exactly like one that does not
  exist.
- Database failures that may pass are raised as TemporaryToolError, so the harness retries.

The customer's name is never read: the agent's database user has no permission on that
column (schema.sql), so these queries name their columns instead of using SELECT *.

They only read. Moving an order to other stock or holding it needs the permission tiers of
Phase 3.
"""

from typing import Any

import psycopg

from dockhand.harness.tools import Field, RunScope, ToolSpec
from dockhand.tools.inventory import SKU
from dockhand.tools.warehouse import scope_params, temporary_failures
from dockhand.warehouse.db import AgentConnection

ORDER_NUMBER = Field(
    "order_number",
    "string",
    "The order number, for example ORD-000123",
    max_length=10,
    pattern=r"ORD-\d{6}",
)


def fulfillment_tools(conn: psycopg.Connection | AgentConnection) -> list[ToolSpec]:
    """The fulfillment agent's own tools, reading through `conn`."""

    def get_order(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        order = conn.execute(
            """
            SELECT order_number, status, ship_to_city, created_at, ship_by
            FROM orders
            WHERE order_number = %s
              AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
            """,
            (tool_input["order_number"], *scope_params(scope)),
        ).fetchone()
        if order is None:
            return f"No order {tool_input['order_number']} was found for this brand."
        lines = conn.execute(
            """
            SELECT l.sku, p.description, l.qty
            FROM order_lines l JOIN products p ON p.sku = l.sku
            WHERE l.order_number = %s
            ORDER BY l.sku
            """,
            (order[0],),
        ).fetchall()
        # What the picker reported: the short pick exceptions raised for this order
        reports = conn.execute(
            """
            SELECT exception_number, details, created_at
            FROM exceptions
            WHERE order_number = %s AND type = 'short_pick'
            ORDER BY created_at, exception_number
            """,
            (order[0],),
        ).fetchall()
        return {
            "order_number": order[0],
            "status": order[1],
            "ship_to_city": order[2],
            "placed_at": order[3],
            "ship_by": order[4],
            "lines": [{"sku": s, "description": d, "qty": q} for s, d, q in lines],
            "short_picks": [
                {
                    "exception_number": number,
                    "reported_at": reported_at,
                    "lines": [
                        {
                            "sku": line["sku"],
                            "location": line["location"],
                            "ordered": line["ordered_qty"],
                            "found": line["found_qty"],
                            "picker_note": line.get("picker_note", ""),
                        }
                        for line in details
                    ],
                }
                for number, details, reported_at in reports
            ],
        }

    def find_alternate_stock(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        product = conn.execute(
            """
            SELECT sku, home_location
            FROM products
            WHERE sku = %s
              AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
            """,
            (tool_input["sku"], *scope_params(scope)),
        ).fetchone()
        if product is None:
            return f"No SKU {tool_input['sku']} was found for this brand."
        sku, home = product
        shelves = conn.execute(
            "SELECT location, on_hand FROM inventory WHERE sku = %s ORDER BY location",
            (sku,),
        ).fetchall()
        incoming = conn.execute(
            """
            SELECT a.asn_number, l.expected_qty, a.expected_at
            FROM asns a JOIN asn_lines l ON l.asn_number = a.asn_number
            WHERE l.sku = %s AND a.status = 'in_transit'
              AND a.threepl_id = %s AND (%s::text IS NULL OR a.brand_id = %s)
            ORDER BY a.expected_at, a.asn_number
            """,
            (sku, *scope_params(scope)),
        ).fetchall()
        return {
            "sku": sku,
            # What the warehouse system believes; the home shelf is where pickers go first
            "shelves": [
                {"location": loc, "system_on_hand": qty, "home_shelf": loc == home}
                for loc, qty in shelves
            ],
            "incoming": [
                {"asn_number": number, "units": units, "expected_at": expected_at}
                for number, units, expected_at in incoming
            ],
        }

    return [
        ToolSpec(
            "get_order",
            "Get an order: its status, when it was placed, its ship-by time, the ship-to "
            "city, each line's SKU and quantity, and what the picker reported for any short "
            "pick (SKU, shelf, ordered, found and the picker's note).",
            [ORDER_NUMBER],
            temporary_failures(conn, get_order),
        ),
        ToolSpec(
            "find_alternate_stock",
            "Find where else a SKU might be: every shelf where the warehouse system has it "
            "(with how many it believes are there, and which is the home shelf pickers use), "
            "and trucks on the way with it (in-transit ASNs, units, and when they are due).",
            [SKU],
            temporary_failures(conn, find_alternate_stock),
        ),
    ]
