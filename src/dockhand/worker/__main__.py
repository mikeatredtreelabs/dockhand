"""Run the worker: carry out decisions made in the operations console, and write the
briefings people ask for there (decisions 0020 and 0021).

    uv run --env-file .env python -m dockhand.worker          # keep checking every 5 seconds
    uv run --env-file .env python -m dockhand.worker --once   # carry out what is waiting, then stop

Resuming a run calls the model (on the subscription in development), so each decision
takes a few seconds. Only one worker can run at a time.
"""

import argparse
import logging
import sys
import time

from dockhand.approvals.store import ApprovalQueue
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.warehouse.db import AgentConnection, connect_actor, connect_recorder
from dockhand.worker.carry_on import (
    BriefingWritten,
    CarriedOut,
    carry_out_waiting,
    try_lock,
    write_requested_briefings,
)

POLL_SECONDS = 5


def _report(done: CarriedOut) -> None:
    if done.error:
        print(f"{done.approval_number}: not carried out ({done.error})", flush=True)
        return
    ran = " The action ran." if done.outcome is not None else ""
    run = (
        f" Run {done.resumed.run_id} carried on: {done.resumed.status}."
        if done.resumed
        else " No paused run was waiting on it."
    )
    print(f"{done.approval_number}:{ran}{run}", flush=True)


def _report_briefing(done: BriefingWritten) -> None:
    print(f"{done.request_number}: {done.result}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m dockhand.worker")
    parser.add_argument("--once", action="store_true", help="carry out what is waiting, stop")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="[log] %(message)s", stream=sys.stdout)

    with (
        connect_recorder() as recorder,
        AgentConnection() as reader,
        AgentConnection(connect_actor) as actor,
    ):
        if not try_lock(recorder):
            print("Another worker is already running.", file=sys.stderr)
            return 1
        queue = ApprovalQueue(recorder)
        model = ClaudeCodeModel()
        print("Worker started. Waiting for decisions from the console.", flush=True)
        while True:
            carry_out_waiting(queue, model, reader, actor, report=_report)
            write_requested_briefings(recorder, model, reader, report=_report_briefing)
            if args.once:
                return 0
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    sys.exit(main())
