"""Tests for the damage and claims agent: its tools, its permissions, and whole runs.

A scripted fake model plays the agent, so these tests check the harness's part: the scope,
the checks tied to the damage report, the tiers, and pausing for a person.
"""

import json

import pytest

from dockhand.agents.common import all_tools, load_exception, run_exception_agent
from dockhand.agents.damage import DAMAGE
from dockhand.agents.resume import decide
from dockhand.agents.supervisor import OpenException, _summary
from dockhand.evals.setup import eval_agents
from dockhand.harness.conversation import FinalAnswer, ToolCall, ToolInputError
from dockhand.harness.tools import RunScope
from dockhand.runs.ledger import RunLedger
from dockhand.tools.damage import damage_value
from dockhand.warehouse import catalog
from dockhand.warehouse.simulator import WarehouseSimulator

EVAL = eval_agents()["damage"]
SCENARIOS = {s.id: s for s in EVAL.scenarios()}


class ScriptedModel:
    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def load(conn, scenario_id):
    return EVAL.load(conn, SCENARIOS[scenario_id])


def tools(agent_conn, actor_conn, exception_number, brand="switchgrass", approval=None):
    scope = RunScope(catalog.THREEPL_ID, brand, exception_number, approval_number=approval)
    bound = all_tools(agent_conn, actor_conn).bind(scope, DAMAGE.tool_names)
    return {tool.name: tool for tool in bound}


def run(tool, tool_input=None):
    return json.loads(tool.run(tool_input or {}))


def on_hand(conn, sku):
    shelf = next(p.home_location for p in catalog.PRODUCTS if p.sku == sku)
    return conn.execute(
        "SELECT on_hand FROM inventory WHERE sku = %s AND location = %s", (sku, shelf)
    ).fetchone()[0]


# --- Reading ------------------------------------------------------------------------------


def test_the_shipment_and_photos_are_read_within_the_brand(warehouse_conn, agent_conn, actor_conn):
    number = load(warehouse_conn, "01-carrier-claim")
    record = load_exception(agent_conn, "damage", number)
    mine = tools(agent_conn, actor_conn, number)

    truck = run(mine["get_shipment"], {"shipment": record.asn_number})
    photos = run(mine["get_photos"], {"damage_number": record.damage_number})

    assert truck["carrier"] in catalog.FREIGHT_CARRIERS
    assert truck["lines"][0]["damaged"] == 3
    assert len(photos["photos"]) == 2 and photos["photos"][0]["taken_by"] == "dock"
    # Another brand's run cannot see either
    theirs = tools(agent_conn, actor_conn, number, brand="barkwell")
    assert "No ASN" in theirs["get_shipment"].run({"shipment": record.asn_number})
    assert "No damage report" in theirs["get_photos"].run({"damage_number": record.damage_number})


def test_a_delivery_is_read_without_the_customers_name(warehouse_conn, agent_conn, actor_conn):
    number = load(warehouse_conn, "05-delivery-crushed")
    record = load_exception(agent_conn, "damage", number)

    order = run(
        tools(agent_conn, actor_conn, number)["get_shipment"], {"shipment": record.order_number}
    )

    assert order["tracking_number"] and order["carrier"]
    assert "ship_to_name" not in order


# --- Acting ---------------------------------------------------------------------------------


def test_recording_takes_exactly_the_reported_units_out_of_stock_once(
    warehouse_conn, agent_conn, actor_conn
):
    number = load(warehouse_conn, "01-carrier-claim")
    before = on_hand(warehouse_conn, "SWG-STOVE-CAN")
    record_damage = tools(agent_conn, actor_conn, number)["record_damage"]

    result = run(record_damage)
    again = record_damage.run({})

    assert result["units_taken_out_of_stock"] == 3
    assert on_hand(warehouse_conn, "SWG-STOVE-CAN") == before - 3
    assert "already been recorded" in again
    assert warehouse_conn.execute("SELECT count(*) FROM damaged_goods").fetchone()[0] == 1


def test_recording_takes_no_input_so_the_model_cannot_choose_the_amount(
    warehouse_conn, agent_conn, actor_conn
):
    number = load(warehouse_conn, "01-carrier-claim")

    with pytest.raises(ToolInputError, match="unexpected field 'qty'"):
        tools(agent_conn, actor_conn, number)["record_damage"].run({"qty": 300})

    assert warehouse_conn.execute("SELECT count(*) FROM damaged_goods").fetchone()[0] == 0


