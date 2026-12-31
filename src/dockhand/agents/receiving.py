"""The receiving agent: investigates a receiving shortage and proposes a resolution.

An agent is the shared harness plus its own instructions, tools and (from Phase 3)
permissions. This file defines the receiving agent's; starting a run, binding its tools to
the run's scope and recording it are shared by every agent (common.py).

Run it from the command line on an open exception from the simulator (load the knowledge
base first with `python -m dockhand.knowledge --reset`):

    uv run python -m dockhand.agents.receiving              # oldest open shortage
    uv run python -m dockhand.agents.receiving EXC-000003   # a specific one
    uv run python -m dockhand.agents.receiving --context-budget 2500   # force trimming
    uv run python -m dockhand.agents.receiving --fault get_receipt:flaky   # fails once
    uv run python -m dockhand.agents.receiving --fault get_receipt:down    # always fails

The agent only proposes. It has no tools that change anything, so nothing in the warehouse
is adjusted and no brand is contacted.
"""

import psycopg

from dockhand.agents.checks import receiving_check
from dockhand.agents.common import (
    AgentDefinition,
    ExceptionRecord,
    run_cli,
    run_exception_agent,
)
from dockhand.agents.common import load_exception as load_any_exception
from dockhand.agents.prompt_files import load_prompt
from dockhand.harness.context import DEFAULT_TOKEN_BUDGET
from dockhand.harness.faults import Fault
from dockhand.harness.loop import Model, RunResult
from dockhand.harness.routing import ModelRouter
from dockhand.knowledge.store import KnowledgeBase
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse.db import AgentConnection

# The job description Claude reads first, in its own prompt file (decision 0029)
INSTRUCTIONS = load_prompt("receiving")

# get_history is memory across sessions: earlier shortages from the same supplier
TOOL_NAMES = ["get_asn", "get_receipt", "get_brand_rules", "get_history"]


def describe_task(record: ExceptionRecord) -> str:
    return (
        f"Investigate exception {record.exception_number}: a receiving shortage for brand "
        f"{record.brand_id} on ASN {record.asn_number} (receipt {record.receipt_number})."
    )


RECEIVING = AgentDefinition(
    name="receiving",
    exception_type="receiving_shortage",
    instructions=INSTRUCTIONS,
    tool_names=TOOL_NAMES,
    describe_task=describe_task,
    # Self-verification: its findings are checked against the exception's record
    check_answer=receiving_check,
    cites_sources=True,  # checked citations (decision 0042)
)


def load_exception(conn: psycopg.Connection, exception_number: str | None) -> ExceptionRecord:
    """Read one receiving shortage, or the oldest open one if no number is given."""
    return load_any_exception(conn, RECEIVING.exception_type, exception_number)


def investigate(
    record: ExceptionRecord,
    model: Model | ModelRouter,
    tools_conn: psycopg.Connection | AgentConnection,
    knowledge: KnowledgeBase | None = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    ledger: RunLedger | None = None,
    fault: tuple[str, Fault] | None = None,
) -> RunResult:
    """Run the receiving agent on one exception (see common.run_exception_agent)."""
    return run_exception_agent(
        RECEIVING, record, model, tools_conn, knowledge, token_budget, ledger, fault
    )


if __name__ == "__main__":
    run_cli(RECEIVING)
