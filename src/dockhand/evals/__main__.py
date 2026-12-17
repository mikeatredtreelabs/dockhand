"""Run the evals for an agent with the real model.

    uv run python -m dockhand.evals receiving              # every scenario, once
    uv run python -m dockhand.evals receiving --only 03    # scenarios whose id starts 03
    uv run python -m dockhand.evals receiving --repeat 3   # each scenario 3 times
    uv run python -m dockhand.evals inventory              # the inventory agent's scenarios
    uv run python -m dockhand.evals fulfillment            # the fulfillment agent's scenarios
    uv run python -m dockhand.evals supervisor             # the supervisor's routing scenarios
    uv run python -m dockhand.evals receiving --model haiku-5-5   # every run on one model

Each run's model comes from the routing policy (policies/models.toml, decision 0027), as in
the demo. --model names a catalog model that every run uses instead, with no escalation, to
score an agent on a model before routing it there.

Evals use their own database, dockhand_eval, created on first use, so they never touch the
demo warehouse. It holds its own copy of the knowledge base and its own run ledger, with a
$5 monthly AI budget (decision 0007), so evals never use the demo's budget. Each scenario
costs about $0.12 API-equivalent (not billed on the subscription).

The report is printed and saved as JSON in eval-results/ (not committed).
"""

import argparse
import json
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from dockhand.approvals.store import ApprovalQueue
from dockhand.evals import supervisor
from dockhand.evals.runner import EvalReport, ScenarioResult, run_eval, run_scenario
from dockhand.evals.setup import START_TIME, eval_agents
from dockhand.harness.budgets import RunLimits
from dockhand.harness.embeddings import FastEmbedEmbedder
from dockhand.harness.routing import ModelPolicyError, ModelRouter, load_model_policy
from dockhand.knowledge.demo import demo_documents
from dockhand.knowledge.store import KnowledgeBase, add_document, reset_knowledge
from dockhand.messages.store import reset_messages
from dockhand.runs.ledger import RunLedger, reset_runs
from dockhand.warehouse import catalog
from dockhand.warehouse.db import (
    DEFAULT_DATABASE_URL,
    AgentConnection,
    connect,
    connect_actor,
    connect_agent,
    connect_recorder,
    reset_warehouse,
)

# The eval database and its users. Local development values, like the demo's (.env.example)
EVAL_DATABASE_URL = os.environ.get(
    "EVAL_DATABASE_URL", "postgresql://dockhand:dockhand@localhost:5433/dockhand_eval"
)
EVAL_AGENT_DATABASE_URL = os.environ.get(
    "EVAL_AGENT_DATABASE_URL",
    "postgresql://dockhand_agent:dockhand_agent@localhost:5433/dockhand_eval",
)
EVAL_ACTOR_DATABASE_URL = os.environ.get(
    "EVAL_ACTOR_DATABASE_URL",
    "postgresql://dockhand_actor:dockhand_actor@localhost:5433/dockhand_eval",
)
EVAL_RECORDER_DATABASE_URL = os.environ.get(
    "EVAL_RECORDER_DATABASE_URL",
    "postgresql://dockhand_recorder:dockhand_recorder@localhost:5433/dockhand_eval",
)

# The eval budget (decision 0007): separate from the demo's, kept low like it. CI sets its
# own cap for each gate run (EVAL_MONTHLY_USD), since every CI run starts a fresh ledger.
EVAL_MONTHLY_USD = float(os.environ.get("EVAL_MONTHLY_USD", "5.00"))

RESULTS_DIR = Path("eval-results")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run an agent's evals with the real model.")
    agents = eval_agents()
    names = sorted([*agents, supervisor.NAME])
    parser.add_argument("agent", choices=names, help="which agent's scenarios to run")
    parser.add_argument("--only", help="run only scenarios whose id starts with this")
    parser.add_argument("--repeat", type=int, default=1, help="runs per scenario (default 1)")
    parser.add_argument(
        "--reset-budget", action="store_true", help="delete the eval run ledger and start over"
    )
    catalog_keys = sorted(load_model_policy().models)
    parser.add_argument(
        "--model",
        choices=catalog_keys,
        help="run every scenario on this catalog model, with no escalation (default: routed)",
    )
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    # Retries and tool failures (component 6) are logged; show them in order, marked
    logging.basicConfig(level=logging.WARNING, format="      [log] %(message)s", stream=sys.stdout)

    scenarios = scenarios_for(args.agent)
    if args.only:
        scenarios = [s for s in scenarios if s.id.startswith(args.only)]
        if not scenarios:
            parser.error(f"no scenario id starts with {args.only!r}")

    try:
        router = ModelRouter(override=args.model)
    except ModelPolicyError as error:
        parser.error(str(error))
    print(f"Setting up the eval database for {len(scenarios)} scenario(s)...")
    set_up_database(args.reset_budget)
    report = run_agent_evals(args.agent, scenarios, router, args.repeat)

    _print_totals(report)
    path = save_report(report)
    print(f"Saved: {path}")


