"""The billing agent's tools: get_invoice, get_rate_card, get_activity_log, draft_credit.

The three that read follow the same rules as every agent's read tools: the read-only
`dockhand_agent` user, every query filtered by the run's scope, and another brand's invoice
reads as "not found".

draft_credit follows the rules of the other acting tools (actions.py, damage.py):

- It writes through the `dockhand_actor` user, which can only add rows to `credits`.
- It works only on the invoice of the exception the run is working, and the model gives
  no amount: the harness re-prices the line from the week's records and the rate card
  (warehouse/billing.py), and the credit is what was billed minus that. If nothing was
  overbilled the tool refuses. One credit per invoice line.
- The permission hook decides first (policies/default.toml): a credit always waits for a
  person. `credit_value` is the measure shown to the approver, worked out the same way.
"""

from typing import Any

import psycopg

from dockhand.harness.loop import ToolCall
from dockhand.harness.tools import Field, RunScope, ToolSpec
from dockhand.tools.actions import NOT_SET_UP
from dockhand.tools.warehouse import scope_params, temporary_failures
from dockhand.warehouse import billing
from dockhand.warehouse.db import AgentConnection

Conn = psycopg.Connection | AgentConnection

INVOICE_NUMBER = Field(
    "invoice_number",
    "string",
    "The invoice's number, for example INV-000012",
    max_length=10,
    pattern=r"INV-\d{6}",
)
CHARGE_TYPE = Field(
    "charge_type",
    "string",
    "The invoice line's charge: receiving, storage, orders or extra_units",
    max_length=11,
    pattern="|".join(billing.CHARGE_TYPES),
)
LINE_NO = Field(
    "line_no",
    "integer",
    "The invoice line to credit: 1 receiving, 2 storage, 3 orders, 4 extra_units",
)
REASON = Field(
    "reason",
    "string",
    "Why the line was billed too high, in one sentence, for example 'Billed at $3.60 an "
    "order; the contract rate is $3.00.'",
    max_length=300,
)

