"""Saved run state (component 9): where the loop's checkpoints go, and reading them back.

The harness hands this store a `RunState` after every step (harness/state.py). Each one is
a new row, never a change to an old one, written by the `dockhand_recorder` user, which can
add and read rows but not change or delete them. The newest row of a run is its state.

A run's 3PL, brand, agent and exception are saved in their own columns, set by the code
that started the run from the exception record, never by the model.
"""

from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

from dockhand.harness.state import Checkpoint, RunState


@dataclass(frozen=True)
class SavedRun:
    """A run's newest checkpoint, with whose run it is."""

    state: RunState
    threepl_id: str
    brand_id: str | None
    agent: str
    subject: str
    model: str
    saved_at: datetime


class CheckpointStore:
    """Checkpoints, through the recorder user's connection."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def saver(
        self, threepl_id: str, brand_id: str | None, agent: str, subject: str, model: str
    ) -> Checkpoint:
        """The loop's checkpoint function for one run."""

        def save(state: RunState) -> None:
            self.save(state, threepl_id, brand_id, agent, subject, model)

        return save

    def save(
        self,
        state: RunState,
        threepl_id: str,
        brand_id: str | None,
        agent: str,
        subject: str,
        model: str,
    ) -> None:
        """Add one checkpoint. Raises psycopg.errors.UniqueViolation if this step of this
        part was already saved, which is how a second resume of the same run is refused."""
        self.conn.execute(
            """
            INSERT INTO dockhand.run_checkpoints (run_id, part, step, threepl_id, brand_id,
                                                  agent, subject, model, status, state)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                state.run_id,
                state.part,
                state.step,
                threepl_id,
                brand_id,
                agent,
                subject,
                model,
                state.status,
                Jsonb(state.to_json()),
            ),
        )

    def latest(self, run_id: str) -> SavedRun | None:
        """The run's newest checkpoint, or None if it has none."""
        row = self.conn.execute(
            """
            SELECT state, threepl_id, brand_id, agent, subject, model, saved_at
            FROM dockhand.run_checkpoints
            WHERE run_id = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            (run_id,),
        ).fetchone()
        return _saved(row) if row else None

    def unfinished(self, threepl_id: str) -> list[SavedRun]:
        """Runs whose newest checkpoint is not "ended": paused, running, or crashed."""
        rows = self.conn.execute(
            """
            SELECT state, threepl_id, brand_id, agent, subject, model, saved_at
            FROM (
                SELECT DISTINCT ON (run_id) *
                FROM dockhand.run_checkpoints
                WHERE threepl_id = %s
                ORDER BY run_id, id DESC
            ) newest
            WHERE status <> 'ended'
            ORDER BY saved_at
            """,
            (threepl_id,),
        ).fetchall()
        return [_saved(row) for row in rows]


def _saved(row: tuple) -> SavedRun:
    state, threepl_id, brand_id, agent, subject, model, saved_at = row
    return SavedRun(
        RunState.from_json(state), threepl_id, brand_id, agent, subject, model, saved_at
    )
