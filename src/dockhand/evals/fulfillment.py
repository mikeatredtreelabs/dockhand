"""Fulfillment evals: check a fulfillment scenario, and load it into the warehouse tables.

A fulfillment scenario's situation is one order with one short line:

    sku = "KRC-DECAF-12"             # the short line, picked at its home shelf
    ordered = 3                      # units on the order
    found = 1                        # what the picker found
    note = "..."                     # optional: the picker's note
    reserve = 24                     # optional: units on the SKU's reserve shelf (the SKU
                                     # must have one); without it, no reserve stock
    incoming = { units = 8, hours_before_ship_by = 10 }   # optional: a truck on the way;
                                     # negative hours means it is due after the ship-by time
    other_lines = [{ sku = "BWP-TREAT-JRK", qty = 2 }]    # optional: lines with no problem

The order is placed at 08:00, the picker reports the short pick at 14:00, and the order
must ship by 20:00 the next day.
"""

from datetime import timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.evals.scenarios import PRODUCTS, Scenario
from dockhand.evals.setup import START_TIME, set_warehouse_clock
from dockhand.warehouse import catalog
from dockhand.warehouse.db import reset_warehouse

_ACTIONS = {"reallocate", "wait_for_receipt", "hold"}
_ASKS = {"split", "cancel_line"}

PLACED_AT = START_TIME + timedelta(hours=2)
REPORTED_AT = START_TIME + timedelta(hours=8)
SHIP_BY = START_TIME + timedelta(hours=38)
CUSTOMER = catalog.CUSTOMERS[0]


def _brand_product(scenario: Scenario, sku: str) -> catalog.Product:
    product = PRODUCTS.get(sku)
    if product is None or product.brand_id != scenario.brand:
        raise ValueError(f"SKU {sku!r} is not a {scenario.brand} product")
    return product


def check(scenario: Scenario) -> None:
    """Refuse a scenario with a mistake in its situation, before any model call."""
    situation = scenario.situation
    sku = situation["sku"]
    _brand_product(scenario, sku)
    if situation["ordered"] <= 0 or not 0 <= situation["found"] < situation["ordered"]:
        raise ValueError("found must be fewer than ordered, and neither negative")
    if "reserve" in situation and sku not in catalog.RESERVE_STOCK:
        raise ValueError(f"{sku} has no reserve shelf")
    incoming = situation.get("incoming")
    if incoming is not None and ({"units", "hours_before_ship_by"} - set(incoming)):
        raise ValueError("incoming needs units and hours_before_ship_by")
    for line in situation.get("other_lines", []):
        _brand_product(scenario, line["sku"])
        if line["sku"] == sku or line["qty"] <= 0:
            raise ValueError("other_lines need other SKUs and positive quantities")
    expect = scenario.expect
    if expect.get("action", "hold") not in _ACTIONS:
        raise ValueError(f"expect.action must be one of {sorted(_ACTIONS)}")
    if expect.get("ask_brand", "split") not in _ASKS:
        raise ValueError(f"expect.ask_brand must be one of {sorted(_ASKS)}")


def load(conn: psycopg.Connection, scenario: Scenario, reset: bool = True) -> str:
    """Reset the warehouse (unless told not to), and add the scenario's order, stock, truck
    and exception.

    Returns the exception number. Setup, so it runs as the development user.
    """
    situation = scenario.situation
    sku, ordered, found = situation["sku"], situation["ordered"], situation["found"]
    product = PRODUCTS[sku]
    if reset:  # the supervisor's evals load several scenarios into one warehouse
        reset_warehouse(conn, START_TIME)
        # An hour after the short pick: the "now" the agent is told
        set_warehouse_clock(conn, REPORTED_AT + timedelta(hours=1))
    with conn.transaction():
        # Reserve stock: the scenario's units, or none at all
        if sku in catalog.RESERVE_STOCK:
            location, _ = catalog.RESERVE_STOCK[sku]
            if "reserve" in situation:
                conn.execute(
                    "UPDATE inventory SET on_hand = %s WHERE sku = %s AND location = %s",
                    (situation["reserve"], sku, location),
                )
            else:
                conn.execute(
                    "DELETE FROM inventory WHERE sku = %s AND location = %s", (sku, location)
                )

        incoming = situation.get("incoming")
        if incoming:
            due = SHIP_BY - timedelta(hours=incoming["hours_before_ship_by"])
            supplier = next(b for b in catalog.BRANDS if b.id == scenario.brand).suppliers[0]
            asn_number = conn.execute(
                """
                INSERT INTO asns (threepl_id, brand_id, supplier, created_at, expected_at,
                                  status)
                VALUES (%s, %s, %s, %s, %s, 'in_transit')
                RETURNING asn_number
                """,
                (catalog.THREEPL_ID, scenario.brand, supplier, START_TIME, due),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO asn_lines (asn_number, sku, expected_qty) VALUES (%s, %s, %s)",
                (asn_number, sku, incoming["units"]),
            )

        name, city = CUSTOMER
        order_number = conn.execute(
            """
            INSERT INTO orders (threepl_id, brand_id, ship_to_name, ship_to_city, created_at,
                                ship_by, status)
            VALUES (%s, %s, %s, %s, %s, %s, 'held')
            RETURNING order_number
            """,
            (catalog.THREEPL_ID, scenario.brand, name, city, PLACED_AT, SHIP_BY),
        ).fetchone()[0]
        lines = [{"sku": sku, "qty": ordered}, *situation.get("other_lines", [])]
        for line in lines:
            conn.execute(
                "INSERT INTO order_lines (order_number, sku, qty) VALUES (%s, %s, %s)",
                (order_number, line["sku"], line["qty"]),
            )

        details = {
            "sku": sku,
            "location": product.home_location,
            "ordered_qty": ordered,
            "found_qty": found,
            "short_qty": ordered - found,
            "short_value_cents": (ordered - found) * product.unit_cost_cents,
            "picker_note": situation.get("note", ""),
        }
        return conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, order_number,
                                    details, created_at)
            VALUES (%s, %s, 'short_pick', 'open', %s, %s, %s)
            RETURNING exception_number
            """,
            (catalog.THREEPL_ID, scenario.brand, order_number, Jsonb([details]), REPORTED_AT),
        ).fetchone()[0]
