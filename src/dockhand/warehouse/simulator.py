"""The warehouse simulator: makes the demo warehouse busy.

It plays the part of the 3PL's warehouse management system. Each call to step() moves
simulated time forward one hour and does what a warehouse does in that hour:

1. Unload trucks that are due: count what arrived, record a receipt, put the goods on the
   shelf, and raise an exception if fewer units arrived than the ASN promised.
2. Ship open orders that have enough stock on their home shelves. Sometimes the picker
   finds a shelf short: the order is held and a short pick exception is raised. Parcels
   shipped two days ago are delivered: the carrier reports it (Phase 4).
3. Maybe receive a new ASN from a supplier (a truck on its way).
4. Receive some new customer orders.
5. Maybe count one shelf (a cycle count), and raise an exception if it does not match.
6. Carry out recounts the inventory agent requested (Phase 3).
7. Maybe receive a free-text message: a note from floor staff or an email from a brand
   (Phase 4). Some are about an open exception, some are a brand's question about no
   exception (an order, stock, an invoice, or a refund it wants), some are for a person.
   The supervisor agent sorts them (component 10), and the brand support agent answers a
   brand's question.
8. Maybe a customer reports that a delivered order arrived damaged (Phase 4). Damage at
   the dock is found in step 1, when about 5% of trucks bring some damaged units. Either
   way a damage report with photo notes and a damage exception are raised for the damage
   agent.
9. When a week closes (Monday 00:00, before that hour's work), bill each brand for the
   week (Phase 4): count its pallets, price its receipts, storage and shipped orders with
   billing.price, and sometimes plant one mistake in the invoice. Sometimes the brand then
   disputes a line, rightly or not, and a billing dispute exception is raised for the
   billing agent.

Randomness comes from a random.Random seeded at the start, and every query that feeds a
decision has an ORDER BY, so the same seed from a fresh reset always produces the same data.
That makes tests and demo runs repeatable. Cycle counts and short picks have their own
generators, so adding them did not change the receiving history or the orders a seed
produces.
"""

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from dockhand.warehouse import billing, catalog
from dockhand.warehouse.matching import find_shortages

STEP = timedelta(hours=1)
UNIT_COSTS = {product.sku: product.unit_cost_cents for product in catalog.PRODUCTS}
CASE_QTY = {product.sku: product.case_qty for product in catalog.PRODUCTS}
HOME = {product.sku: product.home_location for product in catalog.PRODUCTS}
RATE_CARDS = {card.brand_id: card for card in catalog.RATE_CARDS}


@dataclass
class StepSummary:
    """What happened in one simulated hour. Used for printing and for tests."""

    sim_time: datetime
    asns_created: list[str] = field(default_factory=list)
    receipts_created: list[str] = field(default_factory=list)
    exceptions_created: list[str] = field(default_factory=list)
    orders_created: list[str] = field(default_factory=list)
    orders_shipped: list[str] = field(default_factory=list)
    orders_delivered: list[str] = field(default_factory=list)
    counts_done: list[str] = field(default_factory=list)
    recounts_done: list[str] = field(default_factory=list)
    messages_received: list[str] = field(default_factory=list)
    damage_reports: list[str] = field(default_factory=list)
    invoices: list[str] = field(default_factory=list)