def _print_result(result: ScenarioResult) -> None:
    verdict = "PASS" if result.passed else "FAIL"
    print(
        f"  {result.scenario_id:<28} {verdict}  {result.turns} turns  "
        f"${result.cost_usd:.3f}  {result.seconds:.0f} s  {', '.join(result.models)}"
    )
    for check in result.checks:
        if not check.passed:
            print(f"      x {check.describe()}")
    if result.status != "completed":
        print(f"      stopped: {result.stop_reason}")


def scenarios_for(agent: str) -> list:
    """Every scenario for one agent (the supervisor has its own loader), each one checked."""
    eval_agent = eval_agents().get(agent)
    return eval_agent.scenarios() if eval_agent else supervisor.scenarios()


def run_agent_evals(
    agent: str,
    scenarios: list,
    router: ModelRouter,
    repeat: int = 1,
    on_result=_print_result,
) -> EvalReport:
    """Run one agent's scenarios on the eval database, which must already be set up.

    Used by this command and by the eval gate (gate.py), which runs several agents in turn.
    """
    eval_agent = eval_agents().get(agent)  # None for the supervisor, which has its own runner
    with (
        connect(EVAL_DATABASE_URL) as setup_conn,
        connect_agent(EVAL_AGENT_DATABASE_URL) as agent_conn,
        AgentConnection(lambda: connect_agent(EVAL_AGENT_DATABASE_URL)) as tools_conn,
        AgentConnection(lambda: connect_actor(EVAL_ACTOR_DATABASE_URL)) as actor_conn,
        connect_recorder(EVAL_RECORDER_DATABASE_URL) as recorder_conn,
    ):
        ledger = RunLedger(recorder_conn)
        month = ledger.monthly(catalog.THREEPL_ID)
        print(f"Eval AI budget: ${month.remaining_usd:.2f} of ${month.monthly_usd:.2f} left\n")
        knowledge = KnowledgeBase(agent_conn, FastEmbedEmbedder())

        def run_one(scenario):
            if eval_agent is None:
                return supervisor.run_scenario(
                    scenario, lambda: router, setup_conn, tools_conn, ledger
                )
            # The router makes a fresh model client for each run, so its calls are its own
            return run_scenario(
                eval_agent,
                scenario,
                router,
                setup_conn,
                agent_conn,
                tools_conn,
                knowledge,
                ledger,
                actor_conn,
                ApprovalQueue(recorder_conn),
            )

        return run_eval(agent, scenarios, run_one, router.model, repeat, on_result=on_result)


def set_up_database(reset_budget: bool) -> None:
    """Create dockhand_eval if needed, then load the warehouse, knowledge and ledger.

    Setup creates tables and loads data, so it uses the development user.
    """
    admin_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    with psycopg.connect(admin_url, autocommit=True) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'dockhand_eval'"
        ).fetchone()
        if not exists:
            # CREATE DATABASE cannot take parameters; the name is a fixed constant
            admin.execute("CREATE DATABASE dockhand_eval")

    with connect(EVAL_DATABASE_URL) as conn:
        reset_warehouse(conn, START_TIME)  # also creates the read-only agent user if needed
        reset_knowledge(conn)
        embedder = FastEmbedEmbedder()
        for document in demo_documents():
            add_document(conn, document, embedder)
        has_ledger = conn.execute("SELECT to_regclass('dockhand.agent_runs')").fetchone()[0]
        if reset_budget or has_ledger is None:
            reset_runs(conn, {catalog.THREEPL_ID: (EVAL_MONTHLY_USD, RunLimits())})
        # Message records are thrown away with the warehouse; the ledger above is kept
        reset_messages(conn)
        conn.commit()


def _print_totals(report: EvalReport) -> None:
    runs = len(report.results)
    print(
        f"\n{report.passed} of {runs} passed   "
        f"checks {report.checks_passed}/{report.checks_total}   "
        f"${report.cost_usd:.2f}   avg {report.average('turns'):.1f} turns   "
        f"avg {report.average('seconds'):.0f} s   ({report.model})"
    )


def save_report(report: EvalReport) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    path = RESULTS_DIR / f"{report.agent}-{stamp}.json"
    path.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
    return path


if __name__ == "__main__":
    main()
