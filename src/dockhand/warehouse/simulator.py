"""The warehouse simulator: makes the demo warehouse busy.

It plays the part of the 3PL's warehouse management system. Each call to step() moves
simulated time forward one hour and does what a warehouse does in that hour:

1. Unload trucks that are due: count what arrived, record a receipt, put the goods on the
   shelf, and raise an exception if fewer units arrived than the ASN promised.
2. Ship open orders that have enough stock.
3. Maybe receive a new ASN from a supplier (a truck on its way).
4. Receive some new customer orders.

Randomness comes from one random.Random seeded at the start, and every query that feeds a
decision has an ORDER BY, so the same seed from a fresh reset always produces the same data.
That makes tests and, later, evals repeatable.
"""

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.warehouse import catalog
from dockhand.warehouse.matching import find_shortages

STEP = timedelta(hours=1)
UNIT_COSTS = {product.sku: product.unit_cost_cents for product in catalog.PRODUCTS}


@dataclass
class StepSummary:
    """What happened in one simulated hour. Used for printing and for tests."""

    sim_time: datetime
    asns_created: list[str] = field(default_factory=list)
    receipts_created: list[str] = field(default_factory=list)
    exceptions_created: list[str] = field(default_factory=list)
    orders_created: list[str] = field(default_factory=list)
    orders_shipped: list[str] = field(default_factory=list)


