"""Billing: what a brand owes for one week, worked out from the warehouse's own records.

A 3PL bills each brand for four things (the invoice's four lines, in this order):

1. receiving: each unit received from the brand's trucks;
2. storage: each pallet in storage when the week closed;
3. orders: each order shipped;
4. extra_units: each unit shipped beyond the first in an order.

Prices come from the brand's rate card, and two contract terms change the quantities:
some brands are not charged receiving on units that arrived damaged, and some get a
number of pallets stored free each week.

`price` is plain arithmetic with no database, so it is easy to test and to read. The same
function is used to make each invoice (the simulator) and to re-price a disputed line
(the billing agent's draft_credit tool), so a credit is always the difference between
what was billed and what this code says was owed.
"""

import math
from dataclasses import dataclass, field, replace
from datetime import datetime

import psycopg

from dockhand.warehouse import catalog
from dockhand.warehouse.catalog import RateCard

CHARGE_TYPES = ("receiving", "storage", "orders", "extra_units")
LINE_NO = {charge: number for number, charge in enumerate(CHARGE_TYPES, start=1)}


@dataclass(frozen=True)
class Activity:
    """What happened for one brand in one week, from the warehouse's records."""

    receipts: list[tuple[str, int, int]]  # (receipt number, units received, units damaged)
    orders: list[tuple[str, int]]  # (order number, units shipped)
    pallets: int | None  # in storage when the week closed; None if never counted

    @property
    def units_received(self) -> int:
        return sum(received for _, received, _ in self.receipts)

    @property
    def units_damaged(self) -> int:
        return sum(damaged for _, _, damaged in self.receipts)

    @property
    def units_shipped(self) -> int:
        return sum(units for _, units in self.orders)


@dataclass(frozen=True)
class Line:
    charge_type: str
    qty: int
    rate_cents: int
    billed_orders: tuple[str, ...] = field(default=())

    @property
    def line_no(self) -> int:
        return LINE_NO[self.charge_type]

    @property
    def amount_cents(self) -> int:
        return self.qty * self.rate_cents


def price(activity: Activity, card: RateCard) -> dict[str, Line]:
    """The four lines a correct invoice has for this week's activity and contract."""
    receiving = activity.units_received
    if not card.bill_damaged_receiving:
        receiving -= activity.units_damaged
    pallets = activity.pallets or 0
    return {
        "receiving": Line("receiving", receiving, card.receiving_per_unit_cents),
        "storage": Line(
            "storage", max(0, pallets - card.free_pallets), card.storage_per_pallet_week_cents
        ),
        "orders": Line(
            "orders",
            len(activity.orders),
            card.pick_per_order_cents,
            tuple(number for number, _ in activity.orders),
        ),
        "extra_units": Line(
            "extra_units",
            activity.units_shipped - len(activity.orders),
            card.pick_per_extra_unit_cents,
        ),
    }


# The queries below take any connection that can read the tables: the development user
# (simulator), the read-only agent user, or the acting user. Every one is filtered by the
# 3PL and the brand.


def rate_card(conn, threepl_id: str, brand_id: str) -> RateCard | None:
    row = conn.execute(
        """
        SELECT brand_id, receiving_per_unit_cents, storage_per_pallet_week_cents,
               pick_per_order_cents, pick_per_extra_unit_cents, bill_damaged_receiving,
               free_pallets
        FROM rate_cards WHERE threepl_id = %s AND brand_id = %s
        """,
        (threepl_id, brand_id),
    ).fetchone()
    return None if row is None else RateCard(*row)


