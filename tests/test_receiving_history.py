"""Tests for get_history, the receiving agent's memory across sessions, against the test
database.

The warehouse is set up with the receiving evals' own loader: one open shortage plus the
brand's earlier shortages, each a resolved exception on its own truck. No model is called.
"""

import json
from datetime import timedelta

from dockhand.agents.checks import receiving_check
from dockhand.agents.common import ExceptionRecord
from dockhand.evals.receiving import add_shortage, load
from dockhand.evals.scenarios import Scenario
from dockhand.evals.setup import START_TIME
from dockhand.harness.conversation import FinalAnswer, ToolResult
from dockhand.harness.tools import RunScope, ToolRegistry
from dockhand.tools.warehouse import warehouse_tools
from dockhand.warehouse import catalog

BRAND = "kettle-ridge"
SUPPLIER = "Blue Mesa Green Coffee Importers"  # Kettle Ridge's first supplier
OTHER_SUPPLIER = "Harlow Packaging Supply"


def shortage(days_ago, sku="KRC-DECAF-12", expected=60, received=55, **extra):
    return {"days_ago": days_ago, "sku": sku, "expected": expected, "received": received, **extra}


def set_up(conn, history):
    """Today's 3-bag shortage of decaf, with the given earlier shortages. Returns its number."""
    scenario = Scenario(
        id="test",
        title="test",
        tests="test",
        brand=BRAND,
        fault=None,
        situation={
            "lines": [{"sku": "KRC-DECAF-12", "expected": 60, "received": 57}],
            "history": history,
        },
        expect={},
    )
    return load(conn, scenario)


def history(agent_conn, exception_number, brand_id=BRAND):
    registry = ToolRegistry()
    for spec in warehouse_tools(agent_conn):
        registry.register(spec)
    scope = RunScope(
        threepl_id=catalog.THREEPL_ID, brand_id=brand_id, exception_number=exception_number
    )
    (tool,) = [tool for tool in registry.bind(scope) if tool.name == "get_history"]
    output = tool.run({})
    try:
        return json.loads(output)
    except ValueError:
        return output


def test_earlier_shortages_from_the_same_supplier_are_counted(warehouse_conn, agent_conn):
    number = set_up(
        warehouse_conn, [shortage(20), shortage(45, sku="KRC-HOUSE-12", expected=48, received=45)]
    )

    result = history(agent_conn, number)

    assert result["supplier"] == SUPPLIER
    assert result["earlier_shortages"] == 2
    assert result["earlier_shortages_on_these_skus"] == 1  # only the decaf one
    newest, older = result["most_recent"]
    assert newest["short"] == [{"sku": "KRC-DECAF-12", "units_short": 5}]
    assert older["short"] == [{"sku": "KRC-HOUSE-12", "units_short": 3}]
    assert newest["date"] > older["date"]


def test_another_supplier_and_older_than_90_days_do_not_count(warehouse_conn, agent_conn):
    number = set_up(
        warehouse_conn,
        [
            shortage(10, supplier=OTHER_SUPPLIER),
            shortage(30, supplier=OTHER_SUPPLIER),
            shortage(120),
        ],
    )

    result = history(agent_conn, number)

    assert result["earlier_shortages"] == 0
    assert result["most_recent"] == []


def test_later_shortages_do_not_count(warehouse_conn, agent_conn):
    number = set_up(warehouse_conn, [shortage(20)])
    add_shortage(
        warehouse_conn,
        BRAND,
        SUPPLIER,
        [shortage(1)],
        START_TIME + timedelta(days=3),
    )

    assert history(agent_conn, number)["earlier_shortages"] == 1


def test_lists_five_but_counts_all(warehouse_conn, agent_conn):
    number = set_up(warehouse_conn, [shortage(days) for days in (5, 10, 15, 20, 25, 30, 35)])

    result = history(agent_conn, number)

    assert result["earlier_shortages"] == 7
    assert len(result["most_recent"]) == 5


def test_another_brands_shortages_never_count(warehouse_conn, agent_conn):
    """Even from a supplier with the same name, another brand's history stays behind its wall."""
    number = set_up(warehouse_conn, [])
    add_shortage(
        warehouse_conn,
        "switchgrass",
        SUPPLIER,
        [shortage(1, sku="SWG-TENT-2P", expected=10, received=8)],
        START_TIME - timedelta(days=5),
        status="resolved",
    )

    assert history(agent_conn, number)["earlier_shortages"] == 0


def test_another_brands_exception_has_no_history(warehouse_conn, agent_conn):
    number = set_up(warehouse_conn, [shortage(20)])

    result = history(agent_conn, number, brand_id="switchgrass")

    assert result == "No history: this exception's ASN was not found for this brand."


def test_a_run_without_an_exception_has_no_history(warehouse_conn, agent_conn):
    set_up(warehouse_conn, [shortage(20)])

    result = history(agent_conn, None)

    assert result.startswith("This run is not about one brand's receiving exception")


# --- The answer check's history count (self-verification) ---------------------------------

RECORD = ExceptionRecord(
    exception_number="EXC-000003",
    type="receiving_shortage",
    threepl_id=catalog.THREEPL_ID,
    brand_id=BRAND,
    asn_number="ASN-000003",
    receipt_number="RCV-000003",
    count_number=None,
    order_number=None,
    damage_number=None,
    invoice_number=None,
    details=[{"sku": "KRC-DECAF-12", "expected_qty": 60, "received_qty": 57, "short_qty": 3}],
)
READ_HISTORY = ToolResult("get_history", json.dumps({"earlier_shortages": 2}))


def answer(**findings):
    short = [{"sku": "KRC-DECAF-12", "expected": 60, "received": 57, "units_short": 3}]
    return FinalAnswer("text", findings={"short_skus": short, "unchecked": [], **findings})


def test_check_passes_the_count_the_history_showed():
    assert receiving_check(RECORD, answer(earlier_shortages=2), [READ_HISTORY]) == []


def test_check_flags_a_count_the_history_did_not_show():
    problems = receiving_check(RECORD, answer(earlier_shortages=1), [READ_HISTORY])

    assert problems == ['"earlier_shortages" is 1, but the history shows 2']


def test_check_skips_the_count_when_the_history_was_not_read():
    unread = answer(earlier_shortages=None, unchecked=["history"])

    assert receiving_check(RECORD, unread, [ToolResult("get_history", "down", True)]) == []
    no_history = ToolResult("get_history", '"No history: this exception\'s ASN was not found"')
    assert receiving_check(RECORD, answer(earlier_shortages=None), [no_history]) == []