class WarehouseSimulator:
    def __init__(
        self,
        conn: psycopg.Connection,
        seed: int | None = None,
        shortage_rate: float = 0.3,
        new_asn_rate: float = 0.4,
        max_orders_per_step: int = 3,
    ):
        """
        shortage_rate: chance that an arriving truck is short on at least one line.
        new_asn_rate: chance that a new ASN arrives in a given hour.
        max_orders_per_step: each hour brings between 0 and this many new orders.
        """
        self.conn = conn
        # Not for security: a seeded generator is what makes runs repeatable
        self.rng = random.Random(seed)  # noqa: S311
        self.shortage_rate = shortage_rate
        self.new_asn_rate = new_asn_rate
        self.max_orders_per_step = max_orders_per_step

    def run(self, steps: int) -> list[StepSummary]:
        return [self.step() for _ in range(steps)]

    def step(self) -> StepSummary:
        """Simulate one hour. Runs in one transaction, so a crash leaves no half-done hour."""
        with self.conn.transaction():
            now = self._read_clock()
            summary = StepSummary(sim_time=now)
            self._receive_due_trucks(now, summary)
            self._ship_open_orders(now, summary)
            self._maybe_create_asn(now, summary)
            self._create_orders(now, summary)
            self.conn.execute(
                "UPDATE simulator_clock SET sim_time = %s, steps = steps + 1 WHERE id = 1",
                (now + STEP,),
            )
        return summary

    def _read_clock(self) -> datetime:
        row = self.conn.execute("SELECT sim_time FROM simulator_clock WHERE id = 1").fetchone()
        if row is None:
            raise RuntimeError("Warehouse is not set up. Run with --reset first.")
        return row[0]

    # 1. Receiving ---------------------------------------------------------------------

    def _receive_due_trucks(self, now: datetime, summary: StepSummary) -> None:
        due_asns = self.conn.execute(
            """
            SELECT asn_number, brand_id FROM asns
            WHERE status = 'in_transit' AND expected_at <= %s
            ORDER BY asn_number
            """,
            (now,),
        ).fetchall()

        for asn_number, brand_id in due_asns:
            expected = dict(
                self.conn.execute(
                    "SELECT sku, expected_qty FROM asn_lines WHERE asn_number = %s ORDER BY sku",
                    (asn_number,),
                ).fetchall()
            )
            received = self._count_truck(expected)

            receipt_number = self.conn.execute(
                """
                INSERT INTO receipts (threepl_id, brand_id, asn_number, received_at)
                VALUES (%s, %s, %s, %s)
                RETURNING receipt_number
                """,
                (catalog.THREEPL_ID, brand_id, asn_number, now),
            ).fetchone()[0]
            summary.receipts_created.append(receipt_number)

            for sku, qty in received.items():
                self.conn.execute(
                    "INSERT INTO receipt_lines (receipt_number, sku, received_qty) "
                    "VALUES (%s, %s, %s)",
                    (receipt_number, sku, qty),
                )
                # Each product has one home location for now, so one row per SKU
                self.conn.execute(
                    "UPDATE inventory SET on_hand = on_hand + %s WHERE sku = %s",
                    (qty, sku),
                )
            self.conn.execute(
                "UPDATE asns SET status = 'received' WHERE asn_number = %s", (asn_number,)
            )

            # The check a real warehouse system runs: did we get what the ASN promised?
            shortages = find_shortages(expected, received, UNIT_COSTS)
            if shortages:
                exception_number = self.conn.execute(
                    """
                    INSERT INTO exceptions (threepl_id, brand_id, type, status,
                                            asn_number, receipt_number, details, created_at)
                    VALUES (%s, %s, 'receiving_shortage', 'open', %s, %s, %s, %s)
                    RETURNING exception_number
                    """,
                    (
                        catalog.THREEPL_ID,
                        brand_id,
                        asn_number,
                        receipt_number,
                        Jsonb([shortage.as_dict() for shortage in shortages]),
                        now,
                    ),
                ).fetchone()[0]
                summary.exceptions_created.append(exception_number)

    def _count_truck(self, expected: dict[str, int]) -> dict[str, int]:
        """Decide how many units of each SKU actually arrived.

        Most trucks match the ASN exactly. With probability shortage_rate, one or more
        lines come up short by 1% to 20% (at least one unit). The range is wide on
        purpose: some shortages fall inside a brand's tolerance and some do not.
        """
        received = dict(expected)
        if self.rng.random() < self.shortage_rate:
            skus = sorted(expected)
            short_skus = self.rng.sample(skus, self.rng.randint(1, len(skus)))
            for sku in short_skus:
                missing = max(1, round(expected[sku] * self.rng.uniform(0.01, 0.20)))
                received[sku] = expected[sku] - missing
        return received

    # 2. Shipping ----------------------------------------------------------------------

    def _ship_open_orders(self, now: datetime, summary: StepSummary) -> None:
        """Ship every open order placed before this hour that has enough stock.

        An order without enough stock stays open. In Phase 2 that becomes a short-pick
        exception for the fulfillment agent.
        """
        open_orders = self.conn.execute(
            "SELECT order_number FROM orders WHERE status = 'open' AND created_at < %s "
            "ORDER BY order_number",
            (now,),
        ).fetchall()

        for (order_number,) in open_orders:
            lines = self.conn.execute(
                """
                SELECT l.sku, l.qty, i.on_hand
                FROM order_lines l JOIN inventory i ON i.sku = l.sku
                WHERE l.order_number = %s
                ORDER BY l.sku
                """,
                (order_number,),
            ).fetchall()
            if any(on_hand < qty for _, qty, on_hand in lines):
                continue
            for sku, qty, _ in lines:
                self.conn.execute(
                    "UPDATE inventory SET on_hand = on_hand - %s WHERE sku = %s", (qty, sku)
                )
            self.conn.execute(
                "UPDATE orders SET status = 'shipped', shipped_at = %s WHERE order_number = %s",
                (now, order_number),
            )
            summary.orders_shipped.append(order_number)

    # 3. New ASNs ----------------------------------------------------------------------

    def _maybe_create_asn(self, now: datetime, summary: StepSummary) -> None:
        if self.rng.random() >= self.new_asn_rate:
            return
        brand = self.rng.choice(catalog.BRANDS)
        products = _products_of(brand.id)
        chosen = self.rng.sample(products, self.rng.randint(1, len(products)))
        expected_at = now + timedelta(hours=self.rng.randint(1, 6))

        asn_number = self.conn.execute(
            """
            INSERT INTO asns (threepl_id, brand_id, supplier, created_at, expected_at, status)
            VALUES (%s, %s, %s, %s, %s, 'in_transit')
            RETURNING asn_number
            """,
            (catalog.THREEPL_ID, brand.id, self.rng.choice(brand.suppliers), now, expected_at),
        ).fetchone()[0]
        for product in chosen:
            cases = self.rng.randint(2, 10)
            self.conn.execute(
                "INSERT INTO asn_lines (asn_number, sku, expected_qty) VALUES (%s, %s, %s)",
                (asn_number, product.sku, cases * product.case_qty),
            )
        summary.asns_created.append(asn_number)

    # 4. New orders --------------------------------------------------------------------

    def _create_orders(self, now: datetime, summary: StepSummary) -> None:
        for _ in range(self.rng.randint(0, self.max_orders_per_step)):
            brand = self.rng.choice(catalog.BRANDS)
            products = _products_of(brand.id)
            chosen = self.rng.sample(products, self.rng.randint(1, 2))
            name, city = self.rng.choice(catalog.CUSTOMERS)

            order_number = self.conn.execute(
                """
                INSERT INTO orders (threepl_id, brand_id, ship_to_name, ship_to_city,
                                    created_at, ship_by, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'open')
                RETURNING order_number
                """,
                (catalog.THREEPL_ID, brand.id, name, city, now, now + timedelta(days=2)),
            ).fetchone()[0]
            for product in chosen:
                self.conn.execute(
                    "INSERT INTO order_lines (order_number, sku, qty) VALUES (%s, %s, %s)",
                    (order_number, product.sku, self.rng.randint(1, 3)),
                )
            summary.orders_created.append(order_number)


def _products_of(brand_id: str) -> list[catalog.Product]:
    return [product for product in catalog.PRODUCTS if product.brand_id == brand_id]
