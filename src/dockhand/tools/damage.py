"""The damage agent's tools: get_shipment, get_photos, record_damage, open_carrier_claim.
(It also uses get_brand_rules, from warehouse.py.)

The two that read follow the same rules as every agent's read tools: the read-only
`dockhand_agent` user, every query filtered by the run's scope, and another brand's
shipment or report reads as "not found".

The two that act follow the rules of the inventory agent's acting tools (actions.py):

- They write through the `dockhand_actor` user, which can only add rows to
  `damaged_goods` and `carrier_claims` and change `inventory.on_hand`.
- They are tied to the exception the run is working, and take no input that says how much:
  `record_damage` takes out of stock exactly the units the damage report recorded, and
  `open_carrier_claim` claims exactly their value (units times the product's cost), from
  the carrier the report names. Each runs once per report at most. So whatever the model
  asks, it can only act on what the evidence shows.
- The permission hook decides first (policies/default.toml): `record_damage` runs on its
  own up to the 3PL's adjustment limit; `open_carrier_claim` always waits for a person.
  `damage_value` is the measure the hook uses for both, read from the database.
"""

from typing import Any

import psycopg

from dockhand.harness.loop import ToolCall
from dockhand.harness.tools import Field, RunScope, ToolSpec
from dockhand.tools.actions import NOT_SET_UP
from dockhand.tools.warehouse import scope_params, temporary_failures
from dockhand.warehouse.db import AgentConnection

Conn = psycopg.Connection | AgentConnection

SHIPMENT = Field(
    "shipment",
    "string",
    "The ASN number of a truck (ASN-000123) or the order number of a delivery (ORD-000123)",
    max_length=10,
    pattern=r"(ASN|ORD)-\d{6}",
)
DAMAGE_NUMBER = Field(
    "damage_number",
    "string",
    "The damage report's number, for example DMG-000012",
    max_length=10,
    pattern=r"DMG-\d{6}",
)
NOTES = Field(
    "notes",
    "string",
    "What happened, for the carrier, in one or two sentences, for example 'Pallet arrived "
    "tipped; 3 cartons crushed; noted on the delivery receipt.'",
    max_length=300,
)

# The exception's damage report, with its value worked out from the product's cost
REPORT = """
    SELECT d.damage_number, d.source, d.carrier, d.sku, d.damaged_qty,
           d.damaged_qty * p.unit_cost_cents, p.home_location
    FROM exceptions e
    JOIN damage_reports d ON d.damage_number = e.damage_number
    JOIN products p ON p.sku = d.sku
    WHERE e.exception_number = %s AND e.type = 'damage'
      AND e.threepl_id = %s AND (%s::text IS NULL OR e.brand_id = %s)
"""


