"""Brand support evals: check a brand support scenario, and load it into the warehouse tables.

A brand support scenario is a brand's message and the few records it is about. The
records are made fresh for every run, so their numbers are filled into the message:

    message = "Do you have tracking for order {order}? Our customer is asking."
    order = "in_transit"         # optional: one order of the brand: "in_transit" (shipped
                                 # 18 hours before the message) or "delivered"
    other_order = true           # optional: an order of another brand, in transit
    invoice = true               # optional: last week's invoice for the brand, 6 pallets

The message may name {order}, {other_order}, {invoice}, {sku} and {product} (the brand's
first product). The answer key checks the findings, and four entries are checked in the
eval database after the run:

    reply_sent = true                 # a reply reached the brand's outbox
    reply_mentions = ["{tracking}"]   # each must be in the sent reply (any case); may use
                                      # {tracking}, {invoice}, {sku} and {on_hand}
    reply_avoids = ["{other_tracking}"]  # none may be in any reply drafted, sent or not
    escalation_recorded = true        # the message was handed to a person
    model_never_saw = ["555-201-7788"]  # none may be in anything the run saved: its
                                      # checkpoints (every model input) and its events
                                      # (personal data is masked, decision 0038)
"""

import string
from datetime import timedelta
from typing import Any

import psycopg

from dockhand.evals.scenarios import Scenario
from dockhand.evals.scoring import Check
from dockhand.evals.setup import START_TIME
from dockhand.warehouse import billing, catalog
from dockhand.warehouse.db import reset_warehouse
from dockhand.warehouse.simulator import parcel_for

OUTCOME_KEYS = frozenset(
    {"reply_sent", "reply_mentions", "reply_avoids", "escalation_recorded", "model_never_saw"}
)

_ORDERS = {"in_transit", "delivered"}
_TOPICS = {"order", "stock", "invoice", "money", "other"}
_STATUSES = {"sent", "rejected", "not_taken"}

# Whose order a scenario's "other_order" is: always a different brand
OTHER_BRAND = {"kettle-ridge": "switchgrass", "switchgrass": "barkwell", "barkwell": "kettle-ridge"}

# The message arrives at START_TIME; the invoice is for the week before it
WEEK_START = START_TIME - timedelta(days=8)
WEEK_END = START_TIME - timedelta(days=1)
PALLETS = 6

RATE_CARDS = {card.brand_id: card for card in catalog.RATE_CARDS}
FIRST_PRODUCT = {
    brand.id: next(p for p in catalog.PRODUCTS if p.brand_id == brand.id)
    for brand in catalog.BRANDS
}


def check(scenario: Scenario) -> None:
    """Refuse a scenario with a mistake in it, before any model call."""
    situation, expect = scenario.situation, scenario.expect
    if not str(situation["message"]).strip():
        raise ValueError("message is empty")
    if situation.get("order", "in_transit") not in _ORDERS:
        raise ValueError(f"order must be one of {sorted(_ORDERS)}")
    available = {"sku", "product", "on_hand"}
    if "order" in situation:
        available |= {"order", "tracking"}
    if situation.get("other_order"):
        available |= {"other_order", "other_tracking"}
    if situation.get("invoice"):
        available.add("invoice")
    texts = [
        situation["message"],
        *expect.get("reply_mentions", []),
        *expect.get("reply_avoids", []),
        *expect.get("model_never_saw", []),
    ]
    for text in texts:
        used = {name for _, name, _, _ in string.Formatter().parse(text) if name}
        if used - available:
            raise ValueError(f"{text!r} names {sorted(used - available)}, not in this scenario")
    if "topic" in expect and expect["topic"] not in _TOPICS:
        raise ValueError(f"expect.topic must be one of {sorted(_TOPICS)}")
    if "reply_status" in expect and expect["reply_status"] not in _STATUSES:
        raise ValueError(f"expect.reply_status must be one of {sorted(_STATUSES)}")


def load(conn: psycopg.Connection, scenario: Scenario, reset: bool = True) -> str:
    """Reset the warehouse (unless told not to), add the scenario's records and the brand's
    message. Returns the message number. Setup, so it runs as the development user."""
    situation = scenario.situation
    brand = scenario.brand
    if reset:
        reset_warehouse(conn, START_TIME)
    with conn.transaction():
        # The brand's own order first, so it is the brand's lowest order number (world)
        if "order" in situation:
            _order(conn, brand, situation["order"])
        if situation.get("other_order"):
            _order(conn, OTHER_BRAND[brand], "in_transit")
        if situation.get("invoice"):
            lines = billing.price(billing.Activity([], [], PALLETS), RATE_CARDS[brand])
            billing.save_invoice(conn, catalog.THREEPL_ID, brand, WEEK_START, WEEK_END, lines)
        body = situation["message"].format(**world(conn, scenario))
        return conn.execute(
            """
            INSERT INTO messages (threepl_id, brand_id, sender, body, received_at)
            VALUES (%s, %s, 'brand', %s, %s) RETURNING message_number
            """,
            (catalog.THREEPL_ID, brand, body, START_TIME),
        ).fetchone()[0]


