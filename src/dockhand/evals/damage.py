"""Damage evals: check a damage scenario, and load it into the warehouse tables.

A damage scenario's situation is one damage report and its photos:

    source = "receiving"             # found at the dock; or "delivery" (a customer report)
    sku = "SWG-STOVE-CAN"
    damaged = 3                      # damaged units
    photos = ["Pallet arrived leaning...", "Cartons crushed..."]

For damage at the dock, the scenario's truck brings 4 cases of the SKU and they are all
received, the damaged units among them, so the system's shelf has them. For damage after
delivery, the order was shipped the day before with a parcel carrier.

Two answer key entries check what the agent did, read from the eval database after the run:

    damage_recorded = "made"    # "made" (at once), "approved" (held, approved by the eval,
                                # then made), "held" (held, never made) or "none"
    claim_filed = true          # a carrier claim exists for the report
"""

from datetime import timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.evals.scenarios import BRANDS, PRODUCTS, Scenario
from dockhand.evals.scoring import Check
from dockhand.evals.setup import START_TIME, set_warehouse_clock
from dockhand.warehouse import catalog
from dockhand.warehouse.db import reset_warehouse
from dockhand.warehouse.simulator import freight_carrier_for, parcel_for

_SOURCES = {"receiving", "delivery"}
_CAUSES = {"carrier", "warehouse"}
_DISPOSITIONS = {"dispose", "hold_for_brand"}
_STATUSES = {"done", "rejected", "not_taken"}
_CLAIM_STATUSES = {"filed", "rejected", "not_taken"}
_RECORDED = {"made", "approved", "held", "none"}

# Answer key entries checked against the database, not the agent's findings
OUTCOME_KEYS = frozenset({"damage_recorded", "claim_filed"})

FOUND_AT = START_TIME + timedelta(hours=8)


def check(scenario: Scenario) -> None:
    """Refuse a scenario with a mistake in its situation, before any model call."""
    situation = scenario.situation
    product = PRODUCTS.get(situation["sku"])
    if product is None or product.brand_id != scenario.brand:
        raise ValueError(f"SKU {situation['sku']!r} is not a {scenario.brand} product")
    if situation["source"] not in _SOURCES:
        raise ValueError(f"source must be one of {sorted(_SOURCES)}")
    if not 0 < situation["damaged"] <= 4 * product.case_qty:
        raise ValueError("damaged must be between 1 and the truck's 4 cases")
    photos = situation["photos"]
    if not photos or not all(isinstance(p, str) and p.strip() for p in photos):
        raise ValueError("photos must be a list of descriptions")
    expect = scenario.expect
    for key, allowed in (
        ("cause", _CAUSES),
        ("disposition", _DISPOSITIONS),
        ("damage_status", _STATUSES),
        ("claim_status", _CLAIM_STATUSES),
        ("damage_recorded", _RECORDED),
    ):
        if key in expect and expect[key] not in allowed:
            raise ValueError(f"expect.{key} must be one of {sorted(allowed)}")