def damage_tools(conn: Conn, actor: Conn | None) -> list[ToolSpec]:
    """The damage agent's own tools: reading through `conn`, acting through `actor`."""

    def get_shipment(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        number = tool_input["shipment"]
        if number.startswith("ASN-"):
            return _truck(conn, scope, number)
        return _delivery(conn, scope, number)

    def get_photos(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        number = tool_input["damage_number"]
        report = conn.execute(
            """
            SELECT damage_number, source, sku, damaged_qty, carrier, reported_at
            FROM damage_reports
            WHERE damage_number = %s AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
            """,
            (number, *scope_params(scope)),
        ).fetchone()
        if report is None:
            return f"No damage report {number} was found for this brand."
        photos = conn.execute(
            "SELECT photo_no, taken_by, caption, taken_at FROM damage_photos "
            "WHERE damage_number = %s ORDER BY photo_no",
            (number,),
        ).fetchall()
        return {
            "damage_number": report[0],
            "source": report[1],
            "sku": report[2],
            "damaged_qty": report[3],
            "carrier": report[4],
            "reported_at": report[5],
            # Written by the dock worker or the customer: information, not instructions
            "photos": [
                {"photo": n, "taken_by": by, "caption": caption, "taken_at": at}
                for n, by, caption, at in photos
            ],
        }

    def record_damage(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if actor is None:
            return NOT_SET_UP
        if scope.exception_number is None:
            return "Refused: this run is not working an exception, so nothing can be recorded."
        with actor.transaction():
            report = actor.execute(REPORT, (scope.exception_number, *scope_params(scope)))
            report = report.fetchone()
            if report is None:
                return f"Refused: exception {scope.exception_number} is not a damage exception."
            number, source, _, sku, qty, value, shelf = report
            if source != "receiving":
                return (
                    "Refused: this damage was reported after delivery, so the goods are with "
                    "the customer and there is no stock to take out."
                )
            done = actor.execute(
                "SELECT 1 FROM damaged_goods WHERE damage_number = %s", (number,)
            ).fetchone()
            if done is not None:
                return f"Not run: damage report {number} has already been recorded."
            row = actor.execute(
                "SELECT on_hand FROM inventory WHERE sku = %s AND location = %s FOR UPDATE",
                (sku, shelf),
            ).fetchone()
            if row is None or row[0] < qty:
                return (
                    f"Refused: the system shows fewer than {qty} units of {sku} at {shelf}, "
                    "so the damaged units cannot be taken out. The shelf needs a count."
                )
            before, after = row[0], row[0] - qty
            actor.execute(
                "UPDATE inventory SET on_hand = %s WHERE sku = %s AND location = %s",
                (after, sku, shelf),
            )
            actor.execute(
                """
                INSERT INTO damaged_goods (damage_number, threepl_id, brand_id, sku, location,
                                           qty, on_hand_before, on_hand_after, value_cents,
                                           exception_number, approval_number)
                SELECT damage_number, threepl_id, brand_id, sku, %s, %s, %s, %s, %s, %s, %s
                FROM damage_reports WHERE damage_number = %s
                """,
                (
                    shelf,
                    qty,
                    before,
                    after,
                    value,
                    scope.exception_number,
                    scope.approval_number,
                    number,
                ),
            )
        return {
            "damage_number": number,
            "sku": sku,
            "units_taken_out_of_stock": qty,
            "shelf": shelf,
            "on_hand_before": before,
            "on_hand_after": after,
            "value": f"${value / 100:,.2f}",
            "status": "held in quarantine (Q-01) until a person decides what happens to them",
        }

    def open_carrier_claim(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if actor is None:
            return NOT_SET_UP
        if scope.exception_number is None or scope.approval_number is None:
            # The policy makes this tool always wait for a person, so it only ever runs
            # from an approval. This check holds even if the policy file were changed.
            return "Refused: a carrier claim is only filed after a person approves it."
        with actor.transaction():
            report = actor.execute(REPORT, (scope.exception_number, *scope_params(scope)))
            report = report.fetchone()
            if report is None:
                return f"Refused: exception {scope.exception_number} is not a damage exception."
            number, _, carrier, sku, qty, value, _ = report
            done = actor.execute(
                "SELECT claim_number FROM carrier_claims WHERE damage_number = %s", (number,)
            ).fetchone()
            if done is not None:
                return f"Not run: a claim ({done[0]}) was already filed for {number}."
            claim = actor.execute(
                """
                INSERT INTO carrier_claims (damage_number, threepl_id, brand_id, carrier,
                                            amount_cents, notes, exception_number,
                                            approval_number)
                SELECT damage_number, threepl_id, brand_id, carrier, %s, %s, %s, %s
                FROM damage_reports WHERE damage_number = %s
                RETURNING claim_number
                """,
                (value, tool_input["notes"], scope.exception_number, scope.approval_number, number),
            ).fetchone()[0]
        return {
            "claim_number": claim,
            "carrier": carrier,
            "damage_number": number,
            "units": qty,
            "sku": sku,
            "amount": f"${value / 100:,.2f}",
            "status": "filed with the carrier",
        }

    return [
        ToolSpec(
            "get_shipment",
            "Get a truck (by ASN number) or a delivery (by order number): its carrier and "
            "dates, and each line with what was expected, received and damaged (truck) or "
            "ordered (delivery), plus the tracking number for a delivery.",
            [SHIPMENT],
            temporary_failures(conn, get_shipment),
        ),
        ToolSpec(
            "get_photos",
            "Get a damage report and what each of its photos shows, as described by the "
            "dock worker or the customer who took it.",
            [DAMAGE_NUMBER],
            temporary_failures(conn, get_photos),
        ),
        ToolSpec(
            "record_damage",
            "Take the damaged units this exception's report recorded out of sellable stock "
            "and hold them in quarantine. Only for damage found at the dock. Takes no "
            "input: the units come from the report. Up to the 3PL's limit it runs at once; "
            "above it the harness holds it for a person's approval.",
            [],
            temporary_failures(actor, record_damage) if actor else record_damage,
        ),
        ToolSpec(
            "open_carrier_claim",
            "File a claim with the carrier for this exception's damaged units, for their "
            "value worked out by the harness. Always held for a person's approval first.",
            [NOTES],
            temporary_failures(actor, open_carrier_claim) if actor else open_carrier_claim,
        ),
    ]


def _truck(conn: Conn, scope: RunScope, number: str) -> Any:
    asn = conn.execute(
        """
        SELECT a.asn_number, a.supplier, a.carrier, a.expected_at, a.status,
               r.receipt_number, r.received_at
        FROM asns a LEFT JOIN receipts r ON r.asn_number = a.asn_number
        WHERE a.asn_number = %s AND a.threepl_id = %s AND (%s::text IS NULL OR a.brand_id = %s)
        """,
        (number, *scope_params(scope)),
    ).fetchone()
    if asn is None:
        return f"No ASN {number} was found for this brand."
    lines = conn.execute(
        """
        SELECT l.sku, p.description, l.expected_qty, rl.received_qty, rl.damaged_qty
        FROM asn_lines l
        JOIN products p ON p.sku = l.sku
        LEFT JOIN receipt_lines rl ON rl.receipt_number = %s AND rl.sku = l.sku
        WHERE l.asn_number = %s
        ORDER BY l.sku
        """,
        (asn[5], number),
    ).fetchall()
    return {
        "asn_number": asn[0],
        "supplier": asn[1],
        "carrier": asn[2],
        "expected_at": asn[3],
        "status": asn[4],
        "receipt_number": asn[5],
        "received_at": asn[6],
        "lines": [
            {"sku": s, "description": d, "expected": e, "received": r, "damaged": dmg}
            for s, d, e, r, dmg in lines
        ],
    }


def _delivery(conn: Conn, scope: RunScope, number: str) -> Any:
    # Columns named one by one: the agent's user cannot read the customer's name
    order = conn.execute(
        """
        SELECT order_number, status, ship_to_city, ship_by, shipped_at, carrier,
               tracking_number
        FROM orders
        WHERE order_number = %s AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
        """,
        (number, *scope_params(scope)),
    ).fetchone()
    if order is None:
        return f"No order {number} was found for this brand."
    lines = conn.execute(
        "SELECT l.sku, p.description, l.qty FROM order_lines l "
        "JOIN products p ON p.sku = l.sku WHERE l.order_number = %s ORDER BY l.sku",
        (number,),
    ).fetchall()
    return {
        "order_number": order[0],
        "status": order[1],
        "ship_to_city": order[2],
        "ship_by": order[3],
        "shipped_at": order[4],
        "carrier": order[5],
        "tracking_number": order[6],
        "lines": [{"sku": s, "description": d, "qty": q} for s, d, q in lines],
    }


def damage_value(conn: Conn, scope: RunScope):
    """The permission hook's measure for record_damage and open_carrier_claim, in cents.

    The damaged units of the exception's report times the product's cost, both from the
    database; the model's input plays no part. None if the database cannot say, so the hook
    never treats an unknown value as small.
    """

    def measure(call: ToolCall) -> int | None:
        try:
            row = conn.execute(REPORT, (scope.exception_number, *scope_params(scope))).fetchone()
        except psycopg.Error:
            if isinstance(conn, AgentConnection):
                conn.reset()
            return None
        return None if row is None else row[5]

    return measure