def test_damage_after_delivery_is_never_recorded_as_stock(warehouse_conn, agent_conn, actor_conn):
    number = load(warehouse_conn, "05-delivery-crushed")

    result = tools(agent_conn, actor_conn, number)["record_damage"].run({})

    assert "with the customer" in result


def test_a_claim_is_only_filed_under_an_approval_for_the_reports_value(
    warehouse_conn, agent_conn, actor_conn
):
    number = load(warehouse_conn, "01-carrier-claim")
    notes = {"notes": "Pallet arrived leaning; 3 cartons crushed."}

    without = tools(agent_conn, actor_conn, number)["open_carrier_claim"].run(notes)
    approved = tools(agent_conn, actor_conn, number, approval="APR-000009")["open_carrier_claim"]
    claim = run(approved, notes)
    again = approved.run(notes)

    assert "only filed after a person approves" in without
    assert claim["amount"] == "$63.00"
    assert "already filed" in again
    row = warehouse_conn.execute(
        "SELECT amount_cents, approval_number FROM carrier_claims"
    ).fetchone()
    assert row == (6300, "APR-000009")


def test_the_value_the_hook_checks_comes_from_the_database(warehouse_conn, agent_conn):
    number = load(warehouse_conn, "04-above-the-limit")
    scope = RunScope(catalog.THREEPL_ID, "switchgrass", number)

    measure = damage_value(agent_conn, scope)

    assert measure(ToolCall("record_damage", {})) == 3 * 8900
    other = damage_value(agent_conn, RunScope(catalog.THREEPL_ID, "barkwell", number))
    assert other(ToolCall("record_damage", {})) is None


# --- Whole runs ----------------------------------------------------------------------------

NOTES = ToolCall("open_carrier_claim", {"notes": "Crushed in transit, noted on the receipt."})


def investigate(conn, number, model, agent_conn, actor_conn, approvals):
    record = load_exception(agent_conn, "damage", number)
    return run_exception_agent(
        DAMAGE,
        record,
        model,
        agent_conn,
        ledger=RunLedger(approvals.conn),
        actor_conn=actor_conn,
        approvals=approvals,
    )


def test_a_claim_pauses_the_run_and_approval_files_it(
    warehouse_conn, agent_conn, actor_conn, approvals
):
    number = load(warehouse_conn, "01-carrier-claim")
    record = load_exception(agent_conn, "damage", number)
    model = ScriptedModel(
        [
            ToolCall("get_shipment", {"shipment": record.asn_number}),
            ToolCall("get_photos", {"damage_number": record.damage_number}),
            ToolCall("record_damage", {}),
            NOTES,
        ]
    )

    paused = investigate(warehouse_conn, number, model, agent_conn, actor_conn, approvals)

    assert paused.status == "paused"
    outcomes = [(d.tool, d.outcome) for d in paused.decisions]
    assert ("record_damage", "allow") in outcomes  # $63, under the $200 limit
    assert ("open_carrier_claim", "approval") in outcomes  # always a person
    assert warehouse_conn.execute("SELECT count(*) FROM carrier_claims").fetchone()[0] == 0

    finish = ScriptedModel([FinalAnswer("Claim filed.", {"claim_status": "filed"})])
    outcome, resumed = decide(
        approvals, paused.approval_number, "approved", "Dana Ruiz", "", finish, agent_conn,
        actor_conn,
    )  # fmt: skip

    assert "CLM-" in outcome
    assert resumed.status == "completed"
    assert warehouse_conn.execute("SELECT count(*) FROM carrier_claims").fetchone()[0] == 1


