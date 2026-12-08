"""Tests for the inventory agent and its tools, against the test database.

The simulator counts a shelf every hour with a high mismatch rate, so there are cycle count
exceptions to work on. The model is a scripted fake; no real model is called.
"""

import pytest

from dockhand.agents import inventory, receiving
from dockhand.agents.common import all_tools, run_exception_agent
from dockhand.harness.loop import FinalAnswer, ToolCall, ToolResult
from dockhand.harness.tools import RunScope
from dockhand.warehouse import catalog
from dockhand.warehouse.simulator import WarehouseSimulator


@pytest.fixture
def counted_warehouse(warehouse_conn):
    """48 simulated hours with a count every hour, half of them mismatches."""
    WarehouseSimulator(warehouse_conn, seed=7, count_rate=1.0, count_mismatch_rate=0.5).run(48)
    return warehouse_conn


def tools_for(agent_conn, brand_id):
    scope = RunScope(threepl_id=catalog.THREEPL_ID, brand_id=brand_id)
    return {t.name: t for t in all_tools(agent_conn).bind(scope, inventory.TOOL_NAMES)}


def a_short_count(conn):
    """A count that came up short: (count number, brand, sku)."""
    return conn.execute(
        "SELECT count_number, brand_id, sku FROM cycle_counts "
        "WHERE counted_qty < expected_qty ORDER BY count_number LIMIT 1"
    ).fetchone()


class ScriptedModel:
    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def test_count_history_includes_the_count_with_its_difference(counted_warehouse, agent_conn):
    count_number, brand_id, sku = a_short_count(counted_warehouse)

    output = tools_for(agent_conn, brand_id)["get_count_history"].run({"sku": sku})

    assert f'"count_number": "{count_number}"' in output
    assert '"difference": -' in output


def test_another_brands_count_history_reads_as_not_found(counted_warehouse, agent_conn):
    _, brand_id, sku = a_short_count(counted_warehouse)
    other = next(b.id for b in catalog.BRANDS if b.id != brand_id)

    output = tools_for(agent_conn, other)["get_count_history"].run({"sku": sku})

    assert "No cycle counts" in output
    assert sku in output


def test_another_brands_sku_reads_as_not_found(agent_conn):
    tools = tools_for(agent_conn, "kettle-ridge")

    assert tools["get_inventory"].run({"sku": "SWG-TENT-2P"}) == (
        "No SKU SWG-TENT-2P was found for this brand."
    )
    assert "No cycle counts" in tools["get_count_history"].run({"sku": "SWG-TENT-2P"})


def test_get_inventory_shows_the_system_record_and_unit_cost(agent_conn):
    output = tools_for(agent_conn, "kettle-ridge")["get_inventory"].run({"sku": "KRC-DECAF-12"})

    assert '"unit_cost_cents": 720' in output
    assert '"location": "A-01-02"' in output


def test_a_badly_formed_sku_is_refused_before_any_query(agent_conn):
    tool = tools_for(agent_conn, "kettle-ridge")["get_count_history"]

    with pytest.raises(Exception, match="not in the expected format"):
        tool.run({"sku": "KRC;DROP"})


def test_the_task_names_the_sku_shelf_and_numbers(counted_warehouse, agent_conn):
    record = inventory.load_exception(agent_conn, None)
    (line,) = record.details

    task = inventory.describe_task(record)

    assert line["sku"] in task and line["location"] in task
    assert f"expected {line['expected_qty']} and {line['counted_qty']} were counted" in task


def test_load_exception_finds_the_oldest_open_count_exception(counted_warehouse, agent_conn):
    oldest = counted_warehouse.execute(
        "SELECT exception_number FROM exceptions WHERE type = 'cycle_count_discrepancy' "
        "ORDER BY created_at, exception_number LIMIT 1"
    ).fetchone()[0]

    record = inventory.load_exception(agent_conn, None)

    assert record.exception_number == oldest
    assert record.count_number is not None
    assert len(record.details) == 1


def test_investigate_runs_on_a_real_count_exception(counted_warehouse, agent_conn, ledger):
    record = inventory.load_exception(agent_conn, None)
    model = ScriptedModel(
        [
            ToolCall("get_count_history", {"sku": record.details[0]["sku"]}),
            FinalAnswer("Recount first.", {"action": "recount"}),
        ]
    )

    result = inventory.investigate(record, model, agent_conn, ledger=ledger)

    assert result.status == "completed"
    assert result.findings == {"action": "recount"}
    count_result = result.conversation[2]
    assert isinstance(count_result, ToolResult) and not count_result.is_error
    # The task names the count, and the tools are the inventory agent's own
    assert record.count_number in result.conversation[0].text
    agents = ledger.conn.execute("SELECT agent FROM dockhand.agent_runs").fetchall()
    assert agents == [("inventory",)]


def test_an_agent_refuses_another_agents_exception(counted_warehouse, agent_conn):
    record = inventory.load_exception(agent_conn, None)

    with pytest.raises(ValueError, match="does not handle cycle_count_discrepancy"):
        run_exception_agent(receiving.RECEIVING, record, ScriptedModel([]), agent_conn)


def test_the_receiving_agent_cannot_call_inventory_tools(counted_warehouse, agent_conn):
    WarehouseSimulator(counted_warehouse, seed=3, shortage_rate=1.0).run(24)
    record = receiving.load_exception(agent_conn, None)
    model = ScriptedModel(
        [ToolCall("get_count_history", {"sku": "KRC-DECAF-12"}), FinalAnswer("done")]
    )

    result = receiving.investigate(record, model, agent_conn)

    refused = result.conversation[2]
    assert refused.is_error
    assert "No tool named 'get_count_history'" in refused.output
