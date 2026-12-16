"""The MCP server's tools (decision 0030).

Each tool is a small function. The MCP library turns its name, its docstring and its typed
inputs into the tool description an AI assistant's model reads, checks the inputs against
those types before the function runs, and sends back what it returns.

Every tool does the same five things, in `_answer`:

1. Takes the caller from the request: the person whose personal access token came with it
   (endpoint.py checked the token and set it). The model never says who the caller is.
2. Checks the token has calls left (30 a minute, 500 a day; accounts/tokens.py), so a
   looping script cannot hammer the database.
3. Checks the person's role, exactly as the website does (accounts/roles.py).
4. Reads through the shared service layer (src/dockhand/services/), on a connection scoped
   to the person's 3PL and brand as dockhand_web, so row-level security applies too.
5. Records the call (who, which token, the tool, its inputs, the outcome) in
   accounts.mcp_calls. If the record cannot be written, the call fails: no record, no answer.

These are not the agents' tools in src/dockhand/tools/. Those act for a 3PL as a whole
during an agent run; these act for one person, with that person's permissions.

Everything here only reads. A tool's results can include text an agent wrote (its answer
on an exception); the person can read the same text on the website.
"""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Annotated, Any

import psycopg
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from dockhand.accounts import tokens
from dockhand.accounts.roles import allowed, is_staff
from dockhand.accounts.store import User
from dockhand.api.db import brand_scope, connect_auth, scoped_connection
from dockhand.api.settings import Settings
from dockhand.services.exceptions import approval_rows, exception_detail, exception_rows
from dockhand.services.invoices import find_invoice
from dockhand.services.orders import find_order
from dockhand.warehouse import store as warehouse_store

# The most rows a list returns, so one call cannot flood the assistant's context window
MAX_ROWS = 50
MAX_STOCK_ROWS = 200


@dataclass(frozen=True)
class Caller:
    """Who is calling, set by endpoint.py for the length of one request."""

    user: User
    token_number: str
    settings: Settings


caller: ContextVar[Caller | None] = ContextVar("mcp_caller", default=None)

# What every assistant is told about this server when it connects. Like the tool
# descriptions, it says what the data is and what its numbers look like, so the model can
# tell these tools from another server's that also have "orders".
INSTRUCTIONS = """\
Dockhand: AI agents that resolve warehouse exceptions for a third-party logistics provider
(3PL), which stores and ships products for brands. These tools read the 3PL's warehouse
data as the signed-in person sees it in Dockhand: exceptions (EXC-000123), approval
requests (APR-000123), orders (ORD-000123), invoices (INV-000123) and stock by SKU. They
change nothing. Money is in cents.
"""

server = MCPServer("Dockhand", instructions=INSTRUCTIONS)

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

ExceptionNumber = Annotated[
    str, Field(pattern=r"^EXC-\d{6}$", description="An exception number, like EXC-000123")
]
OrderNumber = Annotated[
    str, Field(pattern=r"^ORD-\d{6}$", description="An order number, like ORD-000123")
]
InvoiceNumber = Annotated[
    str, Field(pattern=r"^INV-\d{6}$", description="An invoice number, like INV-000123")
]
Sku = Annotated[
    str | None,
    Field(pattern=r"^[A-Z0-9-]{3,30}$", description="A product SKU, like KRC-HOUSE-12"),
]


class Refused(ToolError):
    """The person's role does not allow this tool, or they must change their password."""


class NotFound(ToolError):
    """Nothing by that number that this person can see."""


class Limited(ToolError):
    """The token used up its calls for now (accounts/tokens.py: CALL_LIMITS)."""


def _limits_text() -> str:
    def window(span) -> str:
        return "a minute" if span.total_seconds() == 60 else "a day"

    return " and ".join(f"{most} {window(span)}" for span, most in tokens.CALL_LIMITS)


def _answer(
    tool: str,
    inputs: dict[str, Any],
    permission: str,
    work: Callable[[psycopg.Connection, User], Any],
) -> Any:
    """Run one tool call for the caller: check, read, record. See the module docstring."""
    current = caller.get()
    if current is None:  # endpoint.py always sets it; a call without it is refused
        raise Refused("Not signed in.")
    user = current.user
    outcome = "error"
    try:
        with connect_auth(current.settings.auth_database_url) as conn:
            wait = tokens.wait_before_next_call(conn, current.token_number)
        if wait is not None:
            outcome = "limited"
            raise Limited(
                f"Too many calls with this token (at most {_limits_text()}). "
                f"Try again in about {wait} seconds."
            )
        if user.must_change_password:
            outcome = "refused"
            raise Refused("Choose a new password on the Dockhand website first.")
        if not allowed(user.role, permission):
            outcome = "refused"
            raise Refused("Your Dockhand role does not allow this.")
        with scoped_connection(current.settings.web_database_url, user) as conn:
            result = work(conn, user)
        if result is None:
            outcome = "not_found"
            raise NotFound("Nothing by that number that you can see in Dockhand.")
        outcome = "ok"
        return result.model_dump(mode="json") if isinstance(result, BaseModel) else result
    finally:
        with connect_auth(current.settings.auth_database_url) as conn:
            tokens.record_call(conn, user, current.token_number, tool, inputs, outcome)


