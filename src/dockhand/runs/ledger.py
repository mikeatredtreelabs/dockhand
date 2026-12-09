"""The run ledger: each 3PL's AI budget, and a record of every agent run's cost.

Before a run: read the 3PL's limits and add up what its runs have cost since the start of
the month, and give the harness a `Budget` with both. After a run: add one row saying how
it ended and what it used. A run that pauses for a person (component 9) gets a row for each
part: the part before the pause, and the part after the decision, which has its own
smaller limits.

This uses the `dockhand_recorder` database user, which can add and read run rows but not
change or delete them.

Known limit: two runs starting at the same moment both see the same remaining budget, so
the month can be overspent by up to one run's limit. Reserving a run's limit when it starts
would close that gap; with one run at a time in the demo it is not needed yet.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from dockhand.harness.budgets import Budget, RunLimits
from dockhand.harness.loop import RunResult
from dockhand.tenancy import ensure_tenancy

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def reset_runs(conn: psycopg.Connection, budgets: dict[str, tuple[float, RunLimits]]) -> None:
    """Drop and recreate Dockhand's run tables, then set each 3PL's budget.

    budgets: 3PL id -> (monthly dollars, per-run limits).
    """
    with conn.transaction():
        ensure_tenancy(conn)
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        for threepl_id, (monthly_usd, limits) in budgets.items():
            conn.execute(
                """
                INSERT INTO dockhand.ai_budgets (threepl_id, monthly_usd, run_max_turns,
                                                 run_max_tokens, run_max_usd, run_max_seconds)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    threepl_id,
                    monthly_usd,
                    limits.max_turns,
                    limits.max_tokens,
                    limits.max_cost_usd,
                    limits.max_seconds,
                ),
            )


@dataclass(frozen=True)
class MonthlyBudget:
    threepl_id: str
    monthly_usd: float
    spent_usd: float  # this calendar month (UTC), API-equivalent dollars

    @property
    def remaining_usd(self) -> float:
        return max(0.0, self.monthly_usd - self.spent_usd)


@dataclass
class RunLedger:
    """Reads budgets and records runs. Give it a `connect_recorder()` connection."""

    conn: psycopg.Connection

    def limits(self, threepl_id: str) -> RunLimits:
        """The 3PL's per-run limits. A 3PL without a budget row cannot start runs."""
        row = self._budget_row(threepl_id)
        return RunLimits(
            max_turns=row[1], max_tokens=row[2], max_cost_usd=float(row[3]), max_seconds=row[4]
        )

    def monthly(self, threepl_id: str, now: datetime | None = None) -> MonthlyBudget:
        """The 3PL's monthly budget and what its runs have spent this month."""
        now = now or datetime.now(UTC)
        month_start = now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        monthly_usd = float(self._budget_row(threepl_id)[0])
        spent = self.conn.execute(
            """
            SELECT coalesce(sum(cost_usd), 0)
            FROM dockhand.agent_runs
            WHERE threepl_id = %s AND started_at >= %s
            """,
            (threepl_id, month_start),
        ).fetchone()[0]
        return MonthlyBudget(threepl_id, monthly_usd, float(spent))

    def budget_for(self, threepl_id: str, limits: RunLimits | None = None) -> Budget:
        """A fresh `Budget` for one run (or part of one): the 3PL's limits unless others are
        given, capped by what is left this month."""
        return Budget(
            limits=limits or self.limits(threepl_id),
            monthly_remaining_usd=self.monthly(threepl_id).remaining_usd,
        )

    def resume_limits(self, threepl_id: str) -> RunLimits:
        """What a run gets to finish after a person decides on a held action (component 9)."""
        row = self.conn.execute(
            """
            SELECT resume_max_turns, resume_max_tokens, resume_max_usd, resume_max_seconds
            FROM dockhand.ai_budgets
            WHERE threepl_id = %s
            """,
            (threepl_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"No AI budget is set for 3PL {threepl_id}; it cannot start runs.")
        return RunLimits(
            max_turns=row[0], max_tokens=row[1], max_cost_usd=float(row[2]), max_seconds=row[3]
        )

    def record(
        self,
        result: RunResult,
        *,
        threepl_id: str,
        brand_id: str | None,
        agent: str,
        subject: str,
        model: str,
        started_at: datetime,
    ) -> None:
        """Add one row for a finished run, or one part of a run."""
        self.conn.execute(
            """
            INSERT INTO dockhand.agent_runs (run_id, part, threepl_id, brand_id, agent,
                                             subject, model, started_at, ended_at, status,
                                             stop_reason, turns, tokens, cost_usd)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                result.run_id or None,
                result.part,
                threepl_id,
                brand_id,
                agent,
                subject,
                model,
                started_at,
                datetime.now(UTC),
                result.status,
                result.stop_reason,
                result.turns,
                result.tokens,
                result.cost_usd,
            ),
        )

    def _budget_row(self, threepl_id: str) -> tuple:
        row = self.conn.execute(
            """
            SELECT monthly_usd, run_max_turns, run_max_tokens, run_max_usd, run_max_seconds
            FROM dockhand.ai_budgets
            WHERE threepl_id = %s
            """,
            (threepl_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"No AI budget is set for 3PL {threepl_id}; it cannot start runs.")
        return row
