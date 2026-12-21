"""Run eval scenarios: load each one, run the real agent on it, and score the answer.

An eval is just the harness run against a test case, with the result scored. Nothing here
changes how the agent works: it gets the same instructions, tools, knowledge base, budget
and error handling as the demo. An eval of a special version would prove nothing.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

import psycopg

from dockhand.agents.common import (
    load_exception,
    run_exception_agent,
    run_message_agent,
    run_warehouse_agent,
)
from dockhand.agents.resume import decide
from dockhand.approvals.demo import DEMO_SETTINGS
from dockhand.approvals.store import ApprovalQueue, reset_approvals
from dockhand.evals.scenarios import Scenario
from dockhand.evals.scoring import Check, score
from dockhand.evals.setup import EvalAgent
from dockhand.harness.conversation import Model
from dockhand.harness.routing import ModelRouter
from dockhand.knowledge.store import KnowledgeBase
from dockhand.messages.store import load_message
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AgentConnection


@dataclass
class ScenarioResult:
    """One run of one scenario: whether it passed, each check, and what the run used."""

    scenario_id: str
    title: str
    passed: bool
    checks: list[Check]
    status: str
    stop_reason: str
    turns: int
    tokens: int
    cost_usd: float
    seconds: float
    answer: str | None
    findings: dict[str, Any] | None
    handoff: str | None
    models: list[str] = field(default_factory=list)  # every model that answered (routing)


@dataclass
class EvalReport:
    """Every scenario run in one eval, with totals."""

    agent: str
    model: str
    results: list[ScenarioResult] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return sum(result.passed for result in self.results)

    @property
    def checks_passed(self) -> int:
        return sum(check.passed for result in self.results for check in result.checks)

    @property
    def checks_total(self) -> int:
        return sum(len(result.checks) for result in self.results)

    @property
    def cost_usd(self) -> float:
        return sum(result.cost_usd for result in self.results)

    def average(self, attribute: str) -> float:
        if not self.results:
            return 0.0
        return sum(getattr(result, attribute) for result in self.results) / len(self.results)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "model": self.model,
            "passed": self.passed,
            "runs": len(self.results),
            "checks_passed": self.checks_passed,
            "checks_total": self.checks_total,
            "cost_usd": round(self.cost_usd, 4),
            "results": [asdict(result) for result in self.results],
        }


def run_scenario(
    eval_agent: EvalAgent,
    scenario: Scenario,
    model: Model | ModelRouter,
    setup_conn: psycopg.Connection,
    agent_conn: psycopg.Connection,
    tools_conn: psycopg.Connection | AgentConnection | None = None,
    knowledge: KnowledgeBase | None = None,
    ledger: RunLedger | None = None,
    actor_conn: psycopg.Connection | AgentConnection | None = None,
    approvals: ApprovalQueue | None = None,
) -> ScenarioResult:
    """Load one scenario, run the agent on it, and score the answer and what it did.

    setup_conn: the development user, to load the scenario's documents (setup only).
    agent_conn: the read-only agent user, to read the exception, or for brand support the
        message (as the demo does).
    tools_conn: the connection the agent's tools read through; defaults to agent_conn.
    actor_conn, approvals: the acting user and the approval queue, as in the demo. Each
        scenario starts with an empty queue and the demo 3PL's settings. A run that pauses
        for a person's approval is approved by the eval, as a supervisor would (or rejected,
        if the scenario says `decision = "rejected"`), and carries on (component 9); the
        scenario is scored on the finished run, every part added up.
    """
    agent = eval_agent.agent
    # An empty queue first: the briefing's setup adds approvals of its own
    if approvals is not None:
        reset_approvals(setup_conn, {catalog.THREEPL_ID: DEMO_SETTINGS})
    # The exception's number, for brand support the message's, for the briefing the 3PL's
    subject = eval_agent.load(setup_conn, scenario)
    if eval_agent.run is not None:  # a checker (decision 0039)
        result = eval_agent.run(scenario, subject, model, tools_conn or agent_conn, ledger)
    elif agent.works_on == "warehouse":
        result = run_warehouse_agent(
            agent, subject, model, tools_conn or agent_conn, ledger=ledger, fault=scenario.fault
        )
    else:
        if agent.works_on == "message":
            run, worked_on = run_message_agent, load_message(agent_conn, subject)
        else:
            run, worked_on = (
                run_exception_agent,
                load_exception(agent_conn, agent.exception_type, subject),
            )
        result = run(
            agent,
            worked_on,
            model,
            tools_conn or agent_conn,
            knowledge,
            ledger=ledger,
            fault=scenario.fault,
            actor_conn=actor_conn,
            approvals=approvals,
        )
    parts = [result]
    # A run can pause more than once (the damage agent: a held record, then a claim)
    while result.status == "paused" and approvals is not None and actor_conn is not None:
        if len(parts) > 3:
            break  # never loop forever on a run that keeps pausing
        _, resumed = decide(
            approvals,
            result.approval_number,
            scenario.decision,
            "eval",
            f"{scenario.decision.capitalize()} by the eval run.",
            model,
            tools_conn or agent_conn,
            actor_conn,
        )
        if resumed is None:
            break
        result = resumed
        parts.append(resumed)
    from_answer = {k: v for k, v in scenario.expect.items() if k not in eval_agent.outcome_keys}
    checks = score(from_answer, result)
    if eval_agent.outcome is not None and result.status == "completed":
        checks += eval_agent.outcome(setup_conn, subject, scenario)
    return ScenarioResult(
        scenario_id=scenario.id,
        title=scenario.title,
        passed=all(check.passed for check in checks),
        checks=checks,
        status=result.status,
        stop_reason=result.stop_reason,
        turns=sum(part.turns for part in parts),
        tokens=sum(part.tokens for part in parts),
        cost_usd=sum(part.cost_usd for part in parts),
        seconds=sum(part.seconds for part in parts),
        answer=result.answer,
        findings=result.findings,
        handoff=result.handoff,
        models=models_used(parts),
    )


def models_used(parts: list) -> list[str]:
    """Every model that answered a turn in these run parts, from their model_call events."""
    return sorted(
        {
            event.data["model"]
            for part in parts
            for event in part.events
            if event.kind == "model_call" and event.data.get("model")
        }
    )


def run_eval(
    agent: str,
    scenarios: list[Scenario],
    run_one: Callable[[Scenario], ScenarioResult],
    model_name: str,
    repeat: int = 1,
    on_result: Callable[[ScenarioResult], None] | None = None,
) -> EvalReport:
    """Run every scenario `repeat` times. The model's answers vary from run to run, so
    repeating shows how consistent the agent is, at the cost of more model calls."""
    report = EvalReport(agent=agent, model=model_name)
    for scenario in scenarios:
        for _ in range(repeat):
            result = run_one(scenario)
            report.results.append(result)
            if on_result:
                on_result(result)
    return report
