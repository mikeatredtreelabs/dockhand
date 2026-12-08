"""Tests for the inventory agent's acting tools, the approval queue and recounts (component 7).

Uses the test database and a scripted fake model. The tools write as the dockhand_actor
user and approvals are saved as the dockhand_recorder user, as in a real run, so these
tests also check what each user can and cannot do.
"""

import psycopg
import pytest

from dockhand.agents.common import all_tools
from dockhand.agents.inventory import investigate, load_exception
from dockhand.approvals.store import ApprovalError, approve, load_settings, reject
from dockhand.evals.setup import eval_agents
from dockhand.harness.loop import FinalAnswer, ToolCall
from dockhand.harness.permissions import load_policy
from dockhand.harness.tools import RunScope
from dockhand.tools.actions import adjustment_value
from dockhand.warehouse import catalog
from dockhand.warehouse.simulator import WarehouseSimulator

INVENTORY = eval_agents()["inventory"]
SCENARIOS = {s.id: s for s in INVENTORY.scenarios()}


class ScriptedModel:
    calls: list = []  # the loop reads the model's call records for the budget

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def load(warehouse_conn, agent_conn, scenario_id):
    exception_number = INVENTORY.load(warehouse_conn, SCENARIOS[scenario_id])
    return load_exception(agent_conn, exception_number)


def adjust(sku, location, change, reason="cycle_count"):
    return ToolCall(
        "create_adjustment",
        {"sku": sku, "location": location, "change": change, "reason_code": reason},
    )


def run(record, actions, agent_conn, actor_conn, approvals):
    model = ScriptedModel([*actions, FinalAnswer("done", {"action": "adjust"})])
    result = investigate(record, model, agent_conn, actor_conn=actor_conn, approvals=approvals)
    told = [entry for entry in model.seen[-1] if hasattr(entry, "output")]
    return result, told


def on_hand(conn, sku, location):
    return conn.execute(
        "SELECT on_hand FROM inventory WHERE sku = %s AND location = %s", (sku, location)
    ).fetchone()[0]


# --- Within the limit: the agent acts ---------------------------------------------------


def test_a_small_adjustment_runs_and_is_logged(warehouse_conn, agent_conn, actor_conn, approvals):
    record = load(warehouse_conn, agent_conn, "01-small-difference")  # 1 bag, $7.20

    result, told = run(
        record, [adjust("KRC-DECAF-12", "A-01-02", -1)], agent_conn, actor_conn, approvals
    )

    (decision,) = result.decisions
    assert (decision.outcome, decision.value_cents, decision.tool_failed) == ("allow", 720, False)
    assert '"on_hand_after": 239' in told[0].output
    assert on_hand(warehouse_conn, "KRC-DECAF-12", "A-01-02") == 239
    row = warehouse_conn.execute(
        "SELECT change_qty, reason_code, exception_number, approval_number FROM adjustments"
    ).fetchone()
    assert row == (-1, "cycle_count", record.exception_number, None)


def test_a_recount_request_is_filed_once(warehouse_conn, agent_conn, actor_conn, approvals):
    record = load(warehouse_conn, agent_conn, "02-recount-required")
    recount = ToolCall("request_recount", {"sku": "KRC-HOUSE-12", "location": "A-01-01"})

    result, told = run(record, [recount, recount], agent_conn, actor_conn, approvals)

    assert [d.outcome for d in result.decisions] == ["allow", "allow"]
    assert "RCT-000001" in told[0].output and "already requested" in told[1].output
    rows = warehouse_conn.execute(
        "SELECT request_number, status, exception_number FROM recount_requests"
    ).fetchall()
    assert rows == [("RCT-000001", "open", record.exception_number)]


def test_the_simulator_carries_out_a_recount(warehouse_conn, agent_conn, actor_conn, approvals):
    record = load(warehouse_conn, agent_conn, "02-recount-required")  # 120 expected, 109
    recount = ToolCall("request_recount", {"sku": "KRC-HOUSE-12", "location": "A-01-01"})
    run(record, [recount], agent_conn, actor_conn, approvals)

    summary = WarehouseSimulator(warehouse_conn, seed=1, recount_miscount_rate=0.0).step()

    (count_number,) = summary.recounts_done
    count = warehouse_conn.execute(
        "SELECT expected_qty, counted_qty, note FROM cycle_counts WHERE count_number = %s",
        (count_number,),
    ).fetchone()
    assert count == (120, 109, "Recount for RCT-000001.")
    status = warehouse_conn.execute("SELECT status, count_number FROM recount_requests").fetchone()
    assert status == ("done", count_number)


