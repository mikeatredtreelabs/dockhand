"""The website's reads of warehouse data: brands, stock, exceptions, orders and invoices.

The API (src/dockhand/api/) calls these with a connection it has already scoped to the
signed-in user's 3PL and brand (api/db.py), so row-level security filters every row. Each
query also filters by 3PL and brand in its own WHERE: two walls, so a bug has to beat both.
The customer's name on an order is never read; the web user is not granted that column.

Each function returns rows as dicts keyed by column name, ready for the API's response
models. Nothing here writes; the simulator writes this data (warehouse/simulator.py).
"""

from typing import Any

import psycopg
from psycopg.rows import dict_row

Row = dict[str, Any]


def _all(conn: psycopg.Connection, query: str, params: Any) -> list[Row]:
    return conn.cursor(row_factory=dict_row).execute(query, params).fetchall()


def _one(conn: psycopg.Connection, query: str, params: Any) -> Row | None:
    return conn.cursor(row_factory=dict_row).execute(query, params).fetchone()


def reset_at(conn: psycopg.Connection):
    """When the simulated warehouse was last reset. Dockhand records from before it are about
    an earlier warehouse (decision 0018)."""
    return conn.execute("SELECT reset_at FROM simulator_clock WHERE id = 1").fetchone()[0]


# --- For staff and brand users alike (brand "*" means every brand) ---------------------


def brands(conn: psycopg.Connection, threepl: str, brand_scope: str, brand: str | None):
    return _all(
        conn,
        "SELECT id, name FROM brands WHERE threepl_id = %s AND (%s = '*' OR id = %s) ORDER BY name",
        (threepl, brand_scope, brand),
    )


def shelves(conn: psycopg.Connection, threepl: str, brand_scope: str, brand: str | None):
    return _all(
        conn,
        """
        SELECT i.sku, p.description, i.brand_id, i.location, i.on_hand
        FROM inventory i JOIN products p ON p.sku = i.sku
        WHERE i.threepl_id = %s AND (%s = '*' OR i.brand_id = %s)
        ORDER BY i.sku, i.location
        """,
        (threepl, brand_scope, brand),
    )


def exceptions(
    conn: psycopg.Connection, threepl: str, brand_scope: str, brand: str | None, status: str
) -> list[Row]:
    return _all(
        conn,
        """
        SELECT exception_number, brand_id, type, status, created_at
        FROM exceptions
        WHERE threepl_id = %s AND (%s = '*' OR brand_id = %s) AND status = %s
        ORDER BY created_at DESC, exception_number DESC
        LIMIT 200
        """,
        (threepl, brand_scope, brand, status),
    )


# --- The operations console's exceptions queue -----------------------------------------

_QUEUE_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (subject) subject, run_id, agent, status, stop_reason
    FROM dockhand.agent_runs
    WHERE threepl_id = %(threepl)s
      AND ended_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
    ORDER BY subject, ended_at DESC, part DESC
),
pending AS (
    SELECT r.subject, min(r.approval_number) AS approval_number
    FROM dockhand.approval_requests r
    WHERE r.threepl_id = %(threepl)s
      AND r.requested_at >= (SELECT reset_at FROM simulator_clock WHERE id = 1)
      AND NOT EXISTS (SELECT FROM dockhand.approval_decisions d
                      WHERE d.approval_number = r.approval_number)
    GROUP BY r.subject
)
SELECT e.exception_number, e.brand_id, e.type, e.status, e.created_at,
       (SELECT COALESCE(sum(COALESCE((line ->> 'short_value_cents')::BIGINT,
                                     (line ->> 'damaged_value_cents')::BIGINT, 0)), 0)
          FROM jsonb_array_elements(e.details) AS line) AS value_cents,
       l.agent, l.status AS run_status, l.stop_reason, l.run_id,
       p.approval_number AS pending_approval,
       (SELECT ev.data ->> 'answer' FROM dockhand.run_events ev
         WHERE ev.run_id = l.run_id AND ev.kind = 'run_ended'
         ORDER BY ev.seq DESC LIMIT 1) AS answer,
       e.details
FROM exceptions e
LEFT JOIN latest l ON l.subject = e.exception_number
LEFT JOIN pending p ON p.subject = e.exception_number
WHERE e.threepl_id = %(threepl)s AND e.status = %(status)s
  AND (%(number)s::TEXT IS NULL OR e.exception_number = %(number)s)
ORDER BY e.created_at DESC, e.exception_number DESC
LIMIT 200
"""


def exception_queue(
    conn: psycopg.Connection, threepl: str, status: str, number: str | None = None
) -> list[Row]:
    """A 3PL's exceptions of one status (or the one numbered), each with the newest agent
    run on it, any approval still waiting, and that run's final answer. Only Dockhand
    records from after the warehouse's last reset count: exception numbers start again."""
    return _all(conn, _QUEUE_SQL, {"threepl": threepl, "status": status, "number": number})


