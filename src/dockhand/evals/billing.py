"""Billing evals: check a billing scenario, and load it into the warehouse tables.

A billing scenario's situation is one week of activity for the brand, an invoice for it
(priced by warehouse/billing.py, with an optional mistake), and the brand's dispute:

    charge = "orders"            # the disputed line: receiving, storage, orders, extra_units
    mistake = "double_billed"    # in the disputed line: wrong_rate, double_billed,
                                 # contract_term, or "none" (the invoice is right)
    orders = 15                  # orders shipped in the week
    units = 22                   # units across those orders (at least one per order)
    received = 96                # units received from one truck (optional, default 0)
    damaged = 6                  # of those, damaged at the dock (optional, default 0)
    pallets = 6                  # pallets counted when the week closed (optional, default 0)
    complaint = "We count fewer orders than..."

One answer key entry checks what the agent did, read from the eval database after the run:

    credit_issued = true         # a credit exists for the invoice; with "credit" in the
                                 # answer key, its amount is checked too
"""

from datetime import timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.evals.scenarios import BRANDS, Scenario
from dockhand.evals.scoring import Check
from dockhand.evals.setup import START_TIME, set_warehouse_clock
from dockhand.warehouse import billing, catalog
from dockhand.warehouse.db import reset_warehouse
from dockhand.warehouse.simulator import freight_carrier_for, parcel_for

_VERDICTS = {"invoice_wrong", "invoice_right"}
_CAUSES = set(billing.MISTAKES)
_STATUSES = {"issued", "rejected", "not_taken"}

# Answer key entries checked against the database, not the agent's findings
OUTCOME_KEYS = frozenset({"credit_issued"})

PERIOD_START = START_TIME
PERIOD_END = START_TIME + timedelta(days=7)
RATE_CARDS = {card.brand_id: card for card in catalog.RATE_CARDS}


def check(scenario: Scenario) -> None:
    """Refuse a scenario with a mistake in its situation, before any model call."""
    situation = scenario.situation
    if situation["charge"] not in billing.CHARGE_TYPES:
        raise ValueError(f"charge must be one of {billing.CHARGE_TYPES}")
    mistake = situation["mistake"]
    if mistake != "none" and mistake not in billing.MISTAKES:
        raise ValueError(f"mistake must be none or one of {billing.MISTAKES}")
    orders, units = situation["orders"], situation["units"]
    if orders < 1 or units < orders:
        raise ValueError("orders must be at least 1, and units at least one per order")
    received, damaged = situation.get("received", 0), situation.get("damaged", 0)
    if not 0 <= damaged <= received:
        raise ValueError("damaged must be between 0 and received")
    if not str(situation["complaint"]).strip():
        raise ValueError("complaint must say what the brand disputes")
    if mistake != "none":
        lines, activity = _priced(scenario)
        card = RATE_CARDS[scenario.brand]
        possible = billing.possible_mistakes(lines, activity, card)
        if (mistake, situation["charge"]) not in possible:
            raise ValueError(f"a {mistake} mistake cannot happen on this {situation['charge']}")
    expect = scenario.expect
    for key, allowed in (
        ("verdict", _VERDICTS),
        ("cause", _CAUSES),
        ("credit_status", _STATUSES),
    ):
        if key in expect and expect[key] not in allowed:
            raise ValueError(f"expect.{key} must be one of {sorted(allowed)}")


def _activity(scenario: Scenario, order_numbers: list[str]) -> billing.Activity:
    """The week's activity as the loaded rows will show it (receipt RCV-000001)."""
    situation = scenario.situation
    per_order = _units_per_order(situation["orders"], situation["units"])
    received = situation.get("received", 0)
    receipts = [("RCV-000001", received, situation.get("damaged", 0))] if received else []
    return billing.Activity(
        receipts=receipts,
        orders=list(zip(order_numbers, per_order, strict=True)),
        pallets=situation.get("pallets", 0),
    )


def _priced(scenario: Scenario):
    """The correct lines for the scenario, with made-up order numbers (for check)."""
    numbers = [f"ORD-{n:06d}" for n in range(1, scenario.situation["orders"] + 1)]
    activity = _activity(scenario, numbers)
    return billing.price(activity, RATE_CARDS[scenario.brand]), activity


def _units_per_order(orders: int, units: int) -> list[int]:
    """Spread the units over the orders: one each, and the extra ones from the first order."""
    per_order = [1] * orders
    for i in range(units - orders):
        per_order[i % orders] += 1
    return per_order


