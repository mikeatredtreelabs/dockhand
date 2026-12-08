"""Set up the run ledger, or show this month's AI spending.

uv run python -m dockhand.runs --reset     # delete run records, set the demo budget
uv run python -m dockhand.runs             # this month's spending and recent runs
"""

import argparse

from dockhand.harness.budgets import RunLimits
from dockhand.runs.ledger import RunLedger, reset_runs
from dockhand.warehouse import catalog
from dockhand.warehouse.db import connect, connect_recorder

# The demo 3PL's budget (decision 0005). Each 3PL will set its own in Phase 5.
DEMO_MONTHLY_USD = 5.00
DEMO_RUN_LIMITS = RunLimits()


def main() -> None:
    parser = argparse.ArgumentParser(description="Set up or show the run ledger.")
    parser.add_argument("--reset", action="store_true", help="delete all run records")
    args = parser.parse_args()

    if args.reset:
        # Creating tables is setup, so it uses the development user
        with connect() as conn:
            reset_runs(conn, {catalog.THREEPL_ID: (DEMO_MONTHLY_USD, DEMO_RUN_LIMITS)})
        print(f"Run ledger reset. {catalog.THREEPL_NAME}: ${DEMO_MONTHLY_USD:.2f} a month.")

    with connect_recorder() as conn:
        ledger = RunLedger(conn)
        month = ledger.monthly(catalog.THREEPL_ID)
        limits = ledger.limits(catalog.THREEPL_ID)
        print(
            f"{catalog.THREEPL_NAME}: ${month.spent_usd:.2f} of ${month.monthly_usd:.2f} used "
            f"this month (${month.remaining_usd:.2f} left, API-equivalent)."
        )
        print(
            f"Per run: {limits.max_turns} turns, {limits.max_tokens:,} tokens, "
            f"${limits.max_cost_usd:.2f}, {limits.max_seconds:.0f} s."
        )
        rows = conn.execute(
            """
            SELECT started_at, subject, status, stop_reason, turns, cost_usd
            FROM dockhand.agent_runs
            WHERE threepl_id = %s
            ORDER BY started_at DESC
            LIMIT 10
            """,
            (catalog.THREEPL_ID,),
        ).fetchall()
    for started, subject, status, reason, turns, cost in rows:
        when = f"{started:%Y-%m-%d %H:%M}"
        print(f"  {when}  {subject}  {status} ({reason}), {turns} turns, ${cost:.2f}")


if __name__ == "__main__":
    main()
