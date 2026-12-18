"""Receiving evals: check a receiving scenario, and load it into the warehouse tables.

A receiving scenario's situation is one ASN and what was counted against it:

    asn_brand = "switchgrass"        # optional: the ASN belongs to another brand
    supplier = "..."                 # optional: the ASN's supplier name

    [[lines]]                        # one per SKU on the ASN
    sku = "KRC-DECAF-12"
    expected = 60
    received = 57

It may also give the brand's earlier shortages, which get_history reads (memory across
sessions). Each is a past truck with one short SKU, a resolved exception:

    [[history]]
    days_ago = 20                    # before this scenario's truck
    sku = "KRC-DECAF-12"
    expected = 60
    received = 55
    supplier = "..."                 # optional: defaults to this scenario's supplier

Its answer key may also list the SKUs a correct answer must report as short:

    [[expect.short]]
    sku = "KRC-DECAF-12"
    units_short = 3
    above_tolerance = true
"""

from datetime import datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.evals.scenarios import BRANDS, PRODUCTS, Scenario
from dockhand.evals.setup import START_TIME, set_warehouse_clock
from dockhand.warehouse import catalog
from dockhand.warehouse.db import reset_warehouse


def check(scenario: Scenario) -> None:
    """Refuse a scenario with a mistake in its situation, before any model call."""
    situation = scenario.situation
    asn_brand = situation.get("asn_brand", scenario.brand)
    if asn_brand not in BRANDS:
        raise ValueError(f"unknown brand {asn_brand!r}")
    if not situation.get("lines"):
        raise ValueError("a receiving scenario needs at least one [[lines]] entry")
    for line in situation["lines"]:
        product = PRODUCTS.get(line["sku"])
        if product is None or product.brand_id != asn_brand:
            raise ValueError(f"SKU {line['sku']!r} is not a {asn_brand} product")
        if line["expected"] <= 0 or line["received"] < 0:
            raise ValueError(f"SKU {line['sku']!r}: quantities must be positive")
    for past in situation.get("history", []):
        if {"days_ago", "sku", "expected", "received"} - set(past):
            raise ValueError("each [[history]] needs days_ago, sku, expected and received")
        product = PRODUCTS.get(past["sku"])
        if product is None or product.brand_id != scenario.brand:
            raise ValueError(f"history SKU {past['sku']!r} is not a {scenario.brand} product")
        if not 0 < past["received"] < past["expected"] or past["days_ago"] <= 0:
            raise ValueError(f"history SKU {past['sku']!r}: must be a shortage, in the past")
    for item in scenario.expect.get("short", []):
        if {"sku", "units_short", "above_tolerance"} - set(item):
            raise ValueError("each [[expect.short]] needs sku, units_short and above_tolerance")


def load(conn: psycopg.Connection, scenario: Scenario, reset: bool = True) -> str:
    """Reset the warehouse (unless told not to) and add the scenario's ASN, receipt and exception.

    Returns the exception number. Setup, so it runs as the development user.
    """
    situation = scenario.situation
    asn_brand = situation.get("asn_brand", scenario.brand)
    supplier = situation.get("supplier", BRANDS[asn_brand].suppliers[0])
    if reset:  # the supervisor's evals load several scenarios into one warehouse
        reset_warehouse(conn, START_TIME)
        # An hour after the truck arrived: the "now" the agent is told
        set_warehouse_clock(conn, START_TIME + timedelta(hours=9))
    arrived = START_TIME + timedelta(hours=8)
    for past in situation.get("history", []):
        add_shortage(
            conn,
            scenario.brand,
            past.get("supplier", supplier),
            [past],
            arrived - timedelta(days=past["days_ago"]),
            status="resolved",
        )
    return add_shortage(
        conn, scenario.brand, supplier, situation["lines"], arrived, asn_brand=asn_brand
    )


def add_shortage(
    conn: psycopg.Connection,
    brand: str,
    supplier: str,
    lines: list[dict],
    arrived: datetime,
    status: str = "open",
    asn_brand: str | None = None,
) -> str:
    """Add one truck (ASN and receipt) and the exception raised for its short lines.

    The ASN belongs to asn_brand (the exception's brand unless a scenario says otherwise).
    Returns the exception number.
    """
    asn_brand = asn_brand or brand
    created = arrived - timedelta(hours=8)
    with conn.transaction():
        asn_number = conn.execute(
            """
            INSERT INTO asns (threepl_id, brand_id, supplier, created_at, expected_at, status)
            VALUES (%s, %s, %s, %s, %s, 'received')
            RETURNING asn_number
            """,
            (catalog.THREEPL_ID, asn_brand, supplier, created, arrived),
        ).fetchone()[0]
        receipt_number = conn.execute(
            """
            INSERT INTO receipts (threepl_id, brand_id, asn_number, received_at)
            VALUES (%s, %s, %s, %s)
            RETURNING receipt_number
            """,
            (catalog.THREEPL_ID, asn_brand, asn_number, arrived),
        ).fetchone()[0]
        for line in lines:
            conn.execute(
                "INSERT INTO asn_lines (asn_number, sku, expected_qty) VALUES (%s, %s, %s)",
                (asn_number, line["sku"], line["expected"]),
            )
            conn.execute(
                "INSERT INTO receipt_lines (receipt_number, sku, received_qty) VALUES (%s, %s, %s)",
                (receipt_number, line["sku"], line["received"]),
            )

        # The exception the warehouse system raised, with one entry per short line, the
        # same shape the simulator writes. Its brand is the run's scope, which in one
        # scenario deliberately differs from the ASN's brand.
        details = [
            {
                "sku": line["sku"],
                "expected_qty": line["expected"],
                "received_qty": line["received"],
                "short_qty": line["expected"] - line["received"],
                "short_value_cents": (line["expected"] - line["received"])
                * PRODUCTS[line["sku"]].unit_cost_cents,
            }
            for line in lines
            if line["received"] < line["expected"]
        ]
        return conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, asn_number,
                                    receipt_number, details, created_at)
            VALUES (%s, %s, 'receiving_shortage', %s, %s, %s, %s, %s)
            RETURNING exception_number
            """,
            (
                catalog.THREEPL_ID,
                brand,
                status,
                asn_number,
                receipt_number,
                Jsonb(details),
                arrived,
            ),
        ).fetchone()[0]
