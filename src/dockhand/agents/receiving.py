"""The receiving agent: investigates a receiving shortage and proposes a resolution.

An agent is the shared harness plus three things of its own: instructions, a set of tools,
and (from Phase 3) permissions. This file supplies the first two and starts runs.

Starting a run:

1. Read the exception from the warehouse system.
2. Set the run's scope (3PL and brand) from the exception record itself. The model never
   chooses it.
3. Bind the receiving tools and the knowledge base search to that scope, and run the agent
   loop with the exception as the task. The context manager puts the most relevant
   procedures and brand rules into the agent's instructions.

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

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from datetime import UTC, datetime

import psycopg

from dockhand.harness.budgets import Budget
from dockhand.harness.context import DEFAULT_TOKEN_BUDGET, ContextManager, model_summarizer
from dockhand.harness.embeddings import FastEmbedEmbedder
from dockhand.harness.faults import FAULTS, Fault, inject_fault
from dockhand.harness.loop import Model, RunResult, ToolCall, ToolResult, run_agent
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.harness.tools import RunScope, ToolRegistry
from dockhand.knowledge.store import KnowledgeBase
from dockhand.runs.ledger import RunLedger
from dockhand.tools.warehouse import warehouse_tools
from dockhand.warehouse.db import AgentConnection, connect_agent, connect_recorder

INSTRUCTIONS = """\
You are the receiving agent for Red Clay Fulfillment, a third-party logistics warehouse
that stores and ships goods for several brands.

Your job: investigate one receiving exception, where the warehouse counted fewer units than
the supplier's advance ship notice (ASN) promised, and propose how to resolve it.

How to investigate:
1. Get the ASN to see what was promised for each SKU, and each SKU's unit cost.
2. Get the receipt to see what was actually counted.
3. Get the brand's rules: its shortage tolerance and handling rules. The knowledge section
   below adds the warehouse's written procedures and the brand's fuller rules.
4. For each SKU that is short, work out the units short, the percentage short
   (units short / ASN quantity x 100), and the value short (units short x unit cost).
5. Compare each SKU's percentage with the brand's tolerance. A shortage at or below the
   tolerance is accepted without telling the brand; one above it must be handled as the
   brand's rules say. A tolerance of 0% means every shortage is reported.

Base every number on what the tools returned. If a tool returns an error or the documents
do not match the exception, say so instead of guessing.

Your final answer is a proposal for a warehouse supervisor, in this shape:
- Summary: one sentence.
- Findings: each short SKU with expected, received, units short, % short, and $ short.
- Rules applied: the tolerance and each rule that decides the outcome, naming its source.
- Proposed resolution: the specific actions (for example: recount; adjust the expected
  quantity in the warehouse system; notify the brand with the ASN number and the missing
  quantity by SKU; hold the adjustment until the brand confirms), in the order they should
  happen.

With your final answer, also give "findings": the facts behind your proposal, in exactly
this shape, so they can be checked:
- "short_skus": one entry for each SKU the tools showed was received short, each with
  "sku", "expected", "received", "units_short" (whole numbers) and "above_tolerance"
  (true if its % short is above the brand's tolerance). Leave out SKUs received in full.
  If you could not read the ASN or the receipt, list no SKUs: never estimate a count.
- "notify_brand": true if a shortage you confirmed from the tools must be reported to the
  brand under its rules (even if a recount comes first), otherwise false.
- "recount": true if the procedures require a second person to recount before reporting.
- "hold_adjustment": true if the expected quantity must not be adjusted until the brand
  confirms, under its rules.
- "unchecked": the documents you could not read, from "asn", "receipt" and
  "brand_rules"; an empty list if you read them all.

You cannot take any action yourself. A person reviews your proposal.
"""

TOOL_NAMES = ["get_asn", "get_receipt", "get_brand_rules"]


@dataclass(frozen=True)
class ExceptionRecord:
    exception_number: str
    threepl_id: str
    brand_id: str
    asn_number: str | None
    receipt_number: str | None


def load_exception(conn: psycopg.Connection, exception_number: str | None) -> ExceptionRecord:
    """Read one open receiving shortage, or the oldest one if no number is given."""
    if exception_number is None:
        row = conn.execute(
            """
            SELECT exception_number, threepl_id, brand_id, asn_number, receipt_number
            FROM exceptions
            WHERE type = 'receiving_shortage' AND status = 'open'
            ORDER BY created_at, exception_number
            LIMIT 1
            """
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT exception_number, threepl_id, brand_id, asn_number, receipt_number
            FROM exceptions
            WHERE exception_number = %s AND type = 'receiving_shortage'
            """,
            (exception_number,),
        ).fetchone()
    if row is None:
        raise LookupError("No matching receiving exception was found.")
    return ExceptionRecord(*row)


