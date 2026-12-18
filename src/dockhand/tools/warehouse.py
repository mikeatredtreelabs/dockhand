"""Read-only warehouse tools for the receiving agent: get_asn, get_receipt, get_brand_rules,
get_history.

Each tool reads the simulated warehouse system through a connection opened with
`connect_agent()`: the read-only `dockhand_agent` user, in a read-only session.

Every query filters by the run's scope, which the harness passes in as `RunScope`:
the 3PL always, and the brand when the run has one. The model only supplies document
numbers. An ASN that belongs to another brand is reported as not found, exactly like one
that does not exist, so a tool never reveals that another brand's document exists.

When the database fails in a way that may pass (a lost connection, a query cancelled after
its time limit), a tool raises TemporaryToolError and the harness retries it (component 6).
With an `AgentConnection`, the lost connection is thrown away first, so the retry gets a
fresh one.
"""

import functools
from typing import Any

import psycopg

from dockhand.harness.conversation import TemporaryToolError
from dockhand.harness.tools import Field, Handler, RunScope, ToolSpec
from dockhand.warehouse.db import AgentConnection

ASN_NUMBER = Field(
    "asn_number",
    "string",
    "The ASN number, for example ASN-000007",
    max_length=10,
    pattern=r"ASN-\d{6}",
)

# How far back get_history looks, in days before the exception being worked
HISTORY_WINDOW_DAYS = 90
# How many earlier shortages get_history lists in full (all of them are counted)
HISTORY_LISTED = 5

# Every query on a brand-owned table ends with the same scope filter:
#     threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
# When the run has no brand (the second value is NULL) only the 3PL filter applies. It is
# written out in each query, not pasted in, so all SQL stays constant text.


def scope_params(scope: RunScope) -> tuple[str, str | None, str | None]:
    return (scope.threepl_id, scope.brand_id, scope.brand_id)