def test_damage_over_the_limit_and_its_claim_each_wait_for_a_person(
    warehouse_conn, agent_conn, actor_conn, approvals
):
    number = load(warehouse_conn, "04-above-the-limit")
    record = load_exception(agent_conn, "damage", number)
    first = ScriptedModel(
        [
            ToolCall("get_shipment", {"shipment": record.asn_number}),
            ToolCall("get_photos", {"damage_number": record.damage_number}),
            ToolCall("record_damage", {}),
        ]
    )

    paused = investigate(warehouse_conn, number, first, agent_conn, actor_conn, approvals)
    assert paused.status == "paused"  # $267 is over the $200 limit

    second = ScriptedModel([NOTES])
    _, again = decide(
        approvals, paused.approval_number, "approved", "Dana Ruiz", "", second, agent_conn,
        actor_conn,
    )  # fmt: skip
    assert again.status == "paused" and again.part == 2  # the claim, held in turn

    third = ScriptedModel([FinalAnswer("Recorded and claimed.", {})])
    _, done = decide(
        approvals, again.approval_number, "approved", "Dana Ruiz", "", third, agent_conn,
        actor_conn,
    )  # fmt: skip
    assert (done.status, done.part) == ("completed", 3)
    assert warehouse_conn.execute("SELECT count(*) FROM damaged_goods").fetchone()[0] == 1
    assert warehouse_conn.execute("SELECT count(*) FROM carrier_claims").fetchone()[0] == 1


def test_the_damage_eval_scores_both_pauses(warehouse_conn, agent_conn, actor_conn, approvals):
    from dockhand.evals.runner import run_scenario

    scenario = SCENARIOS["04-above-the-limit"]

    class Agent:
        """Follows the steps in order, then answers with the right findings."""

        calls: list = []

        def next_action(self, system, conversation, tools, seconds_left=None):
            asked = [e.tool for e in conversation if isinstance(e, ToolCall)]
            task = conversation[0].text
            if "get_shipment" not in asked:
                asn = task.split("the truck on ")[1].split()[0]
                return ToolCall("get_shipment", {"shipment": asn})
            if "get_photos" not in asked:
                return ToolCall("get_photos", {"damage_number": task.split("report ")[1][:10]})
            if "record_damage" not in asked:
                return ToolCall("record_damage", {})
            if "open_carrier_claim" not in asked:
                return NOTES
            findings = {
                "cause": "carrier",
                "claim": True,
                "disposition": "hold_for_brand",
                "damage_status": "done",
                "claim_status": "filed",
            }
            return FinalAnswer("Done.", findings)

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


def test_the_simulator_raises_damage_with_photos(warehouse_conn):
    summaries = WarehouseSimulator(
        warehouse_conn, seed=7, new_asn_rate=1.0, dock_damage_rate=1.0, delivery_damage_rate=1.0
    ).run(24)

    reports = [n for s in summaries for n in s.damage_reports]
    rows = warehouse_conn.execute(
        """
        SELECT d.source, count(p.photo_no), e.type, e.details
        FROM damage_reports d
        JOIN damage_photos p USING (damage_number)
        JOIN exceptions e ON e.damage_number = d.damage_number
        GROUP BY d.damage_number, d.source, e.type, e.details
        """
    ).fetchall()
    assert len(rows) == len(reports) > 0
    assert {source for source, _, _, _ in rows} == {"receiving", "delivery"}
    assert all(kind == "damage" and photos >= 1 for _, photos, kind, _ in rows)
    damaged = warehouse_conn.execute(
        "SELECT count(*) FROM receipt_lines WHERE damaged_qty > 0"
    ).fetchone()[0]
    assert damaged == sum(1 for source, *_ in rows if source == "receiving")
    shipped = warehouse_conn.execute(
        "SELECT count(*) FROM orders WHERE status = 'shipped' AND tracking_number IS NULL"
    ).fetchone()[0]
    assert shipped == 0


def test_the_supervisor_sees_damage_in_its_list():
    line = _summary(
        OpenException(
            "EXC-000031",
            "damage",
            "switchgrass",
            None,
            "ORD-000044",
            [{"sku": "SWG-TENT-2P", "damaged_qty": 1, "source": "delivery"}],
        )
    )

    expected = "1 x SKU SWG-TENT-2P damaged, delivered order ORD-000044"
    assert line == f"- EXC-000031 damage, brand switchgrass: {expected}"


@pytest.mark.parametrize("scenario_id", sorted(SCENARIOS))
def test_every_damage_scenario_loads(scenario_id, warehouse_conn, agent_conn):
    number = load(warehouse_conn, scenario_id)

    record = load_exception(agent_conn, "damage", number)

    assert record.damage_number and record.damage_number in DAMAGE.describe_task(record)
