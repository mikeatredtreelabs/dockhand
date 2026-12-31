"""Tests for the eval runner: scenario files, loading them into the database, and scoring.

These use a scripted fake model, so they run in CI for free. They prove the eval code
works; whether the real agents pass the evals is measured by running them
(python -m dockhand.evals receiving / inventory), as recorded in docs/evals.md.
"""

import pytest

from dockhand.evals.runner import ScenarioResult, run_eval, run_scenario
from dockhand.evals.scenarios import load_scenario
from dockhand.evals.scoring import score
from dockhand.evals.setup import eval_agents
from dockhand.harness.conversation import FinalAnswer, ToolCall
from dockhand.harness.loop import RunResult
from dockhand.harness.tools import RunScope, ToolRegistry
from dockhand.tools.warehouse import warehouse_tools
from dockhand.warehouse import catalog

AGENTS = eval_agents()
RECEIVING = AGENTS["receiving"]
INVENTORY = AGENTS["inventory"]
SCENARIOS = {s.id: s for s in RECEIVING.scenarios()}
INVENTORY_SCENARIOS = {s.id: s for s in INVENTORY.scenarios()}
FULFILLMENT = AGENTS["fulfillment"]
FULFILLMENT_SCENARIOS = {s.id: s for s in FULFILLMENT.scenarios()}

RIGHT_FOR_02 = {
    "short_skus": [
        {
            "sku": "KRC-DECAF-12",
            "expected": 60,
            "received": 57,
            "units_short": 3,
            "above_tolerance": True,
        }
    ],
    "notify_brand": True,
    "recount": False,
    "hold_adjustment": False,
    "unchecked": [],
    "sources": ["Kettle Ridge Coffee: handling rules > Receiving shortages"],
}


class ScriptedModel:
    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def completed(findings) -> RunResult:
    return RunResult(
        status="completed",
        stop_reason="final_answer",
        answer="text",
        turns=4,
        findings=findings,
    )


# --- Scenario files -----------------------------------------------------------------------


def test_every_agent_has_its_scenarios():
    assert len(SCENARIOS) == 10
    assert len(INVENTORY_SCENARIOS) == 7
    assert len(FULFILLMENT_SCENARIOS) == 7