class WarehouseSimulator:
    def __init__(
        self,
        conn: psycopg.Connection,
        seed: int | None = None,
        shortage_rate: float = 0.3,
        new_asn_rate: float = 0.4,
        max_orders_per_step: int = 3,
        count_rate: float = 0.3,
        count_mismatch_rate: float = 0.15,
        short_pick_rate: float = 0.03,
        recount_miscount_rate: float = 0.25,
        message_rate: float = 0.15,
        dock_damage_rate: float = 0.05,
        delivery_damage_rate: float = 0.015,
        invoice_error_rate: float = 0.3,
        dispute_error_rate: float = 0.8,
        mistaken_dispute_rate: float = 0.15,
    ):
        """
        shortage_rate: chance that an arriving truck is short on at least one line.
        new_asn_rate: chance that a new ASN arrives in a given hour.
        max_orders_per_step: each hour brings between 0 and this many new orders.
        count_rate: chance that one shelf is counted in a given hour.
        count_mismatch_rate: chance that a count does not match the system. With the
            defaults, about one mismatch per simulated day. A third of mismatches are a
            whole case put away on the neighbouring shelf.
        short_pick_rate: chance that the picker finds an order's shelf short. With the
            defaults, about one short pick per simulated day.
        recount_miscount_rate: chance that a requested recount finds the shelf matches the
            system after all (the first count was wrong).
        message_rate: chance that a message arrives in a given hour (about 3 a day).
        dock_damage_rate: chance that an unloaded truck brings some damaged units.
        delivery_damage_rate: chance in a given hour that a customer reports a delivered
            order arrived damaged (about one every three days, roughly 1% of deliveries).
        invoice_error_rate: chance that a brand's weekly invoice has one mistake in it.
        dispute_error_rate: chance that the brand disputes the line with the mistake.
        mistaken_dispute_rate: chance that the brand disputes a correct line of an invoice
            with no mistake (the brand is wrong). With the defaults, about one dispute a
            week across the three brands.
        """
        self.conn = conn
        # Not for security: a seeded generator is what makes runs repeatable
        self.rng = random.Random(seed)  # noqa: S311
        self.shortage_rate = shortage_rate
        self.new_asn_rate = new_asn_rate
        self.max_orders_per_step = max_orders_per_step
        # A separate generator for counts (seed + 1), so counts never shift the other events.
        # Not for security, like the one above.
        self.count_rng = random.Random(None if seed is None else seed + 1)  # noqa: S311
        self.count_rate = count_rate
        self.count_mismatch_rate = count_mismatch_rate
        # And one for short picks (seed + 2). Not for security, like the others.
        self.pick_rng = random.Random(None if seed is None else seed + 2)  # noqa: S311
        self.short_pick_rate = short_pick_rate
        # And one for recounts (seed + 3). Not for security, like the others.
        self.recount_rng = random.Random(None if seed is None else seed + 3)  # noqa: S311
        self.recount_miscount_rate = recount_miscount_rate
        # And one for messages (seed + 4). Not for security, like the others.
        self.message_rng = random.Random(None if seed is None else seed + 4)  # noqa: S311
        self.message_rate = message_rate
        # And one each for damage at the dock (seed + 5) and damaged deliveries (seed + 6),
        # so that neither shifts the other. Not for security, like the others.
        self.damage_rng = random.Random(None if seed is None else seed + 5)  # noqa: S311
        self.delivery_rng = random.Random(None if seed is None else seed + 6)  # noqa: S311
        self.dock_damage_rate = dock_damage_rate
        self.delivery_damage_rate = delivery_damage_rate
        # And one for billing (seed + 7). Not for security, like the others.
        self.billing_rng = random.Random(None if seed is None else seed + 7)  # noqa: S311
        self.invoice_error_rate = invoice_error_rate
        self.dispute_error_rate = dispute_error_rate
        self.mistaken_dispute_rate = mistaken_dispute_rate

    def run(self, steps: int) -> list[StepSummary]:
        return [self.step() for _ in range(steps)]

    def step(self) -> StepSummary:
        """Simulate one hour. Runs in one transaction, so a crash leaves no half-done hour."""
        with self.conn.transaction():
            now = self._read_clock()
            summary = StepSummary(sim_time=now)
            self._maybe_close_the_week(now, summary)
            self._receive_due_trucks(now, summary)
            self._ship_open_orders(now, summary)
            self._deliver_parcels(now, summary)
            self._maybe_create_asn(now, summary)
            self._create_orders(now, summary)
            self._maybe_count_a_shelf(now, summary)
            self._carry_out_recounts(now, summary)
            self._maybe_receive_message(now, summary)
            self._maybe_report_damaged_delivery(now, summary)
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
                    "UPDATE inventory SET on_hand = on_hand + %s WHERE sku = %s AND location = %s",
                    (qty, sku, HOME[sku]),
                )
            self.conn.execute(
                "UPDATE asns SET status = 'received' WHERE asn_number = %s", (asn_number,)
            )
            self._maybe_damage_at_dock(asn_number, receipt_number, brand_id, received, now, summary)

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

        Orders are picked from each product's home shelf. An order without enough stock on
        record stays open and is tried again next hour. Sometimes the picker finds a shelf
        short even though the record says there is enough: the order is held, and a short
        pick exception is raised for the fulfillment agent.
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
                FROM order_lines l
                JOIN products p ON p.sku = l.sku
                JOIN inventory i ON i.sku = l.sku AND i.location = p.home_location
                WHERE l.order_number = %s
                ORDER BY l.sku
                """,
                (order_number,),
            ).fetchall()
            if any(on_hand < qty for _, qty, on_hand in lines):
                continue
            if self.pick_rng.random() < self.short_pick_rate:
                self._short_pick(order_number, lines, now, summary)
                continue
            for sku, qty, _ in lines:
                self.conn.execute(
                    "UPDATE inventory SET on_hand = on_hand - %s WHERE sku = %s AND location = %s",
                    (qty, sku, HOME[sku]),
                )
            carrier, tracking = parcel_for(order_number)
            self.conn.execute(
                "UPDATE orders SET status = 'shipped', shipped_at = %s, carrier = %s, "
                "tracking_number = %s WHERE order_number = %s",
                (now, carrier, tracking, order_number),
            )
            summary.orders_shipped.append(order_number)

    def _deliver_parcels(self, now: datetime, summary: StepSummary) -> None:
        """The carrier reports parcels delivered, catalog.PARCEL_DELIVERY_TIME after they
        shipped. No random numbers, so it never shifts the other events."""
        rows = self.conn.execute(
            """
            UPDATE orders SET delivered_at = shipped_at + %s
            WHERE status = 'shipped' AND delivered_at IS NULL AND shipped_at + %s <= %s
            RETURNING order_number
            """,
            (catalog.PARCEL_DELIVERY_TIME, catalog.PARCEL_DELIVERY_TIME, now),
        ).fetchall()
        summary.orders_delivered.extend(sorted(number for (number,) in rows))

    def _short_pick(
        self, order_number: str, lines: list, now: datetime, summary: StepSummary
    ) -> None:
        """The picker finds one line's shelf short: hold the order and raise an exception.

        The system's on-hand quantity is not changed, as with cycle counts: the record is
        wrong, and fixing it is someone's decision.
        """
        sku, ordered, _ = self.pick_rng.choice(lines)
        found = self.pick_rng.randint(0, ordered - 1)
        brand_id = self.conn.execute(
            "SELECT brand_id FROM orders WHERE order_number = %s", (order_number,)
        ).fetchone()[0]
        self.conn.execute(
            "UPDATE orders SET status = 'held' WHERE order_number = %s", (order_number,)
        )
        details = {
            "sku": sku,
            "location": HOME[sku],
            "ordered_qty": ordered,
            "found_qty": found,
            "short_qty": ordered - found,
            "short_value_cents": (ordered - found) * UNIT_COSTS[sku],
            "picker_note": "",
        }
        exception_number = self.conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, order_number,
                                    details, created_at)
            VALUES (%s, %s, 'short_pick', 'open', %s, %s, %s)
            RETURNING exception_number
            """,
            (catalog.THREEPL_ID, brand_id, order_number, Jsonb([details]), now),
        ).fetchone()[0]
        summary.exceptions_created.append(exception_number)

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
        # The carrier follows from the number, so adding it used no random numbers
        self.conn.execute(
            "UPDATE asns SET carrier = %s WHERE asn_number = %s",
            (freight_carrier_for(asn_number), asn_number),
        )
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

    # 5. Cycle counts ------------------------------------------------------------------

    def _maybe_count_a_shelf(self, now: datetime, summary: StepSummary) -> None:
        """Sometimes count one shelf, and raise an exception if it does not match.

        The system's on-hand quantity is not changed: correcting the record is what the
        inventory agent proposes and a person does.
        """
        rng = self.count_rng
        if rng.random() >= self.count_rate:
            return
        shelves = self.conn.execute(
            "SELECT sku, location, brand_id, on_hand FROM inventory WHERE threepl_id = %s "
            "ORDER BY sku, location",
            (catalog.THREEPL_ID,),
        ).fetchall()
        sku, location, brand_id, expected = rng.choice(shelves)
        counted, misplaced = expected, 0
        if expected > 0 and rng.random() < self.count_mismatch_rate:
            if rng.random() < 1 / 3:
                # A whole case was put away on the neighbouring shelf
                misplaced = min(expected, CASE_QTY[sku])
                counted = expected - misplaced
            else:
                missing = max(1, round(expected * rng.uniform(0.005, 0.10)))
                counted = expected - min(missing, expected)

        count_number = self._record_count(sku, location, brand_id, expected, counted, "", now)
        summary.counts_done.append(count_number)
        if misplaced:
            # The neighbouring shelf is counted too, and the case turns up there
            neighbour = next_location(location)
            note = f"Found {misplaced} x {sku}, not on record at this shelf."
            extra = self._record_count(sku, neighbour, brand_id, 0, misplaced, note, now)
            summary.counts_done.append(extra)
        if counted < expected:
            short = expected - counted
            details = {
                "sku": sku,
                "location": location,
                "expected_qty": expected,
                "counted_qty": counted,
                "short_qty": short,
                "short_value_cents": short * UNIT_COSTS[sku],
            }
            exception_number = self.conn.execute(
                """
                INSERT INTO exceptions (threepl_id, brand_id, type, status, count_number,
                                        details, created_at)
                VALUES (%s, %s, 'cycle_count_discrepancy', 'open', %s, %s, %s)
                RETURNING exception_number
                """,
                (catalog.THREEPL_ID, brand_id, count_number, Jsonb([details]), now),
            ).fetchone()[0]
            summary.exceptions_created.append(exception_number)

    # 6. Recounts --------------------------------------------------------------------

    def _carry_out_recounts(self, now: datetime, summary: StepSummary) -> None:
        """Count again every shelf the inventory agent asked to recount.

        There is no hidden "true" stock in the simulator, so a recount repeats what the
        latest count of the shelf found: the same difference from what the system now
        expects. Sometimes (recount_miscount_rate) the shelf matches after all, because the
        first count was wrong. The exception stays open; the agent looks again.
        """
        requests = self.conn.execute(
            """
            SELECT request_number, sku, location, brand_id FROM recount_requests
            WHERE status = 'open'
            ORDER BY request_number
            """
        ).fetchall()
        for request_number, sku, location, brand_id in requests:
            shelf = self.conn.execute(
                "SELECT on_hand FROM inventory WHERE sku = %s AND location = %s",
                (sku, location),
            ).fetchone()
            expected = shelf[0] if shelf else 0
            last = self.conn.execute(
                """
                SELECT expected_qty, counted_qty FROM cycle_counts
                WHERE sku = %s AND location = %s
                ORDER BY counted_at DESC, count_number DESC
                LIMIT 1
                """,
                (sku, location),
            ).fetchone()
            difference = last[1] - last[0] if last else 0
            counted = max(0, expected + difference)
            if self.recount_rng.random() < self.recount_miscount_rate:
                counted = expected
            note = f"Recount for {request_number}."
            count_number = self._record_count(sku, location, brand_id, expected, counted, note, now)
            self.conn.execute(
                "UPDATE recount_requests SET status = 'done', count_number = %s "
                "WHERE request_number = %s",
                (count_number, request_number),
            )
            summary.recounts_done.append(count_number)

    def _record_count(
        self,
        sku: str,
        location: str,
        brand_id: str,
        expected: int,
        counted: int,
        note: str,
        now: datetime,
    ) -> str:
        return self.conn.execute(
            """
            INSERT INTO cycle_counts (threepl_id, brand_id, sku, location, expected_qty,
                                      counted_qty, note, counted_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING count_number
            """,
            (catalog.THREEPL_ID, brand_id, sku, location, expected, counted, note, now),
        ).fetchone()[0]

    # 7. Messages ---------------------------------------------------------------------

    def _maybe_receive_message(self, now: datetime, summary: StepSummary) -> None:
        """Maybe receive one free-text message, as people would write it.

        Half are about an open exception, worded the way people talk: a shelf, an order or
        a truck, never an exception number. A quarter are a brand's question about no
        exception (for the brand support agent), and a quarter are floor staff notes no
        agent can act on.
        """
        rng = self.message_rng
        if rng.random() >= self.message_rate:
            return
        kind = rng.random()
        message = None
        if kind < 0.5:
            message = self._message_about_an_exception(rng)
        elif kind < 0.75:
            message = self._brand_question(rng)
        if message is None:
            message = ("floor_staff", None, rng.choice(STAFF_NOTES))
        sender, brand_id, body = message
        number = self.conn.execute(
            """
            INSERT INTO messages (threepl_id, brand_id, sender, body, received_at)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING message_number
            """,
            (catalog.THREEPL_ID, brand_id, sender, body, now),
        ).fetchone()[0]
        summary.messages_received.append(number)

    def _message_about_an_exception(self, rng: random.Random) -> tuple | None:
        rows = self.conn.execute(
            """
            SELECT type, brand_id, asn_number, order_number, details
            FROM exceptions
            WHERE status = 'open'
            ORDER BY exception_number
            """
        ).fetchall()
        if not rows:
            return None
        kind, brand_id, asn_number, order_number, details = rng.choice(rows)
        line = details[0]
        what = DESCRIPTIONS.get(line.get("sku"), line.get("sku"))
        if kind == "cycle_count_discrepancy":
            body = f"Shelf {line['location']} ({what}) still looks light to me. Can someone check?"
            return "floor_staff", None, body
        if kind == "short_pick":
            if rng.random() < 0.5:
                body = (
                    f"Hi, our customer is asking about order {order_number}. "
                    "Has it shipped yet? They need it this week."
                )
                return "brand", brand_id, body
            body = f"Couldn't finish {order_number}, not enough {what} at {line['location']}."
            return "floor_staff", None, body
        if kind == "billing_dispute":
            body = f"About invoice {line['invoice_number']}: {line['complaint']}"
            return "brand", brand_id, body
        if kind == "damage":
            if line["source"] == "delivery":
                body = (
                    f"Our customer says order {order_number} arrived damaged ({what}). "
                    "What happens now?"
                )
                return "brand", brand_id, body
            body = f"The truck on {asn_number} came in with damaged {what}. Set them aside."
            return "floor_staff", None, body
        if rng.random() < 0.5:
            body = (
                f"Our supplier says the truck on {asn_number} shipped complete, but your "
                f"receipt shows {what} short. Can you look into it?"
            )
            return "brand", brand_id, body
        body = f"The truck on {asn_number} came in short on {what}. Paperwork didn't match."
        return "floor_staff", None, body

    def _brand_question(self, rng: random.Random) -> tuple | None:
        """A brand asks about something with no exception: where an order is (a third),
        how much stock it has (a quarter), what an invoice line is for (a quarter), or it
        wants money back on an invoice, which only a person can decide."""
        kind = rng.random()
        if kind < 0.35:
            return self._question_about_an_order(rng)
        if kind < 0.6:
            product = rng.choice(catalog.PRODUCTS)
            body = f"How many {product.description} ({product.sku}) do we have in stock right now?"
            return "brand", product.brand_id, body
        invoices = self.conn.execute(
            "SELECT invoice_number, brand_id FROM invoices ORDER BY invoice_number DESC LIMIT 6"
        ).fetchall()
        if not invoices:
            return self._question_about_an_order(rng)
        invoice_number, brand_id = rng.choice(invoices)
        charge = CHARGE_LABELS[rng.choice(billing.CHARGE_TYPES)]
        if kind < 0.85:
            body = f"What does the {charge} charge on invoice {invoice_number} cover?"
        else:
            body = (
                f"We want a refund of the {charge} charge on invoice {invoice_number}. "
                "We don't think we should pay it."
            )
        return "brand", brand_id, body

    def _question_about_an_order(self, rng: random.Random) -> tuple | None:
        rows = self.conn.execute(
            """
            SELECT o.order_number, o.brand_id FROM orders o
            WHERE NOT EXISTS (SELECT 1 FROM exceptions e WHERE e.order_number = o.order_number)
            ORDER BY o.order_number DESC
            LIMIT 20
            """
        ).fetchall()
        if not rows:
            return None
        order_number, brand_id = rng.choice(rows)
        if rng.random() < 0.5:
            body = f"Can you confirm order {order_number} is on its way? Just checking."
        else:
            body = f"Do you have tracking for order {order_number}? Our customer is asking."
        return "brand", brand_id, body

    # 8. Damage ----------------------------------------------------------------------

    def _maybe_damage_at_dock(
        self,
        asn_number: str,
        receipt_number: str,
        brand_id: str,
        received: dict[str, int],
        now: datetime,
        summary: StepSummary,
    ) -> None:
        """Sometimes a truck brings damaged units of one SKU: record them and raise a
        damage exception.

        The damaged units stay in the received quantity and on the system's shelf record:
        the warehouse system only notes them. Taking them out of sellable stock is the
        damage agent's record_damage tool.
        """
        rng = self.damage_rng
        if rng.random() >= self.dock_damage_rate:
            return
        skus = sorted(sku for sku, qty in received.items() if qty > 0)
        if not skus:
            return
        sku = rng.choice(skus)
        damaged = rng.randint(1, min(received[sku], CASE_QTY[sku]))
        self.conn.execute(
            "UPDATE receipt_lines SET damaged_qty = %s WHERE receipt_number = %s AND sku = %s",
            (damaged, receipt_number, sku),
        )
        carrier = freight_carrier_for(asn_number)
        cause = "carrier" if rng.random() < 0.6 else "warehouse"
        captions = rng.choice(DOCK_PHOTOS[cause])
        self._raise_damage(
            brand_id, "receiving", sku, damaged, carrier, captions, "dock", now, summary,
            asn_number=asn_number, receipt_number=receipt_number,
        )  # fmt: skip

    def _maybe_report_damaged_delivery(self, now: datetime, summary: StepSummary) -> None:
        """Sometimes a customer reports that an order delivered in the last three days
        arrived damaged. One unit of one line; the goods stay with the customer."""
        rng = self.delivery_rng
        if rng.random() >= self.delivery_damage_rate:
            return
        orders = self.conn.execute(
            """
            SELECT o.order_number, o.brand_id, o.carrier FROM orders o
            WHERE o.status = 'shipped' AND o.shipped_at >= %s
              AND NOT EXISTS (SELECT 1 FROM damage_reports d
                              WHERE d.order_number = o.order_number)
            ORDER BY o.order_number
            """,
            (now - timedelta(days=3),),
        ).fetchall()
        if not orders:
            return
        order_number, brand_id, carrier = rng.choice(orders)
        skus = [
            sku
            for (sku,) in self.conn.execute(
                "SELECT sku FROM order_lines WHERE order_number = %s ORDER BY sku",
                (order_number,),
            )
        ]
        cause = "carrier" if rng.random() < 0.6 else "warehouse"
        captions = rng.choice(DELIVERY_PHOTOS[cause])
        self._raise_damage(
            brand_id, "delivery", rng.choice(skus), 1, carrier, captions, "customer", now,
            summary, order_number=order_number,
        )  # fmt: skip

    def _raise_damage(
        self,
        brand_id: str,
        source: str,
        sku: str,
        damaged: int,
        carrier: str,
        captions: tuple[str, ...],
        taken_by: str,
        now: datetime,
        summary: StepSummary,
        asn_number: str | None = None,
        receipt_number: str | None = None,
        order_number: str | None = None,
    ) -> None:
        damage_number = self.conn.execute(
            """
            INSERT INTO damage_reports (threepl_id, brand_id, source, asn_number,
                                        receipt_number, order_number, carrier, sku,
                                        damaged_qty, reported_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING damage_number
            """,
            (
                catalog.THREEPL_ID, brand_id, source, asn_number, receipt_number,
                order_number, carrier, sku, damaged, now,
            ),
        ).fetchone()[0]  # fmt: skip
        for number, caption in enumerate(captions, start=1):
            self.conn.execute(
                "INSERT INTO damage_photos (damage_number, photo_no, taken_by, caption, "
                "taken_at) VALUES (%s, %s, %s, %s, %s)",
                (damage_number, number, taken_by, caption.format(sku=DESCRIPTIONS[sku]), now),
            )
        details = {
            "sku": sku,
            "damaged_qty": damaged,
            "damaged_value_cents": damaged * UNIT_COSTS[sku],
            "source": source,
        }
        exception_number = self.conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, asn_number,
                                    receipt_number, order_number, damage_number, details,
                                    created_at)
            VALUES (%s, %s, 'damage', 'open', %s, %s, %s, %s, %s, %s)
            RETURNING exception_number
            """,
            (
                catalog.THREEPL_ID, brand_id, asn_number, receipt_number, order_number,
                damage_number, Jsonb([details]), now,
            ),
        ).fetchone()[0]  # fmt: skip
        summary.damage_reports.append(damage_number)
        summary.exceptions_created.append(exception_number)

    # 9. Billing --------------------------------------------------------------------------

    def _maybe_close_the_week(self, now: datetime, summary: StepSummary) -> None:
        """On Monday at 00:00, invoice every brand for the week that just ended."""
        if now.weekday() != 0 or now.hour != 0:
            return
        for brand in catalog.BRANDS:
            self._invoice_brand(brand.id, now, summary)

    def _invoice_brand(self, brand_id: str, now: datetime, summary: StepSummary) -> None:
        rng = self.billing_rng
        self.conn.execute(
            "INSERT INTO storage_snapshots (threepl_id, brand_id, taken_at, pallets) "
            "VALUES (%s, %s, %s, %s)",
            (catalog.THREEPL_ID, brand_id, now, billing.count_pallets(self.conn, brand_id)),
        )
        start = now - timedelta(days=7)
        activity = billing.week_activity(self.conn, catalog.THREEPL_ID, brand_id, start, now)
        card = RATE_CARDS[brand_id]
        lines = billing.price(activity, card)
        mistake = None
        if rng.random() < self.invoice_error_rate:
            mistake = self._plant_mistake(rng, lines, activity, card)
        invoice_number = billing.save_invoice(
            self.conn, catalog.THREEPL_ID, brand_id, start, now, lines
        )
        summary.invoices.append(invoice_number)
        # The brand disputes the wrong line most of the time, and now and then a right one
        disputed = None
        if mistake is not None and rng.random() < self.dispute_error_rate:
            disputed = mistake
        elif mistake is None and rng.random() < self.mistaken_dispute_rate:
            charges = [c for c, line in lines.items() if line.qty > 0]
            if charges:
                disputed = (rng.choice(charges), "none")
        if disputed is not None:
            charge, kind = disputed
            self._raise_dispute(brand_id, invoice_number, lines[charge], kind, now, summary)

    def _plant_mistake(self, rng, lines, activity, card) -> tuple[str, str] | None:
        """Change one line the way real invoices go wrong. Returns (charge, kind)."""
        choices = billing.possible_mistakes(lines, activity, card)
        if not choices:
            return None
        kind, charge = rng.choice(choices)
        twice = rng.choice(lines[charge].billed_orders) if kind == "double_billed" else None
        lines[charge] = billing.with_mistake(lines[charge], kind, activity, twice)
        return charge, kind

    def _raise_dispute(
        self, brand_id: str, invoice_number: str, line, kind: str, now: datetime,
        summary: StepSummary,
    ) -> None:  # fmt: skip
        complaint = _complaint(line, kind)
        details = {
            "invoice_number": invoice_number,
            "line_no": line.line_no,
            "charge_type": line.charge_type,
            "billed_cents": line.amount_cents,
            "complaint": complaint,
        }
        exception_number = self.conn.execute(
            """
            INSERT INTO exceptions (threepl_id, brand_id, type, status, invoice_number, details,
                                    created_at)
            VALUES (%s, %s, 'billing_dispute', 'open', %s, %s, %s)
            RETURNING exception_number
            """,
            (catalog.THREEPL_ID, brand_id, invoice_number, Jsonb([details]), now),
        ).fetchone()[0]
        summary.exceptions_created.append(exception_number)


# What the photos of damage show, in the photographer's words. Damage in transit is the
# carrier's to pay for (a carrier claim); damage the warehouse caused is not.
DOCK_PHOTOS = {
    "carrier": (
        (
            "Pallet arrived leaning against the trailer wall; shrink wrap torn.",
            "Cartons of {sku} crushed on one corner. Damage noted on the carrier's delivery "
            "receipt and signed by the driver.",
        ),
        (
            "Trailer floor wet near the doors when opened.",
            "Bottom cartons of {sku} soaked through. Noted on the delivery receipt before "
            "the driver left.",
        ),
    ),
    "warehouse": (
        (
            "Pallet and cartons arrived in good condition; delivery receipt signed clean.",
            "During putaway a forklift tine punctured a carton of {sku}.",
        ),
        (
            "Delivery receipt signed clean; no damage on arrival.",
            "A case of {sku} fell from the second rack level during putaway; contents broken.",
        ),
    ),
}
DELIVERY_PHOTOS = {
    "carrier": (
        ("Customer photo: shipping box crushed flat on one side, {sku} inside bent.",),
        ("Customer photo: box arrived torn open with tyre marks on it; {sku} damaged.",),
    ),
    "warehouse": (
        ("Customer photo: box undamaged, but {sku} was loose inside with no padding and broke.",),
        ("Customer photo: box intact; wrong-size box, {sku} crushed by the lid when packed.",),
    ),
}


# What a brand writes when it disputes a line. A brand points at what looks wrong to it;
# it does not know whether it is right.
def _complaint(line, kind: str) -> str:
    rate = f"${line.rate_cents / 100:,.2f}"
    if kind == "wrong_rate":
        return (
            f"Line {line.line_no} ({line.charge_type}) is charged at {rate} each. That isn't "
            "the rate in our contract. Please correct it."
        )
    if line.charge_type == "receiving":
        if kind == "contract_term":
            return (
                f"You charged receiving on {line.qty} units, but part of that truck arrived "
                "damaged. We shouldn't pay to receive damaged goods."
            )
        return f"Receiving on {line.qty} units looks high for what we sent you. Please check it."
    if line.charge_type == "storage":
        if kind == "contract_term":
            return (
                f"You billed storage on {line.qty} pallets. Doesn't our contract include some "
                "pallets free each week?"
            )
        return f"We don't think we have {line.qty} pallets with you. Please check the storage line."
    if line.charge_type == "orders":
        return (
            f"We count fewer orders than the {line.qty} you billed for the week. Was anything "
            "charged twice?"
        )
    return f"The extra-units charge for {line.qty} units seems high for our orders this week."


def freight_carrier_for(asn_number: str) -> str:
    """The trucking company for an ASN, picked from its number (no random numbers used)."""
    return catalog.FREIGHT_CARRIERS[int(asn_number.removeprefix("ASN-")) % 2]


def parcel_for(order_number: str) -> tuple[str, str]:
    """The parcel carrier and tracking number for an order, from its number."""
    number = int(order_number.removeprefix("ORD-"))
    name, prefix = catalog.PARCEL_CARRIERS[number % 2]
    return name, f"{prefix}{number * 7919 % 10**9:09d}"


# Notes from the floor that no agent can act on: they go to a person
STAFF_NOTES = (
    "Forklift 3 battery is dying again, can someone order a replacement?",
    "Dock door 2 is sticking, maintenance should look before the afternoon trucks.",
    "We're almost out of pallet wrap.",
    "Can we get an extra person on second shift tomorrow? Big outbound day.",
)
DESCRIPTIONS = {product.sku: product.description for product in catalog.PRODUCTS}
# How a brand names each invoice charge
CHARGE_LABELS = {
    "receiving": "receiving",
    "storage": "storage",
    "orders": "order",
    "extra_units": "extra unit",
}


def next_location(location: str) -> str:
    """The shelf next to this one: A-01-02 becomes A-01-03."""
    aisle, bay, shelf = location.split("-")
    return f"{aisle}-{bay}-{int(shelf) + 1:02d}"


def _products_of(brand_id: str) -> list[catalog.Product]:
    return [product for product in catalog.PRODUCTS if product.brand_id == brand_id]
