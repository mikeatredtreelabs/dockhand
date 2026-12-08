"""Inventory evals: check an inventory scenario, and load it into the warehouse tables.

An inventory scenario's situation is one shelf count and the history around it:

    sku = "KRC-DECAF-12"             # counted at its home shelf
    expected = 240                   # what the system says is there
    counted = 228                    # what the counter found
    note = "..."                     # optional: the counter's note
    recounted = true                 # optional: an earlier count today found the same
    found_elsewhere = { location = "A-01-03", units = 12 }   # optional: units found
                                                              # on another shelf

Every scenario also gets a routine count of the shelf 30 days earlier that matched, so the
history is never empty.
"""

from datetime import timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.evals.scenarios import PRODUCTS, Scenario
from dockhand.evals.setup import START_TIME
from dockhand.warehouse import catalog
from dockhand.warehouse.db import reset_warehouse

_ACTIONS = {"relocate", "recount", "adjust"}
_APPROVERS = {"inventory_lead", "warehouse_supervisor", "operations_manager"}


def check(scenario: Scenario) -> None:
    """Refuse a scenario with a mistake in its situation, before any model call."""
    situation = scenario.situation
    product = PRODUCTS.get(situation["sku"])
    if product is None or product.brand_id != scenario.brand:
        raise ValueError(f"SKU {situation['sku']!r} is not a {scenario.brand} product")
    if situation["expected"] <= 0 or not 0 <= situation["counted"] < situation["expected"]:
        raise ValueError("counted must be fewer than expected, and neither negative")
    found = situation.get("found_elsewhere")
    if found is not None and ({"location", "units"} - set(found) or found["units"] <= 0):
        raise ValueError("found_elsewhere needs a location and a positive number of units")
    expect = scenario.expect
    if expect.get("action", "adjust") not in _ACTIONS:
        raise ValueError(f"expect.action must be one of {sorted(_ACTIONS)}")
    if expect.get("approver", "inventory_lead") not in _APPROVERS:
        raise ValueError(f"expect.approver must be one of {sorted(_APPROVERS)}")


def load(conn: psycopg.Connection, scenario: Scenario) -> str:
    """Reset the warehouse and add the scenario's counts and exception.

    Returns the exception number. Setup, so it runs as the development user.
    """
    situation = scenario.situation
    sku, expected, counted = situation["sku"], situation["expected"], situation["counted"]
    product = PRODUCTS[sku]
    shelf = product.home_location
    counted_at = START_TIME + timedelta(hours=8)
    reset_warehouse(conn, START_TIME)
    with conn.transaction():
        # What the warehouse system believes is on the shelf
        conn.execute(
            "UPDATE inventory SET on_hand = %s WHERE sku = %s AND location = %s",
            (expected, sku, shelf),
        )

        def add_count(location: str, exp: int, cnt: int, note: str, at) -> str:
            return conn.execute(
                """
                INSERT INTO cycle_counts (threepl_id, brand_id, sku, location, expected_qty,
                                          counted_qty, note, counted_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING count_number
                """,
                (catalog.THREEPL_ID, scenario.brand, sku, location, exp, cnt, note, at),
            ).fetchone()[0]

        add_count(shelf, expected, expected, "", counted_at - timedelta(days=30))
        found = situation.get("found_elsewhere")
        if found:
            note = f"Found {found['units']} x {sku}, not on record at this shelf."
            add_count(found["location"], 0, found["units"], note, counted_at - timedelta(hours=1))
        if situation.get("recounted"):
            add_count(shelf, expected, counted, "", counted_at - timedelta(hours=2))
        count_number = add_count(shelf, expected, counted, situation.get("note", ""), counted_at)

        details = {
            "sku": sku,
            "location": shelf,
            "expected_qty": expected,
            "counted_qty": counted,
            "short_qty": expected - counted,
            "short_value_cents": (expected - counted) * product.unit_cost_cents,
        }
        return conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, count_number,
                                    details, created_at)
            VALUES (%s, %s, 'cycle_count_discrepancy', 'open', %s, %s, %s)
            RETURNING exception_number
            """,
            (catalog.THREEPL_ID, scenario.brand, count_number, Jsonb([details]), counted_at),
        ).fetchone()[0]