# The exception's invoice, checked against the run's scope
DISPUTED_INVOICE = """
    SELECT i.invoice_number, i.brand_id, i.period_start, i.period_end
    FROM exceptions e JOIN invoices i ON i.invoice_number = e.invoice_number
    WHERE e.exception_number = %s AND e.type = 'billing_dispute'
      AND e.threepl_id = %s AND (%s::text IS NULL OR e.brand_id = %s)
"""


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def billing_tools(conn: Conn, actor: Conn | None) -> list[ToolSpec]:
    """The billing agent's own tools: reading through `conn`, acting through `actor`."""

    def get_invoice(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        number = tool_input["invoice_number"]
        invoice = _invoice(conn, scope, number)
        if invoice is None:
            return f"No invoice {number} was found for this brand."
        lines = conn.execute(
            "SELECT line_no, charge_type, qty, rate_cents, amount_cents FROM invoice_lines "
            "WHERE invoice_number = %s ORDER BY line_no",
            (number,),
        ).fetchall()
        credits = conn.execute(
            "SELECT credit_number, line_no, amount_cents FROM credits "
            "WHERE invoice_number = %s ORDER BY line_no",
            (number,),
        ).fetchall()
        return {
            "invoice_number": number,
            "period_start": invoice[2],
            "period_end": invoice[3],
            "lines": [
                {
                    "line": n,
                    "charge": charge,
                    "qty": qty,
                    "rate": _money(rate),
                    "amount": _money(amount),
                }
                for n, charge, qty, rate, amount in lines
            ],
            "total": _money(sum(line[4] for line in lines)),
            "credits_already_made": [
                {"credit": c, "line": n, "amount": _money(a)} for c, n, a in credits
            ],
        }

    def get_rate_card(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if scope.brand_id is None:
            return "This run has no brand, so there is no rate card to read."
        card = billing.rate_card(conn, scope.threepl_id, scope.brand_id)
        if card is None:
            return "No rate card was found for this brand."
        return {
            "brand": card.brand_id,
            "receiving_per_unit": _money(card.receiving_per_unit_cents),
            "storage_per_pallet_per_week": _money(card.storage_per_pallet_week_cents),
            "per_order_shipped": _money(card.pick_per_order_cents),
            "per_extra_unit_shipped": _money(card.pick_per_extra_unit_cents),
            "damaged_units_charged_for_receiving": card.bill_damaged_receiving,
            "free_pallets_per_week": card.free_pallets,
        }

    def get_activity_log(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        number, charge = tool_input["invoice_number"], tool_input["charge_type"]
        invoice = _invoice(conn, scope, number)
        if invoice is None:
            return f"No invoice {number} was found for this brand."
        _, brand_id, start, end = invoice
        activity = billing.week_activity(conn, scope.threepl_id, brand_id, start, end)
        result: dict[str, Any] = {"invoice_number": number, "period": f"{start} to {end}"}
        if charge == "receiving":
            result |= {
                "units_received": activity.units_received,
                "units_damaged_at_the_dock": activity.units_damaged,
                "receipts": [
                    {"receipt": r, "received": received, "damaged": damaged}
                    for r, received, damaged in activity.receipts
                ],
            }
        elif charge == "storage":
            result |= {"pallets_in_storage_when_the_week_closed": activity.pallets}
        else:
            result |= {
                "orders_shipped": len(activity.orders),
                "units_shipped": activity.units_shipped,
                "extra_units": activity.units_shipped - len(activity.orders),
            }
            if charge == "orders":
                billed = conn.execute(
                    "SELECT billed_orders FROM invoice_lines "
                    "WHERE invoice_number = %s AND charge_type = 'orders'",
                    (number,),
                ).fetchone()
                result |= _compare_orders(billed[0] if billed else [], activity)
        return result

    def draft_credit(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if actor is None:
            return NOT_SET_UP
        if scope.exception_number is None or scope.approval_number is None:
            # The policy makes this tool always wait for a person, so it only ever runs
            # from an approval. This check holds even if the policy file were changed.
            return "Refused: a credit is only made after a person approves it."
        line_no = tool_input["line_no"]
        with actor.transaction():
            priced = _reprice(actor, scope, line_no)
            if isinstance(priced, str):
                return priced
            invoice_number, charge, billed, correct = priced
            done = actor.execute(
                "SELECT credit_number FROM credits WHERE invoice_number = %s AND line_no = %s",
                (invoice_number, line_no),
            ).fetchone()
            if done is not None:
                return f"Not run: line {line_no} of {invoice_number} already has {done[0]}."
            if billed <= correct.amount_cents:
                return (
                    f"Refused: re-priced from the week's records and the rate card, line "
                    f"{line_no} ({charge}) comes to {_money(correct.amount_cents)} and was "
                    f"billed {_money(billed)}. Nothing was overbilled, so there is nothing "
                    "to credit."
                )
            credit = actor.execute(
                """
                INSERT INTO credits (threepl_id, brand_id, invoice_number, line_no,
                                     billed_cents, correct_cents, amount_cents, reason,
                                     exception_number, approval_number)
                SELECT threepl_id, brand_id, invoice_number, %s, %s, %s, %s, %s, %s, %s
                FROM invoices WHERE invoice_number = %s
                RETURNING credit_number
                """,
                (
                    line_no,
                    billed,
                    correct.amount_cents,
                    billed - correct.amount_cents,
                    tool_input["reason"],
                    scope.exception_number,
                    scope.approval_number,
                    invoice_number,
                ),
            ).fetchone()[0]
        return {
            "credit_number": credit,
            "invoice_number": invoice_number,
            "line": line_no,
            "charge": charge,
            "billed": _money(billed),
            "correct": f"{_money(correct.amount_cents)} ({correct.qty} x "
            f"{_money(correct.rate_cents)})",
            "credit": _money(billed - correct.amount_cents),
            "status": "credited on the brand's next invoice",
        }

    return [
        ToolSpec(
            "get_invoice",
            "Get one of this brand's invoices: its week, each line's charge, quantity, rate "
            "and amount, and any credits already made against it.",
            [INVOICE_NUMBER],
            temporary_failures(conn, get_invoice),
        ),
        ToolSpec(
            "get_rate_card",
            "Get this brand's contract prices and its contract terms: whether damaged units "
            "are charged for receiving, and the pallets stored free each week.",
            [],
            temporary_failures(conn, get_rate_card),
        ),
        ToolSpec(
            "get_activity_log",
            "Get what the warehouse's own records show for one charge in an invoice's week: "
            "units received and damaged (receiving), pallets counted when the week closed "
            "(storage), or orders and units shipped (orders, extra_units), including any "
            "order billed more than once.",
            [INVOICE_NUMBER, CHARGE_TYPE],
            temporary_failures(conn, get_activity_log),
        ),
        ToolSpec(
            "draft_credit",
            "Credit the brand for one line of this exception's invoice that was billed too "
            "high. The harness re-prices the line and credits the difference; you give only "
            "the line and the reason. Always held for a person's approval first.",
            [LINE_NO, REASON],
            temporary_failures(actor, draft_credit) if actor else draft_credit,
        ),
    ]


def _invoice(conn: Conn, scope: RunScope, number: str):
    return conn.execute(
        "SELECT invoice_number, brand_id, period_start, period_end FROM invoices "
        "WHERE invoice_number = %s AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)",
        (number, *scope_params(scope)),
    ).fetchone()


def _compare_orders(billed: list[str], activity: billing.Activity) -> dict[str, Any]:
    """Which orders the invoice billed more than once, or billed without shipping them."""
    shipped = {number for number, _ in activity.orders}
    twice = sorted({n for n in billed if billed.count(n) > 1})
    not_shipped = sorted({n for n in billed if n not in shipped})
    return {
        "orders_billed": len(billed),
        "orders_billed_more_than_once": twice,
        "orders_billed_but_not_shipped_this_week": not_shipped,
    }


def _reprice(conn: Conn, scope: RunScope, line_no: int):
    """(invoice, charge, billed cents, correct Line) for a line of the exception's
    invoice, or a refusal message."""
    if scope.exception_number is None:
        return "Refused: this run is not working an exception."
    invoice = conn.execute(DISPUTED_INVOICE, (scope.exception_number, *scope_params(scope)))
    invoice = invoice.fetchone()
    if invoice is None:
        return f"Refused: exception {scope.exception_number} is not a billing dispute."
    number, brand_id, start, end = invoice
    line = conn.execute(
        "SELECT charge_type, amount_cents FROM invoice_lines "
        "WHERE invoice_number = %s AND line_no = %s",
        (number, line_no),
    ).fetchone()
    if line is None:
        return f"Refused: {number} has no line {line_no}."
    card = billing.rate_card(conn, scope.threepl_id, brand_id)
    if card is None:
        return "Refused: the brand has no rate card, so the line cannot be re-priced."
    activity = billing.week_activity(conn, scope.threepl_id, brand_id, start, end)
    charge, billed = line
    return number, charge, billed, billing.price(activity, card)[charge]


def credit_value(conn: Conn, scope: RunScope):
    """The permission hook's measure for draft_credit, in cents: the line's billed amount
    minus the re-priced amount, from the database; the model only names the line. None if
    it cannot be worked out, so an unknown value is never treated as small."""

    def measure(call: ToolCall) -> int | None:
        try:
            priced = _reprice(conn, scope, int(call.input.get("line_no", 0)))
        except (psycopg.Error, TypeError, ValueError):
            if isinstance(conn, AgentConnection):
                conn.reset()
            return None
        if isinstance(priced, str):
            return None
        _, _, billed, correct = priced
        return max(0, billed - correct.amount_cents)

    return measure
