"""The brand support agent's own tools: get_tracking, escalate and send_reply.

It also reads with tools other agents already have: get_order (fulfillment.py),
get_inventory (inventory.py) and get_invoice (billing.py). Every one of them filters by the
run's brand, so a question about another brand's order, product or invoice reads as "not
found", whatever the message says.

get_tracking reads like the other read tools: the read-only `dockhand_agent` user, the
run's scope in every query, and never the customer's name.

escalate and send_reply work on the message the run is answering, and nothing else:

- The message comes from the run's scope (set by the harness from the message record),
  never from the model. Each tool checks again, as the `dockhand_actor` user, that it is a
  brand's message, of the run's 3PL and brand.
- escalate hands the message to a person, with the reason. One per message.
- send_reply puts a reply in the brand's outbox (dockhand.brand_replies). The model gives
  only the text: who it goes to is the message's own brand. The policy makes it always wait
  for a person, and the tool also refuses to run without an approval, so it holds even if
  the policy file were changed. One reply per message; the database's primary key refuses a
  second.

Both write only to Dockhand's own tables (messages/schema.sql), never the warehouse.
"""

from typing import Any

import psycopg

from dockhand import privacy
from dockhand.harness.tools import Field, RunScope, ToolSpec
from dockhand.tools.actions import NOT_SET_UP
from dockhand.tools.fulfillment import ORDER_NUMBER
from dockhand.tools.warehouse import scope_params, temporary_failures
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AgentConnection

Conn = psycopg.Connection | AgentConnection

# The longest reply a person is asked to approve; the database checks it too
MAX_REPLY = 1200

REASON = Field(
    "reason",
    "string",
    "Why a person must handle the message, in one sentence, for example 'The brand wants a "
    "refund of the storage charge on INV-000004.'",
    max_length=300,
)
TEXT = Field(
    "text",
    "string",
    f"The reply to the brand, as it will be sent, up to {MAX_REPLY} characters",
    max_length=MAX_REPLY,
)

# The run's message, checked against its scope: a brand's message, of the run's brand
RUNS_MESSAGE = """
    SELECT message_number FROM messages
    WHERE message_number = %s AND threepl_id = %s AND sender = 'brand' AND brand_id = %s
"""

NOT_A_MESSAGE_RUN = "Not run: this run is not answering a brand's message."


def brand_support_tools(conn: Conn, actor: Conn | None) -> list[ToolSpec]:
    """The brand support agent's own tools.

    conn: the read-only agent user, for get_tracking.
    actor: the dockhand_actor user, for escalate and send_reply. Without it they say they
        are not set up.
    """

    def get_tracking(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        number = tool_input["order_number"]
        row = conn.execute(
            """
            SELECT order_number, status, ship_by, shipped_at, carrier, tracking_number,
                   delivered_at
            FROM orders
            WHERE order_number = %s
              AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
            """,
            (number, *scope_params(scope)),
        ).fetchone()
        if row is None:
            return f"No order {number} was found for this brand."
        order, status, ship_by, shipped_at, carrier, tracking, delivered_at = row
        if status != "shipped":
            return {
                "order_number": order,
                "shipped": False,
                # held: the picker could not finish it, and a person is deciding
                "order_status": status,
                "ship_by": ship_by,
            }
        return {
            "order_number": order,
            "shipped": True,
            "shipped_at": shipped_at,
            "carrier": carrier,
            "tracking_number": tracking,
            "delivery_status": "delivered" if delivered_at else "in_transit",
            "delivered_at": delivered_at,
            # The carrier's usual time; only set while the parcel is on its way
            "expected_delivery": None
            if delivered_at
            else shipped_at + catalog.PARCEL_DELIVERY_TIME,
        }

    def escalate(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        refused = _check_message(actor, scope)
        if refused:
            return refused
        row = actor.execute(
            """
            INSERT INTO dockhand.escalations (message_number, threepl_id, brand_id, reason)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (message_number) DO NOTHING
            RETURNING message_number
            """,
            (scope.message_number, scope.threepl_id, scope.brand_id, tool_input["reason"]),
        ).fetchone()
        if row is None:
            return f"Not run: {scope.message_number} has already been escalated."
        return {
            "escalated": row[0],
            "status": "A person will handle it. You can still draft a short holding reply "
            "with send_reply; it promises nothing.",
        }

    def send_reply(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if scope.approval_number is None:
            # The policy makes this tool always wait for a person, so it only ever runs
            # from an approval. This check holds even if the policy file were changed.
            return "Refused: a reply is only sent after a person approves it."
        refused = _check_message(actor, scope)
        if refused:
            return refused
        text = tool_input["text"].strip()
        if not text:
            return "Refused: the reply is empty."
        # Checked again here, after a person approved, so a card, Social Security or bank
        # account number can never reach a brand even if the warning was missed (0038).
        sensitive = privacy.kinds(text) & privacy.SENSITIVE
        if sensitive:
            return (
                f"Refused: the reply contains {privacy.describe(sensitive)}. A reply never "
                "carries payment or identity numbers."
            )
        row = actor.execute(
            """
            INSERT INTO dockhand.brand_replies (message_number, threepl_id, brand_id, body,
                                                approval_number)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (message_number) DO NOTHING
            RETURNING message_number
            """,
            (scope.message_number, scope.threepl_id, scope.brand_id, text, scope.approval_number),
        ).fetchone()
        if row is None:
            return f"Not run: {scope.message_number} already has a reply."
        return {
            "sent": row[0],
            "to": scope.brand_id,
            "status": "in the brand's outbox; the brand portal shows it",
        }

    return [
        ToolSpec(
            "get_tracking",
            "Get where an order's parcel is: whether it has shipped, the carrier and tracking "
            "number, and whether it is in transit (with the expected delivery) or delivered.",
            [ORDER_NUMBER],
            temporary_failures(conn, get_tracking),
        ),
        ToolSpec(
            "escalate",
            "Hand the brand's message to a person, with the reason: a dispute, a refund or "
            "credit, a complaint, or anything you cannot answer from the records.",
            [REASON],
            temporary_failures(actor, escalate) if actor else escalate,
        ),
        ToolSpec(
            "send_reply",
            "Send your reply to the brand that wrote the message. A person reads and "
            "approves it first; it goes to the brand's outbox only once they do.",
            [TEXT],
            temporary_failures(actor, send_reply) if actor else send_reply,
        ),
    ]


def _check_message(actor: Conn | None, scope: RunScope) -> str | None:
    """Why escalate or send_reply may not run on this run's message, or None if they may."""
    if actor is None:
        return NOT_SET_UP
    if scope.message_number is None or scope.brand_id is None:
        return NOT_A_MESSAGE_RUN
    row = actor.execute(
        RUNS_MESSAGE, (scope.message_number, scope.threepl_id, scope.brand_id)
    ).fetchone()
    if row is None:
        return NOT_A_MESSAGE_RUN
    return None