def temporary_failures(conn: psycopg.Connection | AgentConnection, handler: Handler) -> Handler:
    """Report database failures that may pass as TemporaryToolError, so the harness retries.

    psycopg raises OperationalError for a lost connection or a cancelled query (the
    statement timeout), and InterfaceError for a connection that is already closed. The
    error type decides, never the wording of its message. Other errors, such as a mistake
    in a query, are left alone: retrying would not help.
    """

    @functools.wraps(handler)
    def run(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        try:
            return handler(scope, tool_input)
        except (psycopg.OperationalError, psycopg.InterfaceError) as error:
            if isinstance(conn, AgentConnection):
                conn.reset()  # the next try opens a fresh connection
            raise TemporaryToolError(f"{type(error).__name__}: {error}") from error

    return run


def warehouse_tools(conn: psycopg.Connection | AgentConnection) -> list[ToolSpec]:
    """The receiving agent's tools, reading through `conn`.

    In a real run `conn` is an AgentConnection, which reopens after a lost connection.
    Tests may pass a plain agent connection.
    """

    def get_asn(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        header = conn.execute(
            """
            SELECT asn_number, brand_id, supplier, created_at, expected_at, status
            FROM asns
            WHERE asn_number = %s
              AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
            """,
            (tool_input["asn_number"], *scope_params(scope)),
        ).fetchone()
        if header is None:
            return f"No ASN {tool_input['asn_number']} was found for this brand."
        lines = conn.execute(
            """
            SELECT l.sku, p.description, l.expected_qty, p.unit_cost_cents
            FROM asn_lines l JOIN products p ON p.sku = l.sku
            WHERE l.asn_number = %s
            ORDER BY l.sku
            """,
            (header[0],),
        ).fetchall()
        return {
            "asn_number": header[0],
            "brand_id": header[1],
            "supplier": header[2],
            "created_at": header[3],
            "expected_at": header[4],
            "status": header[5],
            "lines": [
                {"sku": sku, "description": desc, "expected_qty": qty, "unit_cost_cents": cost}
                for sku, desc, qty, cost in lines
            ],
        }

    def get_receipt(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        header = conn.execute(
            """
            SELECT receipt_number, asn_number, received_at
            FROM receipts
            WHERE asn_number = %s
              AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
            """,
            (tool_input["asn_number"], *scope_params(scope)),
        ).fetchone()
        if header is None:
            return f"No receipt was found for ASN {tool_input['asn_number']} for this brand."
        lines = conn.execute(
            "SELECT sku, received_qty FROM receipt_lines WHERE receipt_number = %s ORDER BY sku",
            (header[0],),
        ).fetchall()
        return {
            "receipt_number": header[0],
            "asn_number": header[1],
            "received_at": header[2],
            "lines": [{"sku": sku, "received_qty": qty} for sku, qty in lines],
        }

    def get_brand_rules(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if scope.brand_id is None:
            return "This run is not for a single brand, so there are no brand rules to read."
        row = conn.execute(
            "SELECT name, shortage_tolerance_pct, handling_rules FROM brands "
            "WHERE id = %s AND threepl_id = %s",
            (scope.brand_id, scope.threepl_id),
        ).fetchone()
        if row is None:
            return "No rules were found for this brand."
        return {
            "brand": row[0],
            "shortage_tolerance_pct": float(row[1]),
            "handling_rules": row[2],
        }

    def get_history(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        """Earlier receiving shortages for this brand from the same supplier (memory across
        sessions). Facts written by code from the warehouse's own records, never text a model
        wrote, so a mistake or an injected instruction in one run can't reach later runs.

        Everything comes from the run's scope: the exception it is working, its 3PL and its
        brand. The model gives no input, so it can't ask for another brand's history.
        """
        if scope.brand_id is None or scope.exception_number is None:
            return "This run is not about one brand's receiving exception, so there is no history."
        this = conn.execute(
            """
            SELECT a.supplier, e.created_at, e.details
            FROM exceptions e JOIN asns a ON a.asn_number = e.asn_number
            WHERE e.exception_number = %s AND e.type = 'receiving_shortage'
              AND e.threepl_id = %s AND e.brand_id = %s
              AND a.threepl_id = %s AND a.brand_id = %s
            """,
            (
                scope.exception_number,
                scope.threepl_id,
                scope.brand_id,
                scope.threepl_id,
                scope.brand_id,
            ),
        ).fetchone()
        if this is None:
            return "No history: this exception's ASN was not found for this brand."
        supplier, created_at, details = this
        rows = conn.execute(
            """
            SELECT e.exception_number, e.created_at, e.asn_number, e.details
            FROM exceptions e JOIN asns a ON a.asn_number = e.asn_number
            WHERE e.type = 'receiving_shortage'
              AND e.threepl_id = %s AND e.brand_id = %s
              AND a.threepl_id = %s AND a.brand_id = %s
              AND a.supplier = %s
              AND e.exception_number <> %s
              AND e.created_at < %s
              AND e.created_at >= %s - make_interval(days => %s)
            ORDER BY e.created_at DESC, e.exception_number DESC
            """,
            (
                scope.threepl_id,
                scope.brand_id,
                scope.threepl_id,
                scope.brand_id,
                supplier,
                scope.exception_number,
                created_at,
                created_at,
                HISTORY_WINDOW_DAYS,
            ),
        ).fetchall()
        these_skus = {line["sku"] for line in details}
        return {
            "supplier": supplier,
            "window_days": HISTORY_WINDOW_DAYS,
            "earlier_shortages": len(rows),
            "earlier_shortages_on_these_skus": sum(
                1 for row in rows if these_skus & {line["sku"] for line in row[3]}
            ),
            "most_recent": [
                {
                    "exception_number": number,
                    "date": when.date().isoformat(),
                    "asn_number": asn_number,
                    "short": [
                        {"sku": line["sku"], "units_short": line["short_qty"]} for line in lines
                    ],
                }
                for number, when, asn_number, lines in rows[:HISTORY_LISTED]
            ],
        }

    return [
        ToolSpec(
            "get_asn",
            "Get an ASN (advance ship notice): what the supplier said it shipped, by SKU, "
            "with each SKU's unit cost in cents.",
            [ASN_NUMBER],
            temporary_failures(conn, get_asn),
        ),
        ToolSpec(
            "get_receipt",
            "Get the receipt for an ASN: what the warehouse actually counted, by SKU.",
            [ASN_NUMBER],
            temporary_failures(conn, get_receipt),
        ),
        ToolSpec(
            "get_brand_rules",
            "Get this run's brand: its shortage tolerance (percent of the ASN quantity "
            "accepted without telling the brand) and its handling rules.",
            [],
            temporary_failures(conn, get_brand_rules),
        ),
        ToolSpec(
            "get_history",
            "Get this brand's earlier receiving shortages from the same supplier as this "
            f"exception's ASN, in the {HISTORY_WINDOW_DAYS} days before it: how many, how "
            f"many on the same SKUs, and the {HISTORY_LISTED} most recent with their short "
            "SKUs. Takes no input.",
            [],
            temporary_failures(conn, get_history),
        ),
    ]