# --- Over the limit: held for a person ------------------------------------------------------


def test_a_large_adjustment_is_held_and_saved(warehouse_conn, agent_conn, actor_conn, approvals):
    record = load(warehouse_conn, agent_conn, "05-operations-manager")  # 12 tents, $1,068
    call = adjust("SWG-TENT-2P", "B-01-01", -12, "recount_confirmed")

    result, told = run(record, [call], agent_conn, actor_conn, approvals)

    assert [d.outcome for d in result.decisions] == ["approval"]
    assert result.decisions[0].value_cents == 106_800
    assert not told[0].is_error
    assert told[0].output.startswith("Held for a person's approval as APR-000001")
    (request,) = approvals.list_requests()
    assert (request.status, request.subject, request.value_cents) == (
        "pending",
        record.exception_number,
        106_800,
    )
    assert request.tool_input == call.input
    assert "$1,068.00 is over this 3PL's auto_adjust_limit of $200.00." in request.reason
    assert on_hand(warehouse_conn, "SWG-TENT-2P", "B-01-01") == 40  # nothing changed


def test_without_an_approval_queue_every_action_waits_for_a_person(
    warehouse_conn, agent_conn, actor_conn
):
    record = load(warehouse_conn, agent_conn, "01-small-difference")

    result, told = run(
        record, [adjust("KRC-DECAF-12", "A-01-02", -1)], agent_conn, actor_conn, None
    )

    assert result.decisions[0].outcome == "approval"
    assert "not switched this action on" in told[0].output
    assert on_hand(warehouse_conn, "KRC-DECAF-12", "A-01-02") == 240


# --- Approving and rejecting ----------------------------------------------------------------


@pytest.fixture
def held(warehouse_conn, agent_conn, actor_conn, approvals):
    """A $1,068 adjustment held for approval, and a way to build tools for approving."""
    record = load(warehouse_conn, agent_conn, "05-operations-manager")
    run(
        record,
        [adjust("SWG-TENT-2P", "B-01-01", -12, "recount_confirmed")],
        agent_conn,
        actor_conn,
        approvals,
    )

    def tool_for(name, scope):
        (tool,) = all_tools(agent_conn, actor_conn).bind(scope, [name])
        return tool

    return tool_for


def test_approving_runs_exactly_the_recorded_call(warehouse_conn, approvals, held):
    result = approve(approvals, "APR-000001", "Dana Ruiz", "Recount ok", load_policy(), held)

    assert '"on_hand_after": 28' in result
    assert on_hand(warehouse_conn, "SWG-TENT-2P", "B-01-01") == 28
    approval = warehouse_conn.execute("SELECT approval_number FROM adjustments").fetchone()
    assert approval == ("APR-000001",)
    request = approvals.get("APR-000001")
    assert (request.status, request.decided_by, request.result) == ("approved", "Dana Ruiz", result)


def test_a_request_is_decided_once(approvals, held):
    approve(approvals, "APR-000001", "Dana Ruiz", "", load_policy(), held)

    with pytest.raises(ApprovalError, match="already approved"):
        approve(approvals, "APR-000001", "Sam Lee", "", load_policy(), held)
    with pytest.raises(ApprovalError, match="already approved"):
        reject(approvals, "APR-000001", "Sam Lee", "")


def test_rejecting_runs_nothing(warehouse_conn, approvals, held):
    reject(approvals, "APR-000001", "Dana Ruiz", "Found them in B-01-02")

    assert on_hand(warehouse_conn, "SWG-TENT-2P", "B-01-01") == 40
    assert approvals.get("APR-000001").status == "rejected"


def test_an_approval_overtaken_by_a_newer_count_changes_nothing(warehouse_conn, approvals, held):
    # Hours later, someone counts the shelf again and it matches the system
    warehouse_conn.execute(
        """
        INSERT INTO cycle_counts (threepl_id, brand_id, sku, location, expected_qty,
                                  counted_qty, counted_at)
        VALUES ('red-clay', 'switchgrass', 'SWG-TENT-2P', 'B-01-01', 40, 40, now())
        """
    )
    warehouse_conn.commit()

    result = approve(approvals, "APR-000001", "Dana Ruiz", "", load_policy(), held)

    assert result.startswith("Refused: the latest count of this shelf")
    assert on_hand(warehouse_conn, "SWG-TENT-2P", "B-01-01") == 40
    assert approvals.get("APR-000001").result == result


