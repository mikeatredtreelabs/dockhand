"""Tests for the fulfillment agent and its tools, against the test database.

The simulator is run with a high short-pick rate, so there are short pick exceptions to
work on. The model is a scripted fake; no real model is called.
"""

import json

import pytest

from dockhand.agents import fulfillment, inventory
from dockhand.agents.common import all_tools, run_exception_agent
from dockhand.harness.loop import FinalAnswer, ToolCall, ToolResult
from dockhand.harness.tools import RunScope
from dockhand.warehouse import catalog
from dockhand.warehouse.simulator import WarehouseSimulator


@pytest.fixture
def picked_warehouse(warehouse_conn):
    """24 simulated hours where a third of the orders the picker tries come up short."""
    WarehouseSimulator(warehouse_conn, seed=7, short_pick_rate=0.3).run(24)
    return warehouse_conn


def tools_for(agent_conn, brand_id):
    scope = RunScope(threepl_id=catalog.THREEPL_ID, brand_id=brand_id)
    return {t.name: t for t in all_tools(agent_conn).bind(scope, fulfillment.TOOL_NAMES)}


def a_short_pick(conn):
    """The first short pick: (order number, brand, details line)."""
    order_number, brand_id, details = conn.execute(
        "SELECT order_number, brand_id, details FROM exceptions WHERE type = 'short_pick' "
        "ORDER BY exception_number LIMIT 1"
    ).fetchone()
    return order_number, brand_id, details[0]


class ScriptedModel:
    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def test_get_order_shows_the_lines_deadline_and_picker_report(picked_warehouse, agent_conn):
    order_number, brand_id, line = a_short_pick(picked_warehouse)

    output = tools_for(agent_conn, brand_id)["get_order"].run({"order_number": order_number})

    assert '"status": "held"' in output
    assert '"ship_by"' in output
    assert f'"found": {line["found_qty"]}' in output
    assert f'"location": "{line["location"]}"' in output


def test_get_order_never_shows_the_customer_name(picked_warehouse, agent_conn):
    order_number, brand_id, _ = a_short_pick(picked_warehouse)
    name = picked_warehouse.execute(
        "SELECT ship_to_name FROM orders WHERE order_number = %s", (order_number,)
    ).fetchone()[0]

    output = tools_for(agent_conn, brand_id)["get_order"].run({"order_number": order_number})

    assert name not in output


def test_another_brands_order_reads_as_not_found(picked_warehouse, agent_conn):
    order_number, brand_id, _ = a_short_pick(picked_warehouse)
    other = next(b.id for b in catalog.BRANDS if b.id != brand_id)

    output = tools_for(agent_conn, other)["get_order"].run({"order_number": order_number})

    assert output == f"No order {order_number} was found for this brand."


def test_find_alternate_stock_shows_the_reserve_shelf_and_trucks(agent_conn, warehouse_conn):
    WarehouseSimulator(warehouse_conn, seed=3, new_asn_rate=1.0).run(1)  # a truck is coming
    tools = tools_for(agent_conn, None)
    incoming_sku = warehouse_conn.execute(
        "SELECT l.sku FROM asn_lines l JOIN asns a USING (asn_number) "
        "WHERE a.status = 'in_transit' ORDER BY l.sku LIMIT 1"
    ).fetchone()[0]

    decaf = tools["find_alternate_stock"].run({"sku": "KRC-DECAF-12"})
    incoming = tools["find_alternate_stock"].run({"sku": incoming_sku})

    assert json.loads(decaf)["shelves"] == [
        {"location": "A-01-02", "system_on_hand": 240, "home_shelf": True},
        {"location": "R-01-02", "system_on_hand": 24, "home_shelf": False},
    ]
    assert json.loads(incoming)["incoming"][0]["asn_number"] == "ASN-000001"


def test_another_brands_sku_reads_as_not_found(agent_conn):
    tools = tools_for(agent_conn, "kettle-ridge")

    assert tools["find_alternate_stock"].run({"sku": "SWG-TENT-2P"}) == (
        "No SKU SWG-TENT-2P was found for this brand."
    )


def test_a_badly_formed_order_number_is_refused_before_any_query(agent_conn):
    tool = tools_for(agent_conn, "kettle-ridge")["get_order"]

    with pytest.raises(Exception, match="not in the expected format"):
        tool.run({"order_number": "ORD-1;DROP"})


def test_the_task_names_the_order_sku_shelf_and_numbers(picked_warehouse, agent_conn):
    record = fulfillment.load_exception(agent_conn, None)
    (line,) = record.details

    task = fulfillment.describe_task(record)

    assert record.order_number in task and line["sku"] in task and line["location"] in task
    assert f"needs {line['ordered_qty']} of SKU" in task
    assert f"found {line['found_qty']}" in task


def test_investigate_runs_on_a_real_short_pick(picked_warehouse, agent_conn, ledger):
    record = fulfillment.load_exception(agent_conn, None)
    model = ScriptedModel(
        [
            ToolCall("get_order", {"order_number": record.order_number}),
            FinalAnswer("Hold the order.", {"action": "hold"}),
        ]
    )

    result = fulfillment.investigate(record, model, agent_conn, ledger=ledger)

    assert result.status == "completed"
    assert result.findings == {"action": "hold"}
    order_result = result.conversation[2]
    assert isinstance(order_result, ToolResult) and not order_result.is_error
    agents = ledger.conn.execute("SELECT agent FROM dockhand.agent_runs").fetchall()
    assert agents == [("fulfillment",)]


def test_another_agent_refuses_a_short_pick(picked_warehouse, agent_conn):
    record = fulfillment.load_exception(agent_conn, None)

    with pytest.raises(ValueError, match="does not handle short_pick"):
        run_exception_agent(inventory.INVENTORY, record, ScriptedModel([]), agent_conn)
