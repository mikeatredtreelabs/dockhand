"""Set up the run ledger, show this month's AI spending, or carry on a crashed run.

uv run python -m dockhand.runs --reset          # delete run records, set the demo budget
uv run python -m dockhand.runs                  # spending, recent runs, unfinished runs
uv run python -m dockhand.runs resume R-...     # carry on a run that crashed (component 9)
"""

import argparse
import logging
import sys

from dockhand.agents.common import print_result
from dockhand.agents.resume import ResumeError, after_crash, is_stuck
from dockhand.briefing.store import reset_briefings
from dockhand.harness.budgets import RunLimits
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.messages.store import reset_messages
from dockhand.runs.checkpoints import CheckpointStore
from dockhand.runs.ledger import RunLedger, reset_runs
from dockhand.warehouse import catalog
from dockhand.warehouse.db import (
    AgentConnection,
    connect,
    connect_actor,
    connect_recorder,
)

# The demo 3PL's budget (decision 0005). Each 3PL will set its own in Phase 5. What a run
# gets after a person's decision (decision 0013) uses the table's defaults.
DEMO_MONTHLY_USD = 5.00
DEMO_RUN_LIMITS = RunLimits()


def main() -> None:
    parser = argparse.ArgumentParser(description="Set up or show the run ledger.")
    parser.add_argument("--reset", action="store_true", help="delete all run records")
    commands = parser.add_subparsers(dest="command")
    resume = commands.add_parser("resume", help="carry on a run that crashed")
    resume.add_argument("run_id", help="e.g. R-3f9a1c2e7b04")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.reset:
        # Creating tables is setup, so it uses the development user
        with connect() as conn:
            reset_runs(conn, {catalog.THREEPL_ID: (DEMO_MONTHLY_USD, DEMO_RUN_LIMITS)})
            # The ledger's reset drops the whole dockhand schema; put the message and
            # briefing tables back
            reset_messages(conn)
            reset_briefings(conn)
        print(f"Run ledger reset. {catalog.THREEPL_NAME}: ${DEMO_MONTHLY_USD:.2f} a month.")

    if args.command == "resume":
        resume_crashed(args.run_id)
        return

    with connect_recorder() as conn:
        show(conn)


def show(conn) -> None:
    ledger = RunLedger(conn)
    month = ledger.monthly(catalog.THREEPL_ID)
    limits = ledger.limits(catalog.THREEPL_ID)
    after = ledger.resume_limits(catalog.THREEPL_ID)
    print(
        f"{catalog.THREEPL_NAME}: ${month.spent_usd:.2f} of ${month.monthly_usd:.2f} used "
        f"this month (${month.remaining_usd:.2f} left, API-equivalent)."
    )
    print(
        f"Per run: {limits.max_turns} turns, {limits.max_tokens:,} tokens, "
        f"${limits.max_cost_usd:.2f}, {limits.max_seconds:.0f} s. After a person's decision: "
        f"{after.max_turns} turns, ${after.max_cost_usd:.2f}."
    )
    rows = conn.execute(
        """
        SELECT started_at, subject, part, status, stop_reason, turns, cost_usd
        FROM dockhand.agent_runs
        WHERE threepl_id = %s
        ORDER BY started_at DESC
        LIMIT 10
        """,
        (catalog.THREEPL_ID,),
    ).fetchall()
    for started, subject, part, status, reason, turns, cost in rows:
        when = f"{started:%Y-%m-%d %H:%M}"
        which = f" part {part}" if part > 1 else ""
        print(f"  {when}  {subject}{which}  {status} ({reason}), {turns} turns, ${cost:.2f}")

    # Component 9: runs that have not finished
    unfinished = CheckpointStore(conn).unfinished(catalog.THREEPL_ID)
    if unfinished:
        print("\nUnfinished runs:")
    for saved in unfinished:
        state = saved.state
        if state.status == "paused":
            what = f"waiting for a person's decision on {state.approval_number}"
        elif is_stuck(saved):
            what = (
                f"stopped partway (crashed?): uv run python -m dockhand.runs resume {state.run_id}"
            )
        else:
            what = "running"
        print(f"  {state.run_id}  {saved.agent}  {saved.subject}  {what}")


def resume_crashed(run_id: str) -> None:
    logging.basicConfig(level=logging.WARNING, format="[log] %(message)s", stream=sys.stdout)
    with (
        connect_recorder() as rec,
        AgentConnection() as reader,
        AgentConnection(connect_actor) as actor,
    ):
        try:
            result = after_crash(run_id, ClaudeCodeModel(), reader, actor, rec)
        except ResumeError as error:
            sys.exit(f"Not done: {error}")
    print(f"Run {run_id} carried on after a crash:\n")
    print_result(result)


if __name__ == "__main__":
    main()
