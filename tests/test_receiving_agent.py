"""Tests for the receiving agent and its warehouse tools, against the test database.

The warehouse is filled by the simulator with every truck short, so there are receiving
exceptions to work on. The model is a scripted fake; no real model is called.
"""

import json

import psycopg
import pytest

from dockhand.agents.receiving import TOOL_NAMES, investigate, load_exception
from dockhand.harness.loop import FinalAnswer, ToolCall, ToolResult
from dockhand.harness.tools import RunScope, ToolRegistry
from dockhand.tools.warehouse import warehouse_tools
from dockhand.warehouse import catalog
from dockhand.warehouse.simulator import WarehouseSimulator


@pytest.fixture
def busy_warehouse(warehouse_conn):
    """24 simulated hours in which every arriving truck is short."""
    WarehouseSimulator(warehouse_conn, seed=7, shortage_rate=1.0).run(24)
    return warehouse_conn


def bound_tools(agent_conn, brand_id):
    registry = ToolRegistry()
    for spec in warehouse_tools(agent_conn):
        registry.register(spec)
    scope = RunScope(threepl_id=catalog.THREEPL_ID, brand_id=brand_id)
    return {tool.name: tool for tool in registry.bind(scope)}


def received_asn(conn, brand_id=None, not_brand_id=None):
    """The number of a received ASN, optionally for (or not for) a given brand."""
    rows = conn.execute(
        "SELECT asn_number, brand_id FROM asns WHERE status = 'received' ORDER BY asn_number"
    ).fetchall()
    for asn_number, brand in rows:
        if (brand_id is None or brand == brand_id) and brand != not_brand_id:
            return asn_number, brand
    pytest.fail("The simulated warehouse has no suitable received ASN")


def test_get_asn_returns_the_promised_lines(busy_warehouse, agent_conn):
    asn_number, brand = received_asn(busy_warehouse)
    expected = busy_warehouse.execute(
        "SELECT sku, expected_qty FROM asn_lines WHERE asn_number = %s ORDER BY sku",
        (asn_number,),
    ).fetchall()

    result = json.loads(bound_tools(agent_conn, brand)["get_asn"].run({"asn_number": asn_number}))

    assert result["asn_number"] == asn_number
    assert [(line["sku"], line["expected_qty"]) for line in result["lines"]] == expected


def test_get_receipt_returns_the_counted_lines(busy_warehouse, agent_conn):
    asn_number, brand = received_asn(busy_warehouse)
    counted = busy_warehouse.execute(
        """
        SELECT l.sku, l.received_qty FROM receipt_lines l
        JOIN receipts r ON r.receipt_number = l.receipt_number
        WHERE r.asn_number = %s ORDER BY l.sku
        """,
        (asn_number,),
    ).fetchall()

    tool = bound_tools(agent_conn, brand)["get_receipt"]
    result = json.loads(tool.run({"asn_number": asn_number}))

    assert [(line["sku"], line["received_qty"]) for line in result["lines"]] == counted


def test_another_brands_asn_is_reported_as_not_found(busy_warehouse, agent_conn):
    asn_number, owner = received_asn(busy_warehouse)
    other_brand = next(b.id for b in catalog.BRANDS if b.id != owner)

    tools = bound_tools(agent_conn, other_brand)

    assert tools["get_asn"].run({"asn_number": asn_number}) == (
        f"No ASN {asn_number} was found for this brand."
    )
    assert "No receipt was found" in tools["get_receipt"].run({"asn_number": asn_number})


def test_get_brand_rules_reads_the_runs_own_brand(agent_conn):
    result = json.loads(bound_tools(agent_conn, "kettle-ridge")["get_brand_rules"].run({}))

    assert result["brand"] == "Kettle Ridge Coffee"
    assert result["shortage_tolerance_pct"] == 2.0


def test_agent_user_cannot_write(agent_conn):
    with pytest.raises(psycopg.Error):
        agent_conn.execute("UPDATE brands SET name = 'changed'")


def test_agent_user_cannot_read_customer_names(agent_conn):
    # Orders are readable column by column, except the customer's name
    agent_conn.execute("SELECT order_number, ship_to_city FROM orders")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent_conn.execute("SELECT ship_to_name FROM orders")


def test_agent_user_cannot_read_tables_it_does_not_need(agent_conn):
    # Logins and password hashes are for the sign-in desk alone
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        agent_conn.execute("SELECT * FROM accounts.users")


def test_load_exception_finds_the_oldest_open_shortage(busy_warehouse, agent_conn):
    oldest = busy_warehouse.execute(
        "SELECT exception_number FROM exceptions WHERE type = 'receiving_shortage' "
        "ORDER BY created_at, exception_number LIMIT 1"
    ).fetchone()[0]

    assert load_exception(agent_conn, None).exception_number == oldest
    with pytest.raises(LookupError):
        load_exception(agent_conn, "EXC-999999")


class ScriptedModel:
    def __init__(self, actions):
        self.actions = list(actions)
        self.tool_names: list[str] = []

    calls: list = []  # a fake uses nothing, so budgets see zero tokens and dollars

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.tool_names = [tool.name for tool in tools]
        return self.actions.pop(0)


def test_investigate_scopes_the_run_to_the_exceptions_brand(busy_warehouse, agent_conn):
    record = load_exception(agent_conn, None)
    model = ScriptedModel(
        [ToolCall("get_asn", {"asn_number": record.asn_number}), FinalAnswer("proposal")]
    )

    result = investigate(record, model, agent_conn)

    assert model.tool_names == TOOL_NAMES
    assert record.exception_number in result.conversation[0].text
    tool_result = result.conversation[2]
    assert isinstance(tool_result, ToolResult) and not tool_result.is_error
    assert json.loads(tool_result.output)["brand_id"] == record.brand_id
    assert result.answer == "proposal"


class RecordingModel:
    """Gives a final answer at once and records the system prompt it was shown."""

    calls: list = []  # a fake uses nothing, so budgets see zero tokens and dollars

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.system = system
        return FinalAnswer("proposal")


def test_investigate_gives_the_agent_its_own_brands_rules(busy_warehouse, knowledge_base):
    record = load_exception(knowledge_base.conn, None)
    model = RecordingModel()

    result = investigate(record, model, knowledge_base.conn, knowledge_base)

    brand_name = next(b.name for b in catalog.BRANDS if b.id == record.brand_id)
    assert result.knowledge, "the run should retrieve some knowledge"
    assert model.system == result.system_prompt
    assert "## Knowledge for this run" in model.system
    sources = [snippet.source for snippet in result.knowledge]
    # Only this brand's rules, plus procedures that apply to every brand
    other_brands = [b.name for b in catalog.BRANDS if b.id != record.brand_id]
    assert not any(source.startswith(name) for source in sources for name in other_brands)
    assert any(source.startswith(brand_name) for source in sources)
