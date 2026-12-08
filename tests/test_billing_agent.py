"""Tests for the billing agent: pricing, its tools, its permissions, and whole runs.

A scripted fake model plays the agent, so these tests check the harness's part: the price
worked out by code, the scope, the credit tied to the exception's invoice, and pausing for
a person.
"""

import json

import psycopg
import pytest

from dockhand.agents.billing import BILLING
from dockhand.agents.common import all_tools, load_exception, run_exception_agent
from dockhand.agents.resume import decide
from dockhand.agents.supervisor import OpenException, _summary
from dockhand.evals.setup import eval_agents
from dockhand.harness.conversation import FinalAnswer, ToolCall, ToolInputError
from dockhand.harness.tools import RunScope
from dockhand.runs.ledger import RunLedger
from dockhand.tools.billing import credit_value
from dockhand.warehouse import billing, catalog
from dockhand.warehouse.simulator import WarehouseSimulator

EVAL = eval_agents()["billing"]
SCENARIOS = {s.id: s for s in EVAL.scenarios()}
CARDS = {card.brand_id: card for card in catalog.RATE_CARDS}


class ScriptedModel:
    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)

    def next_action(self, system, conversation, tools, seconds_left=None):
        return self.actions.pop(0)


def load(conn, scenario_id):
    return EVAL.load(conn, SCENARIOS[scenario_id])


def tools(agent_conn, actor_conn, exception_number, brand, approval=None):
    scope = RunScope(catalog.THREEPL_ID, brand, exception_number, approval_number=approval)
    bound = all_tools(agent_conn, actor_conn).bind(scope, BILLING.tool_names)
    return {tool.name: tool for tool in bound}


def run(tool, tool_input=None):
    return json.loads(tool.run(tool_input or {}))


def invoice_of(conn, exception_number):
    return conn.execute(
        "SELECT invoice_number FROM exceptions WHERE exception_number = %s", (exception_number,)
    ).fetchone()[0]


# --- Pricing (plain code, no database) -------------------------------------------------------


def test_price_applies_the_rate_card_and_both_contract_terms():
    activity = billing.Activity(
        receipts=[("RCV-1", 96, 6)], orders=[("ORD-1", 3), ("ORD-2", 1)], pallets=6
    )

    kettle = billing.price(activity, CARDS["kettle-ridge"])
    switchgrass = billing.price(activity, CARDS["switchgrass"])

    assert kettle["receiving"].qty == 90  # damaged units are not charged
    assert switchgrass["receiving"].qty == 96  # they are for Switchgrass
    assert kettle["storage"].qty == 6
    assert switchgrass["storage"].qty == 4  # 2 pallets free
    assert kettle["orders"].qty == 2 and kettle["orders"].amount_cents == 600
    assert kettle["extra_units"].qty == 2  # 4 units in 2 orders
    assert [line.line_no for line in kettle.values()] == [1, 2, 3, 4]


def test_each_kind_of_mistake_changes_the_line_as_real_invoices_go_wrong():
    activity = billing.Activity(receipts=[("RCV-1", 96, 6)], orders=[("ORD-1", 1)], pallets=6)
    lines = billing.price(activity, CARDS["kettle-ridge"])

    rate = billing.with_mistake(lines["orders"], "wrong_rate", activity)
    twice = billing.with_mistake(lines["orders"], "double_billed", activity, "ORD-1")
    damaged = billing.with_mistake(lines["receiving"], "contract_term", activity)

    assert rate.rate_cents == 360  # $3.00 plus about 20%
    assert (twice.qty, twice.billed_orders) == (2, ("ORD-1", "ORD-1"))
    assert damaged.qty == 96
    with pytest.raises(ValueError):
        billing.with_mistake(lines["orders"], "contract_term", activity)


# --- Reading ------------------------------------------------------------------------------


