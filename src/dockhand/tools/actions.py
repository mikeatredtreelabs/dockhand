"""Tools that change the warehouse (component 7): request_recount and create_adjustment.

They are the inventory agent's first acting tools. Before either runs, the permission hook
checks the policy file and the 3PL's settings (policies/default.toml, harness/permissions.py)
and allows the call, or holds it for a person. These functions then make their own checks
against the warehouse as it is now, and write:

- They write through the `dockhand_actor` database user, which can only add adjustments and
  recount requests and change inventory.on_hand. Checks and writes happen in one
  transaction, so they succeed together or not at all.
- Every query filters by the run's scope, which the harness passes in.
- An adjustment is tied to the exception the run is working (decision 0011): only that
  exception's shelf, and only by the difference the latest count of that shelf found. Each
  count is applied once at most. So whatever the model asks, it can only make the
  correction the count supports.
- A refusal is returned as text for the model, like "not found": the agent did nothing
  dangerous, and should say in its answer what could not be done.

`adjustment_value` is the measure the hook uses for the $200 limit: units times the
product's unit cost, read from the database, never taken from the model.
"""

from typing import Any

import psycopg

from dockhand.harness.loop import ToolCall
from dockhand.harness.tools import Field, RunScope, ToolSpec
from dockhand.tools.inventory import SKU
from dockhand.tools.warehouse import scope_params, temporary_failures
from dockhand.warehouse.db import AgentConnection

LOCATION = Field(
    "location",
    "string",
    "The shelf, for example A-01-02",
    max_length=10,
    pattern=r"[A-Z]-\d{2}-\d{2}",
)
CHANGE = Field(
    "change",
    "integer",
    "Units to add to the system's quantity (negative to remove), for example -14",
)
REASON_CODE = Field(
    "reason_code",
    "string",
    "cycle_count (a single count, small enough not to need a recount) or recount_confirmed "
    "(a recount confirmed the difference)",
    max_length=20,
    pattern=r"cycle_count|recount_confirmed",
)

Conn = psycopg.Connection | AgentConnection