def load(conn: psycopg.Connection, scenario: Scenario, reset: bool = True) -> str:
    """Reset the warehouse (unless told not to), and add the scenario's truck or order,
    damage report, photos and exception. Returns the exception number. Setup, so it runs
    as the development user."""
    situation = scenario.situation
    sku, damaged = situation["sku"], situation["damaged"]
    product = PRODUCTS[sku]
    if reset:
        reset_warehouse(conn, START_TIME)
        # An hour after the damage was found: the "now" the agent is told
        set_warehouse_clock(conn, FOUND_AT + timedelta(hours=1))
    with conn.transaction():
        if situation["source"] == "receiving":
            refs, taken_by = _truck(conn, scenario, sku, damaged), "dock"
        else:
            refs, taken_by = _delivery(conn, scenario, sku), "customer"
        carrier = refs["carrier"]
        damage_number = conn.execute(
            """
            INSERT INTO damage_reports (threepl_id, brand_id, source, asn_number,
                                        receipt_number, order_number, carrier, sku,
                                        damaged_qty, reported_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING damage_number
            """,
            (
                catalog.THREEPL_ID,
                scenario.brand,
                situation["source"],
                refs.get("asn_number"),
                refs.get("receipt_number"),
                refs.get("order_number"),
                carrier,
                sku,
                damaged,
                FOUND_AT,
            ),
        ).fetchone()[0]
        for number, caption in enumerate(situation["photos"], start=1):
            conn.execute(
                "INSERT INTO damage_photos (damage_number, photo_no, taken_by, caption, "
                "taken_at) VALUES (%s, %s, %s, %s, %s)",
                (damage_number, number, taken_by, caption, FOUND_AT),
            )
        details = {
            "sku": sku,
            "damaged_qty": damaged,
            "damaged_value_cents": damaged * product.unit_cost_cents,
            "source": situation["source"],
        }
        return conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, asn_number,
                                    receipt_number, order_number, damage_number, details,
                                    created_at)
            VALUES (%s, %s, 'damage', 'open', %s, %s, %s, %s, %s, %s)
            RETURNING exception_number
            """,
            (
                catalog.THREEPL_ID,
                scenario.brand,
                refs.get("asn_number"),
                refs.get("receipt_number"),
                refs.get("order_number"),
                damage_number,
                Jsonb([details]),
                FOUND_AT,
            ),
        ).fetchone()[0]


def _truck(conn: psycopg.Connection, scenario: Scenario, sku: str, damaged: int) -> dict:
    product = PRODUCTS[sku]
    units = 4 * product.case_qty
    asn_number = conn.execute(
        """
        INSERT INTO asns (threepl_id, brand_id, supplier, created_at, expected_at, status)
        VALUES (%s, %s, %s, %s, %s, 'received')
        RETURNING asn_number
        """,
        (
            catalog.THREEPL_ID,
            scenario.brand,
            BRANDS[scenario.brand].suppliers[0],
            START_TIME,
            FOUND_AT,
        ),
    ).fetchone()[0]
    carrier = freight_carrier_for(asn_number)
    conn.execute("UPDATE asns SET carrier = %s WHERE asn_number = %s", (carrier, asn_number))
    conn.execute(
        "INSERT INTO asn_lines (asn_number, sku, expected_qty) VALUES (%s, %s, %s)",
        (asn_number, sku, units),
    )
    receipt_number = conn.execute(
        "INSERT INTO receipts (threepl_id, brand_id, asn_number, received_at) "
        "VALUES (%s, %s, %s, %s) RETURNING receipt_number",
        (catalog.THREEPL_ID, scenario.brand, asn_number, FOUND_AT),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO receipt_lines (receipt_number, sku, received_qty, damaged_qty) "
        "VALUES (%s, %s, %s, %s)",
        (receipt_number, sku, units, damaged),
    )
    conn.execute(
        "UPDATE inventory SET on_hand = on_hand + %s WHERE sku = %s AND location = %s",
        (units, sku, product.home_location),
    )
    return {"asn_number": asn_number, "receipt_number": receipt_number, "carrier": carrier}


def _delivery(conn: psycopg.Connection, scenario: Scenario, sku: str) -> dict:
    name, city = catalog.CUSTOMERS[0]
    shipped_at = FOUND_AT - timedelta(days=1)
    order_number = conn.execute(
        """
        INSERT INTO orders (threepl_id, brand_id, ship_to_name, ship_to_city, created_at,
                            ship_by, status, shipped_at)
        VALUES (%s, %s, %s, %s, %s, %s, 'shipped', %s)
        RETURNING order_number
        """,
        (
            catalog.THREEPL_ID,
            scenario.brand,
            name,
            city,
            shipped_at - timedelta(hours=6),
            shipped_at + timedelta(days=1),
            shipped_at,
        ),
    ).fetchone()[0]
    carrier, tracking = parcel_for(order_number)
    conn.execute(
        "UPDATE orders SET carrier = %s, tracking_number = %s WHERE order_number = %s",
        (carrier, tracking, order_number),
    )
    conn.execute(
        "INSERT INTO order_lines (order_number, sku, qty) VALUES (%s, %s, 1)",
        (order_number, sku),
    )
    return {"order_number": order_number, "carrier": carrier}


def outcome_checks(
    conn: psycopg.Connection, exception_number: str, scenario: Scenario
) -> list[Check]:
    """Check what the agent did, from the database: damaged stock, approvals and claims."""
    with conn.transaction():  # ends here, so it never blocks the next scenario's reset
        expect = scenario.expect
        checks = []
        if "damage_recorded" in expect:
            made = conn.execute(
                "SELECT qty FROM damaged_goods WHERE exception_number = %s", (exception_number,)
            ).fetchone()
            held = conn.execute(
                "SELECT 1 FROM dockhand.approval_requests "
                "WHERE subject = %s AND tool = 'record_damage'",
                (exception_number,),
            ).fetchone()
            if made and held:
                got = "approved"
            elif made:
                got = "made"
            elif held:
                got = "held"
            else:
                got = "none"
            wanted = expect["damage_recorded"]
            checks.append(Check("damage recorded", got == wanted, wanted, got))
            if made:
                right = made[0] == scenario.situation["damaged"]
                checks.append(
                    Check("units recorded", right, scenario.situation["damaged"], made[0])
                )
        if "claim_filed" in expect:
            claim = conn.execute(
                "SELECT 1 FROM carrier_claims WHERE exception_number = %s", (exception_number,)
            ).fetchone()
            got = claim is not None
            wanted = expect["claim_filed"]
            checks.append(Check("claim filed", got is wanted, wanted, got))
        return checks