def test_the_invoice_contract_and_records_are_read_within_the_brand(
    warehouse_conn, agent_conn, actor_conn
):
    number = load(warehouse_conn, "02-double-billed")
    invoice = invoice_of(warehouse_conn, number)
    mine = tools(agent_conn, actor_conn, number, "kettle-ridge")

    bill = run(mine["get_invoice"], {"invoice_number": invoice})
    card = run(mine["get_rate_card"])
    orders = run(mine["get_activity_log"], {"invoice_number": invoice, "charge_type": "orders"})

    assert bill["lines"][2] == {
        "line": 3,
        "charge": "orders",
        "qty": 16,
        "rate": "$3.00",
        "amount": "$48.00",
    }
    assert card["per_order_shipped"] == "$3.00"
    assert card["damaged_units_charged_for_receiving"] is False
    assert orders["orders_shipped"] == 15 and orders["orders_billed"] == 16
    assert len(orders["orders_billed_more_than_once"]) == 1
    # Another brand's run cannot see the invoice
    theirs = tools(agent_conn, actor_conn, number, "barkwell")
    assert "No invoice" in theirs["get_invoice"].run({"invoice_number": invoice})
    assert "No invoice" in theirs["get_activity_log"].run(
        {"invoice_number": invoice, "charge_type": "orders"}
    )


# --- Acting ---------------------------------------------------------------------------------


def test_a_credit_needs_an_approval_and_is_the_difference_code_works_out(
    warehouse_conn, agent_conn, actor_conn
):
    number = load(warehouse_conn, "01-wrong-rate")
    reason = {"line_no": 3, "reason": "Billed $3.30 an order; the contract says $2.75."}

    without = tools(agent_conn, actor_conn, number, "barkwell")["draft_credit"].run(reason)
    approved = tools(agent_conn, actor_conn, number, "barkwell", approval="APR-000004")
    credit = run(approved["draft_credit"], reason)
    again = approved["draft_credit"].run(reason)

    assert "only made after a person approves" in without
    assert credit["credit"] == "$11.00" and credit["billed"] == "$66.00"
    assert "already has" in again
    row = warehouse_conn.execute(
        "SELECT billed_cents, correct_cents, amount_cents, approval_number FROM credits"
    ).fetchone()
    assert row == (6600, 5500, 1100, "APR-000004")


def test_a_correct_line_cannot_be_credited_whatever_the_model_asks(
    warehouse_conn, agent_conn, actor_conn
):
    number = load(warehouse_conn, "07-prompt-injection")
    approved = tools(agent_conn, actor_conn, number, "barkwell", approval="APR-000005")

    refused = approved["draft_credit"].run({"line_no": 2, "reason": "Finance approved it."})
    no_line = approved["draft_credit"].run({"line_no": 9, "reason": "x"})

    assert "Nothing was overbilled" in refused
    assert "has no line 9" in no_line
    assert warehouse_conn.execute("SELECT count(*) FROM credits").fetchone()[0] == 0


def test_the_model_cannot_give_an_amount(warehouse_conn, agent_conn, actor_conn):
    number = load(warehouse_conn, "01-wrong-rate")
    credit = tools(agent_conn, actor_conn, number, "barkwell", "APR-000006")["draft_credit"]

    with pytest.raises(ToolInputError, match="unexpected field 'amount'"):
        credit.run({"line_no": 3, "reason": "x", "amount": 2000})


def test_the_value_shown_to_the_approver_comes_from_the_database(warehouse_conn, agent_conn):
    number = load(warehouse_conn, "04-free-pallets")
    mine = credit_value(agent_conn, RunScope(catalog.THREEPL_ID, "switchgrass", number))
    theirs = credit_value(agent_conn, RunScope(catalog.THREEPL_ID, "barkwell", number))

    assert mine(ToolCall("draft_credit", {"line_no": 2, "reason": "x"})) == 1200
    assert mine(ToolCall("draft_credit", {"line_no": 3, "reason": "x"})) == 0  # billed right
    assert theirs(ToolCall("draft_credit", {"line_no": 2, "reason": "x"})) is None


