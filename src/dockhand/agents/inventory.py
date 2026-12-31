"""The inventory agent: investigates a cycle count that does not match the warehouse system,
resolves it within the 3PL's limits, and proposes the rest.

A cycle count is someone counting one shelf and comparing it with what the system expects.
When they differ, the obvious answer (write off the missing units) is often wrong: the
warehouse's procedure says most differences are stock put away on the wrong shelf. So the
agent looks for the missing units before proposing a write-off, checks whether a recount is
required, and works out who may approve an adjustment.

Like every agent, it is the shared harness plus its own instructions and tools (common.py
does the rest). Run it on an open count exception from the simulator:

    uv run python -m dockhand.agents.inventory              # oldest open count exception
    uv run python -m dockhand.agents.inventory EXC-000004   # a specific one

Since Phase 3 it can act: request a recount, and correct the system's quantity. The
permission hook decides each time (policies/default.toml and the 3PL's settings): a
correction worth up to the 3PL's limit ($200 in the demo) runs at once; a bigger one is held
as an approval request for a person (python -m dockhand.approvals). The correction is tied
to the exception's own shelf and to what its latest count found (tools/actions.py).

Since component 9 a held correction pauses the run. The person's decision resumes it, and
the agent finishes its answer knowing what was approved or rejected (agents/resume.py).
"""

import psycopg

from dockhand.agents.checks import inventory_check
from dockhand.agents.common import (
    AgentDefinition,
    ExceptionRecord,
    run_cli,
    run_exception_agent,
)
from dockhand.agents.common import load_exception as load_any_exception
from dockhand.agents.prompt_files import load_prompt
from dockhand.approvals.store import ApprovalQueue
from dockhand.harness.context import DEFAULT_TOKEN_BUDGET
from dockhand.harness.faults import Fault
from dockhand.harness.loop import Model, RunResult
from dockhand.harness.routing import ModelRouter
from dockhand.knowledge.store import KnowledgeBase
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse.db import AgentConnection

# The job description Claude reads first, in its own prompt file (decision 0029)
INSTRUCTIONS = load_prompt("inventory")

TOOL_NAMES = [
    "get_count_history",
    "get_inventory",
    "get_brand_rules",
    "request_recount",
    "create_adjustment",
]


def describe_task(record: ExceptionRecord) -> str:
    # The task is also the knowledge search's query (component 4), so it names what the
    # agent must decide: that is what finds the recount and approval rules.
    (line,) = record.details
    return (
        f"Investigate exception {record.exception_number}: a cycle count discrepancy for "
        f"brand {record.brand_id}. Cycle count {record.count_number} of SKU {line['sku']} at "
        f"shelf {line['location']}: the system expected {line['expected_qty']} and "
        f"{line['counted_qty']} were counted. Decide whether to move stock, recount or adjust, "
        "and who must approve an adjustment."
    )


INVENTORY = AgentDefinition(
    name="inventory",
    exception_type="cycle_count_discrepancy",
    instructions=INSTRUCTIONS,
    tool_names=TOOL_NAMES,
    describe_task=describe_task,
    # Self-verification: its findings are checked against the exception's record
    check_answer=inventory_check,
    knowledge_limit=8,
    cites_sources=True,  # checked citations (decision 0042)
)


def load_exception(conn: psycopg.Connection, exception_number: str | None) -> ExceptionRecord:
    """Read one cycle count exception, or the oldest open one if no number is given."""
    return load_any_exception(conn, INVENTORY.exception_type, exception_number)


def investigate(
    record: ExceptionRecord,
    model: Model | ModelRouter,
    tools_conn: psycopg.Connection | AgentConnection,
    knowledge: KnowledgeBase | None = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    ledger: RunLedger | None = None,
    fault: tuple[str, Fault] | None = None,
    actor_conn: psycopg.Connection | AgentConnection | None = None,
    approvals: ApprovalQueue | None = None,
) -> RunResult:
    """Run the inventory agent on one exception (see common.run_exception_agent)."""
    return run_exception_agent(
        INVENTORY,
        record,
        model,
        tools_conn,
        knowledge,
        token_budget,
        ledger,
        fault,
        actor_conn=actor_conn,
        approvals=approvals,
    )


if __name__ == "__main__":
    run_cli(INVENTORY)