def investigate(
    record: ExceptionRecord,
    model: Model,
    tools_conn: psycopg.Connection | AgentConnection,
    knowledge: KnowledgeBase | None = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    ledger: RunLedger | None = None,
    fault: tuple[str, Fault] | None = None,
) -> RunResult:
    """Run the receiving agent on one exception.

    knowledge: the knowledge base to search; None runs without retrieved knowledge.
    token_budget: the most each turn's context should be, estimated in tokens.
    ledger: the run ledger. With it, the run gets the 3PL's own limits and what is left of
        its monthly budget, and is recorded when it ends. Without it (tests), the default
        limits apply and nothing is recorded.
    fault: for the demo and tests only, a tool to make fail on purpose, for example
        ("get_receipt", "down"), to show error handling (component 6).
    """
    # The scope comes from the exception record, never from the model
    scope = RunScope(threepl_id=record.threepl_id, brand_id=record.brand_id)
    registry = ToolRegistry()
    for spec in warehouse_tools(tools_conn):
        registry.register(spec)

    context = ContextManager(
        # The knowledge search is locked to this run's scope, like the tools
        retrieve=knowledge.retriever(scope) if knowledge else None,
        summarize=model_summarizer(model),
        token_budget=token_budget,
    )
    task = (
        f"Investigate exception {record.exception_number}: a receiving shortage for brand "
        f"{record.brand_id} on ASN {record.asn_number} (receipt {record.receipt_number})."
    )
    tools = registry.bind(scope, TOOL_NAMES)
    if fault:
        tools = inject_fault(tools, *fault)
    # The limits come from the 3PL's settings; the harness only enforces them
    budget = ledger.budget_for(record.threepl_id) if ledger else Budget()

    started_at = datetime.now(UTC)
    result = run_agent(model, INSTRUCTIONS, task, tools, context=context, budget=budget)
    if ledger:
        ledger.record(
            result,
            threepl_id=record.threepl_id,
            brand_id=record.brand_id,
            agent="receiving",
            subject=record.exception_number,
            # Model clients name their model (ClaudeCodeModel.model); test fakes may not
            model=str(getattr(model, "model", type(model).__name__)),
            started_at=started_at,
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the receiving agent on one exception.")
    parser.add_argument("exception", nargs="?", help="e.g. EXC-000003; default: oldest open")
    parser.add_argument(
        "--context-budget",
        type=int,
        default=DEFAULT_TOKEN_BUDGET,
        help="most tokens per turn's context (estimated); set it low to see trimming",
    )
    parser.add_argument(
        "--fault",
        metavar="TOOL:KIND",
        help=f"demo only: make a tool fail on purpose; KIND is one of {', '.join(FAULTS)}",
    )
    args = parser.parse_args()
    fault = _parse_fault(parser, args.fault)
    # The answer can contain symbols such as the multiplication sign; Windows terminals default
    # to an older encoding that cannot print them
    sys.stdout.reconfigure(encoding="utf-8")
    # Retries and tool failures are logged (component 6); show them, marked as the log, and
    # send them to stdout so they appear in order with the rest
    logging.basicConfig(level=logging.WARNING, format="[log] %(message)s", stream=sys.stdout)

    model = ClaudeCodeModel()
    # The tools get a connection that reopens if it is lost (component 6)
    with connect_agent() as conn, AgentConnection() as tools_conn, connect_recorder() as rec:
        ledger = RunLedger(rec)
        record = load_exception(conn, args.exception)
        month = ledger.monthly(record.threepl_id)
        print(f"Investigating {record.exception_number} ({record.brand_id})...")
        print(f"Monthly AI budget: ${month.remaining_usd:.2f} of ${month.monthly_usd:.2f} left")
        if fault:
            print(f"Demo fault: {fault[0]} is {fault[1]}")
        print()
        knowledge = KnowledgeBase(conn, FastEmbedEmbedder())
        result = investigate(
            record, model, tools_conn, knowledge, args.context_budget, ledger, fault
        )

    print("Knowledge retrieved:")
    if result.knowledge_failed:
        print("   the knowledge search failed; the agent worked without it")
    for snippet in result.knowledge:
        print(f"   {snippet.source}")
    if not result.knowledge:
        print("   none (load it with: uv run python -m dockhand.knowledge --reset)")
    print()
    for entry in result.conversation:
        if isinstance(entry, ToolCall):
            print(f"-> {entry.tool} {json.dumps(entry.input)}")
        elif isinstance(entry, ToolResult) and entry.is_error:
            print(f"   ! {entry.output}")

    print("\nContext per turn (estimated tokens):")
    for report in result.context_reports:
        line = f"   turn {report.turn}: {report.full_tokens:,} full, {report.sent_tokens:,} sent"
        if report.results_trimmed:
            line += f", {report.results_trimmed} old results trimmed"
        if report.summarized:
            line += ", earlier turns summarized"
        if report.over_budget:
            line += ", over budget"
        print(line)

    print(f"\nStatus: {result.status} ({result.stop_reason}) after {result.turns} turns\n")
    if result.stop_reason == "wound_down":
        print("Answered on a last turn forced by the budget: may be incomplete.\n")
    print(result.answer or result.handoff)
    if result.findings is not None:
        print("\nFindings (structured, for checking):")
        print(json.dumps(result.findings, indent=2))
    print(
        f"\nUsed: {result.tokens:,} tokens, {result.seconds:.0f} s, "
        f"${result.cost_usd:.2f} API-equivalent (not billed)"
    )


def _parse_fault(parser: argparse.ArgumentParser, value: str | None) -> tuple[str, Fault] | None:
    if value is None:
        return None
    tool, _, kind = value.partition(":")
    if tool not in TOOL_NAMES or kind not in FAULTS:
        parser.error(f"--fault must be TOOL:KIND, TOOL one of {TOOL_NAMES}, KIND one of {FAULTS}")
    return tool, kind  # both checked above


if __name__ == "__main__":
    main()