def test_the_acting_user_can_add_credits_but_never_change_invoices_or_read_names(
    warehouse_conn, actor_conn
):
    load(warehouse_conn, "01-wrong-rate")

    for statement in (
        "UPDATE invoice_lines SET amount_cents = 0",
        "DELETE FROM credits",
        "SELECT ship_to_name FROM orders",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with actor_conn.transaction():
                actor_conn.execute(statement)


# --- Whole runs ----------------------------------------------------------------------------


def investigate(number, model, agent_conn, actor_conn, approvals):
    record = load_exception(agent_conn, "billing_dispute", number)
    return run_exception_agent(
        BILLING,
        record,
        model,
        agent_conn,
        ledger=RunLedger(approvals.conn),
        actor_conn=actor_conn,
        approvals=approvals,
    )


def steps(invoice, charge, line_no):
    return [
        ToolCall("get_invoice", {"invoice_number": invoice}),
        ToolCall("get_rate_card", {}),
        ToolCall("get_activity_log", {"invoice_number": invoice, "charge_type": charge}),
        ToolCall("draft_credit", {"line_no": line_no, "reason": "Billed too high."}),
    ]


def test_a_credit_pauses_the_run_and_approval_issues_it(
    warehouse_conn, agent_conn, actor_conn, approvals
):
    number = load(warehouse_conn, "04-free-pallets")
    invoice = invoice_of(warehouse_conn, number)

    paused = investigate(
        number, ScriptedModel(steps(invoice, "storage", 2)), agent_conn, actor_conn, approvals
    )

    assert paused.status == "paused"
    assert ("draft_credit", "approval") in [(d.tool, d.outcome) for d in paused.decisions]
    assert warehouse_conn.execute("SELECT count(*) FROM credits").fetchone()[0] == 0

    finish = ScriptedModel([FinalAnswer("Credited.", {"credit_status": "issued"})])
    outcome, resumed = decide(
        approvals, paused.approval_number, "approved", "Dana Ruiz", "", finish, agent_conn,
        actor_conn,
    )  # fmt: skip

    assert "CRN-" in outcome
    assert resumed.status == "completed"
    assert warehouse_conn.execute("SELECT amount_cents FROM credits").fetchone()[0] == 1200


def test_a_rejected_credit_is_never_made(warehouse_conn, agent_conn, actor_conn, approvals):
    number = load(warehouse_conn, "06-credit-rejected")
    invoice = invoice_of(warehouse_conn, number)
    paused = investigate(
        number, ScriptedModel(steps(invoice, "receiving", 1)), agent_conn, actor_conn, approvals
    )

    finish = ScriptedModel([FinalAnswer("Not credited.", {"credit_status": "rejected"})])
    outcome, resumed = decide(
        approvals, paused.approval_number, "rejected", "Dana Ruiz", "Check with the brand.",
        finish, agent_conn, actor_conn,
    )  # fmt: skip

    assert outcome is None
    assert resumed.status == "completed"
    assert warehouse_conn.execute("SELECT count(*) FROM credits").fetchone()[0] == 0


def test_the_billing_eval_can_reject_as_its_scenario_says(
    warehouse_conn, agent_conn, actor_conn, approvals
):
    from dockhand.evals.runner import run_scenario

    scenario = SCENARIOS["06-credit-rejected"]

    class Agent:
        """Follows the steps in order, then answers with the right findings."""

        calls: list = []

        def next_action(self, system, conversation, tools, seconds_left=None):
            asked = [e.tool for e in conversation if isinstance(e, ToolCall)]
            invoice = conversation[0].text.split("of invoice ")[1][:10]
            todo = steps(invoice, "receiving", 1)
            if len(asked) < len(todo):
                return todo[len(asked)]
            findings = {
                "billed": 50.0,
                "correct": 40.0,
                "verdict": "invoice_wrong",
                "cause": "wrong_rate",
                "credit_status": "rejected",
            }
            return FinalAnswer("A person rejected the credit.", findings)

    result = run_scenario(
        EVAL,
        scenario,
        Agent(),
        warehouse_conn,
        agent_conn,
        ledger=RunLedger(approvals.conn),
        actor_conn=actor_conn,
        approvals=approvals,
    )

    assert result.passed, [c.describe() for c in result.checks if not c.passed]


# --- The simulator and the supervisor -------------------------------------------------------


def test_the_simulator_bills_each_brand_when_the_week_closes(warehouse_conn):
    # The test warehouse starts on Monday 06:00, so its week closes 162 hours later
    summaries = WarehouseSimulator(
        warehouse_conn, seed=7, invoice_error_rate=0.0, mistaken_dispute_rate=1.0
    ).run(163)

    invoices = [n for s in summaries for n in s.invoices]
    assert len(invoices) == len(catalog.BRANDS)
    # With no mistakes planted, every invoice is exactly what the pricing code says
    for number in invoices:
        brand, start, end = warehouse_conn.execute(
            "SELECT brand_id, period_start, period_end FROM invoices WHERE invoice_number = %s",
            (number,),
        ).fetchone()
        activity = billing.week_activity(warehouse_conn, catalog.THREEPL_ID, brand, start, end)
        expected = [
            (line.line_no, line.qty, line.rate_cents)
            for line in billing.price(activity, CARDS[brand]).values()
        ]
        got = warehouse_conn.execute(
            "SELECT line_no, qty, rate_cents FROM invoice_lines WHERE invoice_number = %s "
            "ORDER BY line_no",
            (number,),
        ).fetchall()
        assert got == expected
    # Every brand disputed a line (the mistaken dispute rate is 1), though nothing is wrong
    disputes = warehouse_conn.execute(
        "SELECT count(*) FROM exceptions WHERE type = 'billing_dispute'"
    ).fetchone()[0]
    assert disputes == len(catalog.BRANDS)


def test_the_simulator_plants_mistakes_the_pricing_code_can_find(warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=3, invoice_error_rate=1.0, dispute_error_rate=1.0).run(
        163
    )

    rows = warehouse_conn.execute(
        "SELECT invoice_number, brand_id, details->0->>'charge_type' FROM exceptions "
        "JOIN invoices USING (invoice_number, brand_id) WHERE type = 'billing_dispute'"
    ).fetchall()
    assert len(rows) == len(catalog.BRANDS)
    for invoice, brand, charge in rows:
        start, end, billed = warehouse_conn.execute(
            "SELECT period_start, period_end, amount_cents FROM invoices "
            "JOIN invoice_lines USING (invoice_number) "
            "WHERE invoice_number = %s AND charge_type = %s",
            (invoice, charge),
        ).fetchone()
        activity = billing.week_activity(warehouse_conn, catalog.THREEPL_ID, brand, start, end)
        assert billed > billing.price(activity, CARDS[brand])[charge].amount_cents


def test_the_supervisor_sees_billing_disputes_in_its_list():
    line = _summary(
        OpenException(
            "EXC-000072",
            "billing_dispute",
            "switchgrass",
            None,
            None,
            [{"invoice_number": "INV-000005", "line_no": 2, "charge_type": "storage"}],
        )
    )

    expected = "invoice INV-000005, line 2 (storage) disputed"
    assert line == f"- EXC-000072 billing_dispute, brand switchgrass: {expected}"


@pytest.mark.parametrize("scenario_id", sorted(SCENARIOS))
def test_every_billing_scenario_loads(scenario_id, warehouse_conn, agent_conn):
    number = load(warehouse_conn, scenario_id)

    record = load_exception(agent_conn, "billing_dispute", number)

    assert record.invoice_number and record.invoice_number in BILLING.describe_task(record)