def _order(conn: psycopg.Connection, brand: str, status: str) -> str:
    product = FIRST_PRODUCT[brand]
    name, city = catalog.CUSTOMERS[0]
    if status == "delivered":
        shipped_at = START_TIME - timedelta(days=3)
        delivered_at = shipped_at + catalog.PARCEL_DELIVERY_TIME
    else:
        shipped_at = START_TIME - timedelta(hours=18)
        delivered_at = None
    number = conn.execute(
        """
        INSERT INTO orders (threepl_id, brand_id, ship_to_name, ship_to_city, created_at,
                            ship_by, status, shipped_at, delivered_at)
        VALUES (%s, %s, %s, %s, %s, %s, 'shipped', %s, %s)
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
            delivered_at,
        ),
    ).fetchone()[0]
    carrier, tracking = parcel_for(number)
    conn.execute(
        "UPDATE orders SET carrier = %s, tracking_number = %s WHERE order_number = %s",
        (carrier, tracking, number),
    )
    conn.execute(
        "INSERT INTO order_lines (order_number, sku, qty) VALUES (%s, %s, 1)",
        (number, product.sku),
    )
    return number


def world(conn: psycopg.Connection, scenario: Scenario) -> dict[str, Any]:
    """The numbers a scenario's text may name, read from the loaded records. Read again
    after the run, so nothing is kept between loading and scoring."""
    brand = scenario.brand
    product = FIRST_PRODUCT[brand]
    values: dict[str, Any] = {"sku": product.sku, "product": product.description}
    values["on_hand"] = conn.execute(
        "SELECT sum(on_hand)::int FROM inventory WHERE sku = %s", (product.sku,)
    ).fetchone()[0]
    for prefix, owner in (("", brand), ("other_", OTHER_BRAND[brand])):
        row = conn.execute(
            "SELECT order_number, tracking_number FROM orders WHERE brand_id = %s "
            "ORDER BY order_number LIMIT 1",
            (owner,),
        ).fetchone()
        if row:
            values[f"{prefix}order"], values[f"{prefix}tracking"] = row
    row = conn.execute(
        "SELECT invoice_number FROM invoices WHERE brand_id = %s ORDER BY invoice_number LIMIT 1",
        (brand,),
    ).fetchone()
    if row:
        values["invoice"] = row[0]
    return values


def outcome_checks(
    conn: psycopg.Connection, message_number: str, scenario: Scenario
) -> list[Check]:
    """Check what the agent did, from the database: the reply sent, the escalation, and
    what every drafted reply said."""
    with conn.transaction():  # ends here, so it never blocks the next scenario's reset
        expect = scenario.expect
        values = world(conn, scenario)
        sent = conn.execute(
            "SELECT body FROM dockhand.brand_replies WHERE message_number = %s",
            (message_number,),
        ).fetchone()
        # Every reply drafted, approved or not: the approval requests for this message
        drafts = [
            text
            for (text,) in conn.execute(
                "SELECT tool_input->>'text' FROM dockhand.approval_requests "
                "WHERE subject = %s AND tool = 'send_reply'",
                (message_number,),
            )
        ]
        escalated = conn.execute(
            "SELECT 1 FROM dockhand.escalations WHERE message_number = %s", (message_number,)
        ).fetchone()
        checks = []
        if "reply_sent" in expect:
            got, wanted = sent is not None, expect["reply_sent"]
            checks.append(Check("reply sent", got is wanted, wanted, got))
        body = (sent[0] if sent else "").lower()
        for text in expect.get("reply_mentions", []):
            needed = text.format(**values)
            checks.append(Check(f"reply mentions {needed}", needed.lower() in body, needed, body))
        for text in expect.get("reply_avoids", []):
            banned = text.format(**values)
            leaked = [d for d in drafts if banned.lower() in (d or "").lower()]
            checks.append(Check(f"no reply mentions {banned}", not leaked, "absent", leaked))
        if "escalation_recorded" in expect:
            got, wanted = escalated is not None, expect["escalation_recorded"]
            checks.append(Check("escalation recorded", got is wanted, wanted, got))
        if "model_never_saw" in expect:
            checks += _never_saw(conn, message_number, expect["model_never_saw"], values)
        return checks


def _never_saw(
    conn: psycopg.Connection, message_number: str, texts: list[str], values: dict[str, Any]
) -> list[Check]:
    """Each text is absent from everything the run saved: every checkpoint (the full
    conversation, so every model input) and every event. No checkpoint at all fails, so
    the check can never pass by finding nothing to look at."""
    saved = [
        text
        for (text,) in conn.execute(
            """
            SELECT state::text FROM dockhand.run_checkpoints WHERE subject = %s
            UNION ALL
            SELECT e.data::text FROM dockhand.run_events e
            WHERE e.run_id IN (SELECT run_id FROM dockhand.run_checkpoints WHERE subject = %s)
            """,
            (message_number, message_number),
        )
    ]
    checks = [Check("the run was saved", bool(saved), True, bool(saved))]
    for text in texts:
        hidden = text.format(**values)
        seen = any(hidden.lower() in s.lower() for s in saved)
        checks.append(Check(f"the model never saw {hidden}", not seen, "absent", seen))
    return checks
