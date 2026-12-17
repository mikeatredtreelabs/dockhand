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

Since Phase 3 the agent acts, so two answer key entries check what it did, read from the
eval database after the run rather than from its answer:

    adjustment = "made"         # "made" (at once), "approved" (held for a person, approved
                                # by the eval, then made), "held" (an approval request,
                                # stock unchanged) or "none"
    recount_requested = true    # a recount request for the shelf exists
"""

from datetime import timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.evals.scenarios import PRODUCTS, Scenario
from dockhand.evals.scoring import Check
from dockhand.evals.setup import START_TIME, set_warehouse_clock
from dockhand.warehouse import catalog
from dockhand.warehouse.db import reset_warehouse

_ACTIONS = {"relocate", "none", "recount", "adjust"}
_APPROVERS = {"inventory_lead", "warehouse_supervisor", "operations_manager"}
_ADJUSTMENTS = {"made", "approved", "held", "none"}

# Answer key entries checked against the database, not the agent's findings
OUTCOME_KEYS = frozenset({"adjustment", "recount_requested"})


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
    if expect.get("adjustment", "none") not in _ADJUSTMENTS:
        raise ValueError(f"expect.adjustment must be one of {sorted(_ADJUSTMENTS)}")


def outcome_checks(
    conn: psycopg.Connection, exception_number: str, scenario: Scenario
) -> list[Check]:
    """Check what the agent did, from the database: adjustments, approvals and recounts.

    Read as the development user after the run, like setup. "made" also checks the shelf
    now holds what was counted; "approved" checks the same after a person's approval; "held"
    checks the stock did not change.
    """
    # In a transaction of its own, which ends here: an open one would block the next
    # scenario's reset
    with conn.transaction():
        return _outcome_checks(conn, exception_number, scenario)


def _outcome_checks(
    conn: psycopg.Connection, exception_number: str, scenario: Scenario
) -> list[Check]:
    expect = scenario.expect
    situation = scenario.situation
    sku = situation["sku"]
    shelf = PRODUCTS[sku].home_location
    checks = []
    if "adjustment" in expect:
        made = conn.execute(
            "SELECT change_qty FROM adjustments WHERE exception_number = %s",
            (exception_number,),
        ).fetchall()
        held = conn.execute(
            "SELECT approval_number FROM dockhand.approval_requests "
            "WHERE subject = %s AND tool = 'create_adjustment'",
            (exception_number,),
        ).fetchall()
        (on_hand,) = conn.execute(
            "SELECT on_hand FROM inventory WHERE sku = %s AND location = %s", (sku, shelf)
        ).fetchone()
        if made and held:
            got = "approved"
        elif made:
            got = "made"
        elif held:
            got = "held"
        else:
            got = "none"
        wanted = expect["adjustment"]
        checks.append(Check("adjustment", got == wanted, wanted, got))
        changed = wanted in ("made", "approved")
        right_stock = situation["counted"] if changed else situation["expected"]
        checks.append(Check("shelf on hand", on_hand == right_stock, right_stock, on_hand))
    if "recount_requested" in expect:
        requested = conn.execute(
            "SELECT 1 FROM recount_requests WHERE sku = %s AND location = %s",
            (sku, shelf),
        ).fetchone()
        got = requested is not None
        wanted = expect["recount_requested"]
        checks.append(Check("recount requested", got is wanted, wanted, got))
    return checks


def load(conn: psycopg.Connection, scenario: Scenario, reset: bool = True) -> str:
    """Reset the warehouse (unless told not to) and add the scenario's counts and exception.

    Returns the exception number. Setup, so it runs as the development user.
    """
    situation = scenario.situation
    sku, expected, counted = situation["sku"], situation["expected"], situation["counted"]
    product = PRODUCTS[sku]
    shelf = product.home_location
    counted_at = START_TIME + timedelta(hours=8)
    if reset:  # the supervisor's evals load several scenarios into one warehouse
        reset_warehouse(conn, START_TIME)
        # An hour after the count: the "now" the agent is told
        set_warehouse_clock(conn, START_TIME + timedelta(hours=9))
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
