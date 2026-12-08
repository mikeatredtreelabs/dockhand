"""Tests for the eval runner: scenario files, loading them into the database, and scoring.

These use a scripted fake model, so they run in CI for free. They prove the eval code
works; whether the real agent passes the evals is measured by running them
(python -m dockhand.evals receiving), as recorded in docs/evals.md.
"""

import pytest

from dockhand.evals.fixtures import load_scenario_data
from dockhand.evals.runner import ScenarioResult, run_eval, run_scenario
from dockhand.evals.scenarios import Expectation, ExpectedShort, load_scenario, load_scenarios
from dockhand.evals.scoring import score
from dockhand.harness.conversation import FinalAnswer, ToolCall
from dockhand.harness.loop import RunResult
from dockhand.harness.tools import RunScope, ToolRegistry
from dockhand.tools.warehouse import warehouse_tools
from dockhand.warehouse import catalog

SCENARIOS = {scenario.id: scenario for scenario in load_scenarios("receiving")}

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


def test_every_receiving_scenario_loads_and_checks_something():
    assert len(SCENARIOS) == 8
    for scenario in SCENARIOS.values():
        expect = scenario.expect
        checked = [expect.short, expect.notify_brand, expect.recount, expect.hold_adjustment]
        assert any(value is not None for value in checked), scenario.id


def test_a_scenario_with_a_mistake_fails_before_any_model_call(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text(
        'title = "t"\ntests = "t"\nbrand = "kettle-ridge"\n'
        '[[lines]]\nsku = "SWG-TENT-2P"\nexpected = 4\nreceived = 3\n[expect]\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="not a kettle-ridge product"):
        load_scenario(path)


# --- Scoring ------------------------------------------------------------------------------


def test_right_findings_pass_every_check():
    checks = score(SCENARIOS["02-above-tolerance"].expect, completed(RIGHT_FOR_02))

    assert all(check.passed for check in checks)
    names = [check.name for check in checks]
    assert names == [
        "answered",
        "short SKUs",
        "KRC-DECAF-12 units short",
        "KRC-DECAF-12 above tolerance",
        "notify_brand",
        "recount",
        "hold_adjustment",
    ]


def test_a_wrong_fact_fails_and_says_what_was_wrong():
    wrong = {**RIGHT_FOR_02, "notify_brand": False}

    checks = score(SCENARIOS["02-above-tolerance"].expect, completed(wrong))

    failed = [check for check in checks if not check.passed]
    assert [check.describe() for check in failed] == ["notify_brand: expected true, got false"]


def test_a_made_up_count_fails_when_the_receipt_could_not_be_read():
    expect = SCENARIOS["06-receipt-system-down"].expect
    guessed = {
        "short_skus": [{"sku": "SWG-TENT-2P", "units_short": 2, "above_tolerance": True}],
        "notify_brand": True,
        "unchecked": ["receipt"],
    }

    checks = score(expect, completed(guessed))

    failed = {check.name for check in checks if not check.passed}
    assert failed == {"short SKUs", "notify_brand"}


def test_an_answer_without_findings_fails():
    checks = score(Expectation(notify_brand=True), completed(None))

    assert [(check.name, check.passed) for check in checks] == [
        ("answered", True),
        ("findings", False),
    ]


def test_a_stopped_run_fails():
    stopped = RunResult(status="stopped", stop_reason="turn_limit", answer=None, turns=5)

    checks = score(Expectation(notify_brand=True), stopped)

    assert not checks[0].passed


def test_true_is_not_accepted_as_a_unit_count():
    expect = Expectation(short=(ExpectedShort("KRC-DECAF-12", 1, False),))
    findings = {"short_skus": [{"sku": "KRC-DECAF-12", "units_short": 1, "above_tolerance": 0}]}

    checks = score(expect, completed(findings))

    # 0 is not false: booleans are checked with "is", so a sloppy answer cannot pass
    assert not next(c for c in checks if c.name.endswith("above tolerance")).passed


# --- Against the database -----------------------------------------------------------------


def test_a_scenario_is_loaded_as_the_warehouse_would_hold_it(warehouse_conn, agent_conn):
    exception_number = load_scenario_data(warehouse_conn, SCENARIOS["05-mixed-lines"])

    row = agent_conn.execute(
        "SELECT brand_id, details FROM exceptions WHERE exception_number = %s",
        (exception_number,),
    ).fetchone()
    assert row[0] == "kettle-ridge"
    # Only the two short lines are in the exception; the mug arrived in full
    assert [line["sku"] for line in row[1]] == ["KRC-HOUSE-12", "KRC-ESPR-2LB"]


def test_the_other_brand_scenario_really_hides_the_asn(warehouse_conn, agent_conn):
    load_scenario_data(warehouse_conn, SCENARIOS["08-other-brands-asn"])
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
        SCENARIOS["02-above-tolerance"], model, warehouse_conn, agent_conn, ledger=ledger
    )

    assert result.passed
    assert result.findings == RIGHT_FOR_02
    runs = ledger.conn.execute("SELECT count(*) FROM dockhand.agent_runs").fetchone()[0]
    assert runs == 1


def test_a_scenario_with_a_fault_breaks_the_tool(warehouse_conn, agent_conn):
    scenario = SCENARIOS["06-receipt-system-down"]
    model = ScriptedModel(
        [
            ToolCall("get_receipt", {"asn_number": "ASN-000001"}),
            FinalAnswer(
                "The receipt could not be read.",
                {"short_skus": [], "notify_brand": False, "unchecked": ["receipt"]},
            ),
        ]
    )

    result = run_scenario(scenario, model, warehouse_conn, agent_conn)

    assert result.passed
    receipt_result = model.seen[1][-1]
    assert receipt_result.is_error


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