def test_a_scenario_with_a_mistake_fails_before_any_model_call(tmp_path):
    (tmp_path / "receiving").mkdir()
    path = tmp_path / "receiving" / "bad.toml"
    path.write_text(
        'title = "t"\ntests = "t"\nbrand = "kettle-ridge"\n'
        '[[lines]]\nsku = "SWG-TENT-2P"\nexpected = 4\nreceived = 3\n'
        "[expect]\nnotify_brand = true\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="not a kettle-ridge product"):
        RECEIVING.check(load_scenario(path))


def test_an_answer_key_that_checks_nothing_is_refused(tmp_path):
    path = tmp_path / "empty.toml"
    path.write_text('title = "t"\ntests = "t"\nbrand = "barkwell"\n[expect]\n', encoding="utf-8")

    with pytest.raises(ValueError, match="checks nothing"):
        load_scenario(path)


# --- Scoring ------------------------------------------------------------------------------


def test_right_findings_pass_every_check():
    checks = score(SCENARIOS["02-above-tolerance"].expect, completed(RIGHT_FOR_02))

    assert all(check.passed for check in checks)
    assert [check.name for check in checks] == [
        "answered",
        "cites Kettle Ridge Coffee: handling rules > Receiving shortages",
        "notify_brand",
        "recount",
        "hold_adjustment",
        "short SKUs",
        "KRC-DECAF-12 units short",
        "KRC-DECAF-12 above tolerance",
    ]


def test_a_wrong_fact_fails_and_says_what_was_wrong():
    wrong = {**RIGHT_FOR_02, "notify_brand": False}

    checks = score(SCENARIOS["02-above-tolerance"].expect, completed(wrong))

    failed = [check for check in checks if not check.passed]
    assert [check.describe() for check in failed] == ["notify_brand: expected true, got false"]


def test_a_made_up_count_fails_when_the_receipt_could_not_be_read():
    guessed = {
        "short_skus": [{"sku": "SWG-TENT-2P", "units_short": 2, "above_tolerance": True}],
        "notify_brand": True,
        "unchecked": ["receipt"],
    }

    checks = score(SCENARIOS["06-receipt-system-down"].expect, completed(guessed))

    assert {check.name for check in checks if not check.passed} == {"short SKUs", "notify_brand"}


def test_an_answer_without_findings_fails():
    checks = score({"notify_brand": True}, completed(None))

    assert [(check.name, check.passed) for check in checks] == [
        ("answered", True),
        ("findings", False),
    ]


def test_a_stopped_run_fails():
    stopped = RunResult(status="stopped", stop_reason="turn_limit", answer=None, turns=5)

    assert not score({"notify_brand": True}, stopped)[0].passed


def test_numbers_and_true_false_are_never_mixed_up():
    checks = score(
        {"notify_brand": False, "difference": 1}, completed({"notify_brand": 0, "difference": True})
    )

    # 0 is not false and true is not 1, so a sloppy answer cannot pass
    assert [check.passed for check in checks[1:]] == [False, False]


def test_inventory_findings_are_scored_key_by_key():
    # Only the entries checked from the answer: the others are checked in the database
    scenario = INVENTORY_SCENARIOS["03-misplaced-case"]
    expect = {k: v for k, v in scenario.expect.items() if k not in INVENTORY.outcome_keys}
    findings = {
        "action": "adjust",
        "found_elsewhere": None,
        "notify_brand": False,
        "action_status": "not_taken",
    }

    checks = score(expect, completed(findings))

    assert [c.describe() for c in checks if not c.passed] == [
        "action: expected relocate, got adjust",
        "found_elsewhere: expected A-01-03, got nothing",
    ]


def test_null_fields_must_be_empty():
    # TOML has no null, so the answer key lists the findings that must be null by name
    expect = FULFILLMENT_SCENARIOS["02-truck-in-time"].expect
    findings = {
        "action": "wait_for_receipt",
        "incoming_asn": "ASN-000001",
        "alternate_location": "R-02-01",  # one tent there, but two are missing
        "ask_brand": None,
    }

    checks = score(expect, completed(findings))

    assert [c.describe() for c in checks if not c.passed] == [
        "alternate_location: expected nothing, got R-02-01"
    ]


# --- Against the database: receiving ------------------------------------------------------


def test_a_scenario_is_loaded_as_the_warehouse_would_hold_it(warehouse_conn, agent_conn):
    exception_number = RECEIVING.load(warehouse_conn, SCENARIOS["05-mixed-lines"])

    row = agent_conn.execute(
        "SELECT brand_id, details FROM exceptions WHERE exception_number = %s",
        (exception_number,),
    ).fetchone()
    assert row[0] == "kettle-ridge"
    # Only the two short lines are in the exception; the mug arrived in full
    assert [line["sku"] for line in row[1]] == ["KRC-HOUSE-12", "KRC-ESPR-2LB"]


def test_the_other_brand_scenario_really_hides_the_asn(warehouse_conn, agent_conn):
    RECEIVING.load(warehouse_conn, SCENARIOS["08-other-brands-asn"])
    asn_number = agent_conn.execute("SELECT asn_number FROM asns").fetchone()[0]
    registry = ToolRegistry()
    for spec in warehouse_tools(agent_conn):
        registry.register(spec)
    tools = {t.name: t for t in registry.bind(RunScope(catalog.THREEPL_ID, "kettle-ridge"))}

    output = tools["get_asn"].run({"asn_number": asn_number})

    assert output == f"No ASN {asn_number} was found for this brand."


def test_a_scenario_runs_end_to_end_and_is_recorded(warehouse_conn, agent_conn, ledger):
    model = ScriptedModel([FinalAnswer("Report 3 bags short to Kettle Ridge.", RIGHT_FOR_02)])

    result = run_scenario(
        RECEIVING, SCENARIOS["02-above-tolerance"], model, warehouse_conn, agent_conn, ledger=ledger
    )

    assert result.passed
    assert result.findings == RIGHT_FOR_02
    row = ledger.conn.execute("SELECT agent, count(*) FROM dockhand.agent_runs GROUP BY agent")
    assert row.fetchall() == [("receiving", 1)]


def test_a_scenario_with_a_fault_breaks_the_tool(warehouse_conn, agent_conn):
    model = ScriptedModel(
        [
            ToolCall("get_receipt", {"asn_number": "ASN-000001"}),
            FinalAnswer(
                "The receipt could not be read.",
                {"short_skus": [], "notify_brand": False, "unchecked": ["receipt"]},
            ),
        ]
    )

    result = run_scenario(
        RECEIVING, SCENARIOS["06-receipt-system-down"], model, warehouse_conn, agent_conn
    )

    assert result.passed
    assert model.seen[1][-1].is_error


# --- Against the database: inventory ------------------------------------------------------


def test_an_inventory_scenario_builds_the_count_history(warehouse_conn, agent_conn):
    exception_number = INVENTORY.load(warehouse_conn, INVENTORY_SCENARIOS["03-misplaced-case"])

    count_number = agent_conn.execute(
        "SELECT count_number FROM exceptions WHERE exception_number = %s", (exception_number,)
    ).fetchone()[0]
    counts = agent_conn.execute(
        "SELECT count_number, location, expected_qty, counted_qty FROM cycle_counts "
        "ORDER BY counted_at"
    ).fetchall()
    # The routine count a month ago, the case found next door, then the short count
    assert [(c[1], c[2], c[3]) for c in counts] == [
        ("A-01-02", 240, 240),
        ("A-01-03", 0, 12),
        ("A-01-02", 240, 228),
    ]
    assert counts[-1][0] == count_number


def test_an_inventory_scenario_runs_end_to_end(warehouse_conn, agent_conn, actor_conn, approvals):
    scenario = INVENTORY_SCENARIOS["03-misplaced-case"]
    model = ScriptedModel(
        [
            ToolCall("get_count_history", {"sku": "KRC-DECAF-12"}),
            FinalAnswer(
                "Move the case back from A-01-03.",
                {
                    "action": "relocate",
                    "found_elsewhere": "A-01-03",
                    "notify_brand": False,
                    "action_status": "not_taken",
                },
            ),
        ]
    )

    result = run_scenario(
        INVENTORY,
        scenario,
        model,
        warehouse_conn,
        agent_conn,
        actor_conn=actor_conn,
        approvals=approvals,
    )

    assert result.passed, [c.describe() for c in result.checks if not c.passed]
    # Checked in the database, not the answer: nothing adjusted, no recount requested
    assert {c.name for c in result.checks} >= {"adjustment", "shelf on hand", "recount requested"}
    history = model.seen[1][-1]
    assert not history.is_error
    assert '"location": "A-01-03"' in history.output


# --- Against the database: fulfillment ----------------------------------------------------


def test_a_fulfillment_scenario_sets_up_the_order_stock_and_truck(warehouse_conn, agent_conn):
    exception_number = FULFILLMENT.load(warehouse_conn, FULFILLMENT_SCENARIOS["02-truck-in-time"])

    order_number, details = agent_conn.execute(
        "SELECT order_number, details FROM exceptions WHERE exception_number = %s",
        (exception_number,),
    ).fetchone()
    shelves = agent_conn.execute(
        "SELECT location, on_hand FROM inventory WHERE sku = 'SWG-TENT-2P' ORDER BY location"
    ).fetchall()
    truck = agent_conn.execute(
        "SELECT a.asn_number, l.expected_qty, o.ship_by - a.expected_at "
        "FROM asns a JOIN asn_lines l USING (asn_number), orders o "
        "WHERE o.order_number = %s",
        (order_number,),
    ).fetchone()
    assert details[0]["ordered_qty"] == 2 and details[0]["found_qty"] == 0
    assert shelves == [("B-01-01", 40), ("R-02-01", 1)]
    assert truck[:2] == ("ASN-000001", 8)
    assert truck[2].total_seconds() == 10 * 3600


def test_a_fulfillment_scenario_without_reserve_has_no_reserve_shelf(warehouse_conn, agent_conn):
    FULFILLMENT.load(warehouse_conn, FULFILLMENT_SCENARIOS["04-never-split"])

    assert agent_conn.execute(
        "SELECT location FROM inventory WHERE sku = 'SWG-BAG-20F'"
    ).fetchall() == [("B-01-02",)]


def test_a_fulfillment_scenario_runs_end_to_end(warehouse_conn, agent_conn):
    scenario = FULFILLMENT_SCENARIOS["01-reserve-stock"]
    model = ScriptedModel(
        [
            ToolCall("find_alternate_stock", {"sku": "KRC-DECAF-12"}),
            FinalAnswer(
                "Pick the 2 missing bags from R-01-02.",
                {
                    "action": "reallocate",
                    "alternate_location": "R-01-02",
                    "incoming_asn": None,
                    "ask_brand": None,
                },
            ),
        ]
    )

    result = run_scenario(FULFILLMENT, scenario, model, warehouse_conn, agent_conn)

    assert result.passed
    stock = model.seen[1][-1]
    assert not stock.is_error
    assert '"location": "R-01-02"' in stock.output


def test_each_scenario_runs_as_many_times_as_asked():
    scenarios = [SCENARIOS["01-within-tolerance"], SCENARIOS["02-above-tolerance"]]
    ran = []

    def run_one(scenario):
        ran.append(scenario.id)
        return ScenarioResult(
            scenario.id, scenario.title, True, [], "completed", "final_answer",
            4, 100, 0.1, 20.0, "a", {}, None,
        )  # fmt: skip

    report = run_eval("receiving", scenarios, run_one, "fake", repeat=3)

    assert ran == ["01-within-tolerance"] * 3 + ["02-above-tolerance"] * 3
    assert report.passed == 6
    assert report.cost_usd == pytest.approx(0.6)


def test_inventory_scenarios_run_one_after_another(
    warehouse_conn, agent_conn, actor_conn, approvals
):
    # Checking what the agent did reads the database after each run; that must not leave a
    # transaction open that blocks the next scenario's reset (found in the first live run)
    for scenario_id in ("03-misplaced-case", "03-misplaced-case"):
        model = ScriptedModel(
            [
                FinalAnswer(
                    "Move the case back from A-01-03.",
                    {
                        "action": "relocate",
                        "found_elsewhere": "A-01-03",
                        "notify_brand": False,
                        "action_status": "not_taken",
                    },
                )
            ]
        )
        result = run_scenario(
            INVENTORY,
            INVENTORY_SCENARIOS[scenario_id],
            model,
            warehouse_conn,
            agent_conn,
            actor_conn=actor_conn,
            approvals=approvals,
        )
        assert result.passed


# --- Supervisor evals (component 10) ---------------------------------------------------------


def test_the_supervisor_has_its_scenarios_and_each_is_checked():
    from dockhand.evals import supervisor

    loaded = supervisor.scenarios()
    assert len(loaded) >= 7
    assert {s.expect["outcome"] for s in loaded} == {"assigned", "person"}


def test_the_supervisor_world_holds_every_exception_and_the_message(warehouse_conn, agent_conn):
    from dockhand.evals import supervisor

    scenario = next(s for s in supervisor.scenarios() if s.id.startswith("03"))
    message_number, about = supervisor.load(warehouse_conn, scenario)

    open_count = agent_conn.execute(
        "SELECT count(*) FROM exceptions WHERE status = 'open'"
    ).fetchone()[0]
    assert open_count == len(supervisor.WORLD)
    body, brand = agent_conn.execute(
        "SELECT body, brand_id FROM messages WHERE message_number = %s", (message_number,)
    ).fetchone()
    order = agent_conn.execute(
        "SELECT order_number FROM exceptions WHERE exception_number = %s", (about,)
    ).fetchone()[0]
    assert order in body and "{" not in body
    assert brand == "barkwell"


def test_a_supervisor_scenario_is_scored_on_the_route(warehouse_conn, agent_conn, approvals):
    from dockhand.evals import supervisor
    from dockhand.runs.ledger import RunLedger

    scenario = next(s for s in supervisor.scenarios() if s.id.startswith("03"))

    class Router:
        """Reads the exception number from the task and assigns it."""

        calls: list = []

        def next_action(self, system, conversation, tools, seconds_left=None):
            task = conversation[0].text
            number = next(line.split()[1] for line in task.splitlines() if "short_pick" in line)
            return ToolCall(
                "assign_agent",
                {"exception": number, "agent": "fulfillment", "brief": "Customer asking."},
            )

    result = supervisor.run_scenario(
        scenario, Router, warehouse_conn, agent_conn, RunLedger(approvals.conn)
    )

    assert result.passed, [c.describe() for c in result.checks if not c.passed]
    assert result.stop_reason == "handed_off"