def action_tools(actor: Conn | None) -> list[ToolSpec]:
    """The acting tools, writing through `actor` (the dockhand_actor user).

    With no actor connection (tests of read-only agents), the tools exist so they can be
    listed and given a tier, but say they are not set up if called.
    """

    def request_recount(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if actor is None:
            return NOT_SET_UP
        sku, location = tool_input["sku"], tool_input["location"]
        with actor.transaction():
            product = actor.execute(
                "SELECT sku FROM products "
                "WHERE sku = %s AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)",
                (sku, *scope_params(scope)),
            ).fetchone()
            if product is None:
                return f"No SKU {sku} was found for this brand."
            # One open request per shelf is enough
            open_request = actor.execute(
                "SELECT request_number FROM recount_requests "
                "WHERE sku = %s AND location = %s AND status = 'open'",
                (sku, location),
            ).fetchone()
            if open_request is not None:
                return {
                    "request_number": open_request[0],
                    "status": "already requested; the shelf will be counted again",
                }
            number = actor.execute(
                """
                INSERT INTO recount_requests (threepl_id, brand_id, sku, location,
                                              exception_number)
                SELECT threepl_id, brand_id, sku, %s, %s FROM products WHERE sku = %s
                RETURNING request_number
                """,
                (location, scope.exception_number, sku),
            ).fetchone()[0]
        return {
            "request_number": number,
            "status": "requested; the shelf will be counted again, and the exception stays "
            "open until then",
        }

    def create_adjustment(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if actor is None:
            return NOT_SET_UP
        if scope.exception_number is None:
            return "Refused: this run is not working an exception, so no adjustment can be made."
        sku, location, change = tool_input["sku"], tool_input["location"], tool_input["change"]
        with actor.transaction():
            exception = actor.execute(
                """
                SELECT details FROM exceptions
                WHERE exception_number = %s AND type = 'cycle_count_discrepancy'
                  AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
                """,
                (scope.exception_number, *scope_params(scope)),
            ).fetchone()
            if exception is None:
                return f"Refused: exception {scope.exception_number} is not a count exception."
            (line,) = exception[0]
            if (sku, location) != (line["sku"], line["location"]):
                return (
                    f"Refused: this run can only adjust SKU {line['sku']} at shelf "
                    f"{line['location']}, the shelf of exception {scope.exception_number}."
                )
            latest = actor.execute(
                """
                SELECT count_number, expected_qty, counted_qty FROM cycle_counts
                WHERE sku = %s AND location = %s
                  AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
                ORDER BY counted_at DESC, count_number DESC
                LIMIT 1
                """,
                (sku, location, *scope_params(scope)),
            ).fetchone()
            if latest is None:
                return f"Refused: no count of {sku} at {location} was found."
            count_number, expected, counted = latest
            difference = counted - expected
            if difference == 0:
                return (
                    f"Refused: the latest count of this shelf ({count_number}) matched the "
                    "system, so there is nothing to adjust."
                )
            if change != difference:
                return (
                    f"Refused: the change must be {difference}, the difference the latest "
                    f"count of this shelf ({count_number}) found. Asked for: {change}."
                )
            done = actor.execute(
                "SELECT adjustment_number FROM adjustments WHERE count_number = %s",
                (count_number,),
            ).fetchone()
            if done is not None:
                return f"Not run: count {count_number} was already applied by {done[0]}."
            shelf = actor.execute(
                """
                SELECT on_hand FROM inventory
                WHERE sku = %s AND location = %s
                  AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
                FOR UPDATE
                """,
                (sku, location, *scope_params(scope)),
            ).fetchone()
            if shelf is None:
                return f"Refused: the system has no stock record for {sku} at {location}."
            before = shelf[0]
            after = before + change
            if after < 0:
                return (
                    f"Refused: the system now has {before} at {location}, so a change of "
                    f"{change} would go below zero. The shelf needs a fresh count."
                )
            actor.execute(
                "UPDATE inventory SET on_hand = %s WHERE sku = %s AND location = %s",
                (after, sku, location),
            )
            number = actor.execute(
                """
                INSERT INTO adjustments (threepl_id, brand_id, sku, location, change_qty,
                                         on_hand_before, on_hand_after, reason_code,
                                         count_number, exception_number, approval_number)
                SELECT threepl_id, brand_id, %s, %s, %s, %s, %s, %s, %s, %s, %s
                FROM products WHERE sku = %s
                RETURNING adjustment_number
                """,
                (
                    sku,
                    location,
                    change,
                    before,
                    after,
                    tool_input["reason_code"],
                    count_number,
                    scope.exception_number,
                    scope.approval_number,
                    sku,
                ),
            ).fetchone()[0]
        return {
            "adjustment_number": number,
            "sku": sku,
            "location": location,
            "change": change,
            "on_hand_before": before,
            "on_hand_after": after,
            "count_number": count_number,
        }

    return [
        ToolSpec(
            "request_recount",
            "Ask for a shelf to be counted again. Changes no stock. The new count appears in "
            "the SKU's count history once it is done.",
            [SKU, LOCATION],
            temporary_failures(actor, request_recount),
        ),
        ToolSpec(
            "create_adjustment",
            "Correct the system's quantity on the exception's shelf by the difference the "
            "latest count of that shelf found. Small corrections run at once; above the "
            "3PL's limit the harness holds it for a person's approval and gives a request "
            "number.",
            [SKU, LOCATION, CHANGE, REASON_CODE],
            temporary_failures(actor, create_adjustment),
        ),
    ]


NOT_SET_UP = "Not run: tools that change the warehouse are not set up for this run."


def adjustment_value(conn: Conn, scope: RunScope):
    """The permission hook's measure for create_adjustment: what a call is worth, in cents.

    Units times the product's unit cost, both from the database: the units are the size of
    the change asked for, and the cost is the product's own. None if the SKU is not this
    brand's, so the hook never treats an unknown value as small.
    """

    def measure(call: ToolCall) -> int | None:
        try:
            row = conn.execute(
                "SELECT unit_cost_cents FROM products "
                "WHERE sku = %s AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)",
                (call.input["sku"], *scope_params(scope)),
            ).fetchone()
        except psycopg.Error:
            # The database could not say: the value is unknown, so a person decides
            if isinstance(conn, AgentConnection):
                conn.reset()
            return None
        if row is None:
            return None
        return abs(call.input["change"]) * row[0]

    return measure
