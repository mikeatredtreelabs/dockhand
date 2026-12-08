"""Read-only warehouse tools for the receiving agent: get_asn, get_receipt, get_brand_rules.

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

# Every query on a brand-owned table ends with the same scope filter:
#     threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
# When the run has no brand (the second value is NULL) only the 3PL filter applies. It is
# written out in each query, not pasted in, so all SQL stays constant text.


def _scope_params(scope: RunScope) -> tuple[str, str | None, str | None]:
    return (scope.threepl_id, scope.brand_id, scope.brand_id)


def _temporary_failures(conn: psycopg.Connection | AgentConnection, handler: Handler) -> Handler:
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
            (tool_input["asn_number"], *_scope_params(scope)),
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
            (tool_input["asn_number"], *_scope_params(scope)),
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

    return [
        ToolSpec(
            "get_asn",
            "Get an ASN (advance ship notice): what the supplier said it shipped, by SKU, "
            "with each SKU's unit cost in cents.",
            [ASN_NUMBER],
            _temporary_failures(conn, get_asn),
        ),
        ToolSpec(
            "get_receipt",
            "Get the receipt for an ASN: what the warehouse actually counted, by SKU.",
            [ASN_NUMBER],
            _temporary_failures(conn, get_receipt),
        ),
        ToolSpec(
            "get_brand_rules",
            "Get this run's brand: its shortage tolerance (percent of the ASN quantity "
            "accepted without telling the brand) and its handling rules.",
            [],
            _temporary_failures(conn, get_brand_rules),
        ),
    ]