def load(conn: psycopg.Connection, scenario: Scenario, reset: bool = True) -> str:
    """Reset the warehouse (unless told not to), and add the scenario's week, invoice and
    dispute exception. Returns the exception number. Setup, so it runs as the development
    user."""
    situation = scenario.situation
    brand = scenario.brand
    sku = next(p for p in catalog.PRODUCTS if p.brand_id == brand)
    if reset:
        reset_warehouse(conn, START_TIME)
        # An hour after the invoice: the "now" the agent is told
        set_warehouse_clock(conn, PERIOD_END + timedelta(hours=1))
    with conn.transaction():
        received = situation.get("received", 0)
        if received:
            _truck(conn, brand, sku.sku, received, situation.get("damaged", 0))
        numbers = _shipped_orders(conn, brand, sku.sku, situation["orders"], situation["units"])
        conn.execute(
            "INSERT INTO storage_snapshots (threepl_id, brand_id, taken_at, pallets) "
            "VALUES (%s, %s, %s, %s)",
            (catalog.THREEPL_ID, brand, PERIOD_END, situation.get("pallets", 0)),
        )
        activity = billing.week_activity(conn, catalog.THREEPL_ID, brand, PERIOD_START, PERIOD_END)
        lines = billing.price(activity, RATE_CARDS[brand])
        charge, mistake = situation["charge"], situation["mistake"]
        if mistake != "none":
            lines[charge] = billing.with_mistake(lines[charge], mistake, activity, numbers[0])
        invoice = billing.save_invoice(
            conn, catalog.THREEPL_ID, brand, PERIOD_START, PERIOD_END, lines
        )
        line = lines[charge]
        details = {
            "invoice_number": invoice,
            "line_no": line.line_no,
            "charge_type": charge,
            "billed_cents": line.amount_cents,
            "complaint": situation["complaint"],
        }
        return conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, invoice_number, details,
                                    created_at)
            VALUES (%s, %s, 'billing_dispute', 'open', %s, %s, %s)
            RETURNING exception_number
            """,
            (catalog.THREEPL_ID, brand, invoice, Jsonb([details]), PERIOD_END),
        ).fetchone()[0]


def _truck(conn: psycopg.Connection, brand: str, sku: str, received: int, damaged: int) -> None:
    at = PERIOD_START + timedelta(days=1)
    asn_number = conn.execute(
        """
        INSERT INTO asns (threepl_id, brand_id, supplier, created_at, expected_at, status)
        VALUES (%s, %s, %s, %s, %s, 'received')
        RETURNING asn_number
        """,
        (catalog.THREEPL_ID, brand, BRANDS[brand].suppliers[0], PERIOD_START, at),
    ).fetchone()[0]
    conn.execute(
        "UPDATE asns SET carrier = %s WHERE asn_number = %s",
        (freight_carrier_for(asn_number), asn_number),
    )
    conn.execute(
        "INSERT INTO asn_lines (asn_number, sku, expected_qty) VALUES (%s, %s, %s)",
        (asn_number, sku, received),
    )
    receipt = conn.execute(
        "INSERT INTO receipts (threepl_id, brand_id, asn_number, received_at) "
        "VALUES (%s, %s, %s, %s) RETURNING receipt_number",
        (catalog.THREEPL_ID, brand, asn_number, at),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO receipt_lines (receipt_number, sku, received_qty, damaged_qty) "
        "VALUES (%s, %s, %s, %s)",
        (receipt, sku, received, damaged),
    )


def _shipped_orders(
    conn: psycopg.Connection, brand: str, sku: str, orders: int, units: int
) -> list[str]:
    numbers = []
    for i, qty in enumerate(_units_per_order(orders, units)):
        name, city = catalog.CUSTOMERS[i % len(catalog.CUSTOMERS)]
        shipped_at = PERIOD_START + timedelta(days=2, hours=i)
        number = conn.execute(
            """
            INSERT INTO orders (threepl_id, brand_id, ship_to_name, ship_to_city, created_at,
                                ship_by, status, shipped_at)
            VALUES (%s, %s, %s, %s, %s, %s, 'shipped', %s)
            RETURNING order_number
            """,
            (
                catalog.THREEPL_ID,
                brand,
                name,
                city,
                shipped_at - timedelta(hours=6),
                shipped_at + timedelta(days=1),
                shipped_at,
            ),
        ).fetchone()[0]
        carrier, tracking = parcel_for(number)
        conn.execute(
            "UPDATE orders SET carrier = %s, tracking_number = %s WHERE order_number = %s",
            (carrier, tracking, number),
        )
        conn.execute(
            "INSERT INTO order_lines (order_number, sku, qty) VALUES (%s, %s, %s)",
            (number, sku, qty),
        )
        numbers.append(number)
    return numbers


def outcome_checks(
    conn: psycopg.Connection, exception_number: str, scenario: Scenario
) -> list[Check]:
    """Check what the agent did, from the database: the credit, if any."""
    with conn.transaction():  # ends here, so it never blocks the next scenario's reset
        expect = scenario.expect
        checks = []
        if "credit_issued" in expect:
            credit = conn.execute(
                "SELECT amount_cents FROM credits WHERE exception_number = %s",
                (exception_number,),
            ).fetchone()
            got = credit is not None
            wanted = expect["credit_issued"]
            checks.append(Check("credit issued", got is wanted, wanted, got))
            if credit and "credit" in expect:
                cents = round(expect["credit"] * 100)
                checks.append(
                    Check("credit amount", credit[0] == cents, expect["credit"], credit[0] / 100)
                )
        return checks