def _capped(name: str, rows: list, limit: int) -> dict[str, Any]:
    """The first `limit` rows, with how many there were in all (the store reads at most 200),
    so the model can say "50 of 120" instead of guessing."""
    return {name: rows[:limit], "shown": min(len(rows), limit), "total": len(rows)}


@server.tool(annotations=READ_ONLY)
def list_open_exceptions() -> dict[str, Any]:
    """List the open warehouse exceptions at your 3PL, newest first: receiving shortages,
    count discrepancies, short picks, damage and billing disputes. Staff also see whether
    an AI agent has worked each one and whether it is waiting for a person. A brand user
    sees only their brand's."""

    def work(conn: psycopg.Connection, user: User) -> dict[str, Any]:
        if is_staff(user.role):
            rows = [row.model_dump(mode="json") for row, _, _ in exception_rows(conn, user, "open")]
        else:
            rows = warehouse_store.exceptions(
                conn, user.threepl_id, brand_scope(user), user.brand_id, "open"
            )
        return _capped("exceptions", rows, MAX_ROWS)

    return _answer("list_open_exceptions", {}, "view_warehouse", work)


@server.tool(annotations=READ_ONLY)
def get_exception(exception_number: ExceptionNumber) -> dict[str, Any]:
    """Get one warehouse exception (EXC-000123) at your 3PL: what the warehouse recorded,
    each AI agent run on it, the agent's proposed resolution, and any approval request
    waiting for a person. For the 3PL's staff."""
    return _answer(
        "get_exception",
        {"exception_number": exception_number},
        "view_console",
        lambda conn, user: exception_detail(conn, user, exception_number),
    )


@server.tool(annotations=READ_ONLY)
def list_waiting_approvals() -> dict[str, Any]:
    """List the actions AI agents asked to take that are waiting for a person to approve or
    reject (APR-000123): the tool, its input, the amount, why it was held, and whether your
    role may decide it. Deciding is done on the Dockhand website. For the 3PL's staff."""

    def work(conn: psycopg.Connection, user: User) -> dict[str, Any]:
        rows = [
            {**row.model_dump(mode="json"), "tool_input": tool_input, "rule": rule}
            for row, tool_input, rule in approval_rows(conn, user, "pending")
        ]
        return _capped("approvals", rows, MAX_ROWS)

    return _answer("list_waiting_approvals", {}, "view_console", work)


@server.tool(annotations=READ_ONLY)
def get_order(order_number: OrderNumber) -> dict[str, Any]:
    """Get one warehouse order (ORD-000123) shipped by your 3PL for a brand: status (open,
    held, shipped), ship-by date, lines, carrier, tracking number and delivery. Never the
    end customer's name."""
    return _answer(
        "get_order",
        {"order_number": order_number},
        "view_warehouse",
        lambda conn, user: find_order(conn, user, order_number),
    )


@server.tool(annotations=READ_ONLY)
def get_stock(sku: Sku = None) -> dict[str, Any]:
    """Get the stock on hand at your 3PL's warehouse, by product and shelf location, for one
    SKU or for every product you can see."""

    def work(conn: psycopg.Connection, user: User) -> dict[str, Any]:
        rows = warehouse_store.shelves(conn, user.threepl_id, brand_scope(user), user.brand_id)
        if sku is not None:
            rows = [r for r in rows if r["sku"] == sku]
        return _capped("shelves", rows, MAX_STOCK_ROWS)

    return _answer("get_stock", {"sku": sku}, "view_warehouse", work)


@server.tool(annotations=READ_ONLY)
def get_invoice(invoice_number: InvoiceNumber) -> dict[str, Any]:
    """Get one invoice (INV-000123) your 3PL sent a brand for warehouse services: each line
    (receiving, storage, orders, extra units) with quantity, rate and amount, credits
    given, and the total. Money is in cents."""
    return _answer(
        "get_invoice",
        {"invoice_number": invoice_number},
        "view_warehouse",
        lambda conn, user: find_invoice(conn, user, invoice_number),
    )