def test_an_approval_cannot_run_a_tool_the_policy_now_forbids(approvals, held):
    policy = load_policy()
    policy.rules.pop("create_adjustment")

    with pytest.raises(ApprovalError, match="no longer lets agents use"):
        approve(approvals, "APR-000001", "Dana Ruiz", "", policy, held)
    assert approvals.get("APR-000001").status == "pending"


# --- The adjustment is tied to the exception ------------------------------------------------


@pytest.fixture
def adjust_tool(warehouse_conn, agent_conn, actor_conn):
    record = load(warehouse_conn, agent_conn, "01-small-difference")
    scope = RunScope(catalog.THREEPL_ID, "kettle-ridge", record.exception_number)
    (tool,) = all_tools(agent_conn, actor_conn).bind(scope, ["create_adjustment"])
    return tool


def test_only_the_exceptions_shelf_can_be_adjusted(warehouse_conn, adjust_tool):
    result = adjust_tool.run(adjust("KRC-HOUSE-12", "A-01-01", -1).input)

    assert result.startswith("Refused: this run can only adjust SKU KRC-DECAF-12 at shelf A-01-02")
    assert on_hand(warehouse_conn, "KRC-HOUSE-12", "A-01-01") > 0


def test_only_the_counted_difference_can_be_applied(warehouse_conn, adjust_tool):
    result = adjust_tool.run(adjust("KRC-DECAF-12", "A-01-02", -50).input)

    assert result.startswith("Refused: the change must be -1")
    assert on_hand(warehouse_conn, "KRC-DECAF-12", "A-01-02") == 240


def test_a_count_is_applied_once(warehouse_conn, adjust_tool):
    adjust_tool.run(adjust("KRC-DECAF-12", "A-01-02", -1).input)

    second = adjust_tool.run(adjust("KRC-DECAF-12", "A-01-02", -1).input)

    assert second.startswith("Not run: count") and "already applied by ADJ-000001" in second
    assert on_hand(warehouse_conn, "KRC-DECAF-12", "A-01-02") == 239


def test_the_value_comes_from_the_database(warehouse_conn, agent_conn):
    measure = adjustment_value(agent_conn, RunScope(catalog.THREEPL_ID, "switchgrass"))

    assert measure(adjust("SWG-TENT-2P", "B-01-01", -12)) == 106_800
    # Another brand's SKU has no value here, so it is never treated as small
    assert measure(adjust("KRC-DECAF-12", "A-01-02", -1)) is None


# --- Settings and database users -------------------------------------------------------------


def test_the_demo_settings_are_read_back(approvals):
    settings = load_settings(approvals.conn, catalog.THREEPL_ID)

    assert settings.enabled_actions == {
        "request_recount",
        "create_adjustment",
        "record_damage",
        "assign_agent",
        "assign_brand_support",
        "route_to_person",
        "escalate",
    }
    assert settings.limits_cents == {"auto_adjust_limit": 20_000}
    assert load_settings(approvals.conn, "another-3pl").enabled_actions == frozenset()


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM adjustments",
        "UPDATE inventory SET location = 'Z-99-99'",
        "UPDATE adjustments SET change_qty = 1",
        "SELECT ship_to_name FROM orders",
        "DELETE FROM recount_requests",
    ],
)
def test_the_actor_user_can_only_do_what_the_tools_need(actor_conn, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        actor_conn.execute(statement)


def test_the_agent_user_still_cannot_write(agent_conn):
    with pytest.raises(
        (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction)
    ):
        agent_conn.execute("UPDATE inventory SET on_hand = 0")


def test_approval_records_cannot_be_changed(approvals, held):
    approve(approvals, "APR-000001", "Dana Ruiz", "", load_policy(), held)

    for statement in (
        "UPDATE dockhand.approval_decisions SET decision = 'rejected'",
        "DELETE FROM dockhand.approval_requests",
        "UPDATE dockhand.action_limits SET limit_cents = 100000000",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            approvals.conn.execute(statement)