def week_activity(conn, threepl_id: str, brand_id: str, start: datetime, end: datetime) -> Activity:
    """The brand's receipts and shipped orders from start up to (not including) end, and
    the pallets counted when the week closed (at end)."""
    receipts = conn.execute(
        """
        SELECT r.receipt_number, sum(l.received_qty)::int, sum(l.damaged_qty)::int
        FROM receipts r JOIN receipt_lines l ON l.receipt_number = r.receipt_number
        WHERE r.threepl_id = %s AND r.brand_id = %s
          AND r.received_at >= %s AND r.received_at < %s
        GROUP BY r.receipt_number
        ORDER BY r.receipt_number
        """,
        (threepl_id, brand_id, start, end),
    ).fetchall()
    orders = conn.execute(
        """
        SELECT o.order_number, sum(l.qty)::int
        FROM orders o JOIN order_lines l ON l.order_number = o.order_number
        WHERE o.threepl_id = %s AND o.brand_id = %s AND o.status = 'shipped'
          AND o.shipped_at >= %s AND o.shipped_at < %s
        GROUP BY o.order_number
        ORDER BY o.order_number
        """,
        (threepl_id, brand_id, start, end),
    ).fetchall()
    snapshot = conn.execute(
        "SELECT pallets FROM storage_snapshots "
        "WHERE threepl_id = %s AND brand_id = %s AND taken_at = %s",
        (threepl_id, brand_id, end),
    ).fetchone()
    return Activity(
        receipts=[tuple(row) for row in receipts],
        orders=[tuple(row) for row in orders],
        pallets=None if snapshot is None else snapshot[0],
    )


def count_pallets(conn: psycopg.Connection, brand_id: str) -> int:
    """Pallets the brand has in storage now: each product's cases, rounded up to whole
    pallets of catalog.CASES_PER_PALLET cases. Used by the simulator when a week closes."""
    rows = conn.execute(
        """
        SELECT sum(i.on_hand)::int, p.case_qty
        FROM inventory i JOIN products p ON p.sku = i.sku
        WHERE i.brand_id = %s
        GROUP BY p.sku, p.case_qty
        ORDER BY p.sku
        """,
        (brand_id,),
    ).fetchall()
    per_pallet = catalog.CASES_PER_PALLET
    return sum(math.ceil(units / (case_qty * per_pallet)) for units, case_qty in rows if units)


# Invoice mistakes, as real invoices go wrong (see the billing procedure). Used by the
# simulator to plant one now and then, and by the evals to set up a scenario.
MISTAKES = ("wrong_rate", "double_billed", "contract_term")


def possible_mistakes(lines: dict[str, Line], activity: Activity, card: RateCard) -> list:
    """(kind, charge) pairs that would change this invoice."""
    choices = [("wrong_rate", c) for c, line in lines.items() if line.qty > 0]
    if lines["orders"].qty > 0:
        choices.append(("double_billed", "orders"))
    if not card.bill_damaged_receiving and activity.units_damaged > 0:
        choices.append(("contract_term", "receiving"))
    if card.free_pallets and activity.pallets:
        choices.append(("contract_term", "storage"))
    return choices


def with_mistake(line: Line, kind: str, activity: Activity, twice: str | None = None) -> Line:
    """The line with one mistake in it.

    wrong_rate: last year's price, before the contract renewal, about 20% higher.
    double_billed: the order `twice` billed a second time.
    contract_term: the brand's term ignored (damaged units charged, or no free pallets).
    """
    if kind == "wrong_rate":
        higher = line.rate_cents + max(5, round(line.rate_cents * 0.2 / 5) * 5)
        return replace(line, rate_cents=higher)
    if kind == "double_billed":
        if twice is None:
            raise ValueError("double_billed needs the order billed twice")
        orders = tuple(sorted((*line.billed_orders, twice)))
        return replace(line, qty=line.qty + 1, billed_orders=orders)
    if kind == "contract_term" and line.charge_type == "receiving":
        return replace(line, qty=activity.units_received)
    if kind == "contract_term" and line.charge_type == "storage":
        return replace(line, qty=activity.pallets or 0)
    raise ValueError(f"no {kind} mistake for a {line.charge_type} line")


def save_invoice(
    conn: psycopg.Connection,
    threepl_id: str,
    brand_id: str,
    start: datetime,
    end: datetime,
    lines: dict[str, Line],
) -> str:
    """Write an invoice and its lines (setup: simulator and evals). Returns its number."""
    number = conn.execute(
        "INSERT INTO invoices (threepl_id, brand_id, period_start, period_end, issued_at) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING invoice_number",
        (threepl_id, brand_id, start, end, end),
    ).fetchone()[0]
    for line in lines.values():
        conn.execute(
            """
            INSERT INTO invoice_lines (invoice_number, line_no, charge_type, qty, rate_cents,
                                       amount_cents, billed_orders)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                number,
                line.line_no,
                line.charge_type,
                line.qty,
                line.rate_cents,
                line.amount_cents,
                list(line.billed_orders),
            ),
        )
    return number