def exception_volume(conn: psycopg.Connection, threepl: str) -> list[Row]:
    """Exceptions per simulated day and type. Every one is from after the last reset."""
    return _all(
        conn,
        """
        SELECT (created_at AT TIME ZONE 'UTC')::DATE AS day, type, count(*) AS count
        FROM exceptions
        WHERE threepl_id = %s
        GROUP BY 1, 2 ORDER BY 1, 2
        """,
        (threepl,),
    )


# --- The brand portal: one brand's own records -----------------------------------------


def brand_stock(conn: psycopg.Connection, threepl: str, brand: str) -> list[Row]:
    """Every product of the brand with each shelf holding it (none if out of stock)."""
    return _all(
        conn,
        """
        SELECT p.sku, p.description, i.location, i.on_hand
        FROM products p LEFT JOIN inventory i ON i.sku = p.sku
        WHERE p.threepl_id = %s AND p.brand_id = %s
        ORDER BY p.sku, i.location
        """,
        (threepl, brand),
    )


def brand_orders(conn: psycopg.Connection, threepl: str, brand: str, status: str | None):
    """The brand's newest 200 orders, optionally of one status, with their unit counts."""
    return _all(
        conn,
        """
        SELECT o.order_number, o.ship_to_city, o.created_at, o.ship_by, o.status,
               o.shipped_at, o.delivered_at, coalesce(sum(l.qty), 0) AS units
        FROM orders o LEFT JOIN order_lines l ON l.order_number = o.order_number
        WHERE o.threepl_id = %s AND o.brand_id = %s
          AND (%s::TEXT IS NULL OR o.status = %s)
        GROUP BY o.order_number
        ORDER BY o.created_at DESC, o.order_number DESC
        LIMIT 200
        """,
        (threepl, brand, status, status),
    )


def order(
    conn: psycopg.Connection, threepl: str, brand_scope: str, brand: str | None, number: str
) -> Row | None:
    """One order of the 3PL, for staff (brand "*") or for one brand's users."""
    return _one(
        conn,
        """
        SELECT order_number, brand_id, ship_to_city, created_at, ship_by, status, shipped_at,
               delivered_at, carrier, tracking_number
        FROM orders
        WHERE order_number = %s AND threepl_id = %s AND (%s = '*' OR brand_id = %s)
        """,
        (number, threepl, brand_scope, brand),
    )


def order_lines(conn: psycopg.Connection, number: str) -> list[Row]:
    """An order's lines. Call only after order() found the order for this person: the
    lines are walled through their order, but have no 3PL or brand of their own."""
    return _all(
        conn,
        """
        SELECT l.sku, p.description, l.qty
        FROM order_lines l JOIN products p ON p.sku = l.sku
        WHERE l.order_number = %s ORDER BY l.sku
        """,
        (number,),
    )


_INVOICES_SQL = """
SELECT i.invoice_number, i.brand_id, i.period_start, i.period_end, i.issued_at,
       (SELECT coalesce(sum(amount_cents), 0) FROM invoice_lines l
        WHERE l.invoice_number = i.invoice_number) AS total_cents,
       (SELECT coalesce(sum(amount_cents), 0) FROM credits c
        WHERE c.invoice_number = i.invoice_number AND c.brand_id = i.brand_id)
           AS credited_cents
FROM invoices i
WHERE i.threepl_id = %(threepl)s AND (%(scope)s = '*' OR i.brand_id = %(brand)s)
  AND (%(number)s::TEXT IS NULL OR i.invoice_number = %(number)s)
ORDER BY i.issued_at DESC, i.invoice_number DESC
LIMIT 100
"""


def invoices(
    conn: psycopg.Connection,
    threepl: str,
    brand_scope: str,
    brand: str | None,
    number: str | None = None,
) -> list[Row]:
    """The newest 100 invoices (or the one numbered), with totals and credits: every brand's
    for staff (brand "*"), or one brand's for its users."""
    return _all(
        conn,
        _INVOICES_SQL,
        {"threepl": threepl, "scope": brand_scope, "brand": brand, "number": number},
    )


def invoice_credits(conn: psycopg.Connection, threepl: str, brand: str, number: str):
    """Credits on one invoice of this brand, without the agent's reason or the approval."""
    return _all(
        conn,
        """
        SELECT credit_number, line_no, amount_cents, created_at FROM credits
        WHERE invoice_number = %s AND threepl_id = %s AND brand_id = %s
        ORDER BY created_at, credit_number
        """,
        (number, threepl, brand),
    )


def invoice_lines(conn: psycopg.Connection, number: str) -> list[Row]:
    """An invoice's lines. Call only after invoices() found the invoice for this person:
    the lines are walled through their invoice, but have no 3PL or brand of their own."""
    return _all(
        conn,
        """
        SELECT line_no, charge_type, qty, rate_cents, amount_cents FROM invoice_lines
        WHERE invoice_number = %s ORDER BY line_no
        """,
        (number,),
    )
