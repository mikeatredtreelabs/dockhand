"""Run the worker: carry out decisions made in the operations console, write the briefings
people ask for there, and route the questions brands ask in the brand portal (decisions
0020, 0021 and 0022).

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
from dockhand.harness.embeddings import FastEmbedEmbedder
from dockhand.harness.routing import ModelRouter
from dockhand.knowledge.store import KnowledgeBase
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse.db import AgentConnection, connect_actor, connect_agent, connect_recorder
from dockhand.worker.carry_on import (
    BriefingWritten,
    CarriedOut,
    QuestionRouted,
    carry_out_waiting,
    route_portal_questions,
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


def _report_question(done: QuestionRouted) -> None:
    if done.error:
        print(f"{done.message_number}: not routed ({done.error}); sent to a person", flush=True)
    elif done.outcome == "person":
        print(f"{done.message_number}: sent to a person", flush=True)
    else:
        print(f"{done.message_number}: handed to {done.agent}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m dockhand.worker")
    parser.add_argument("--once", action="store_true", help="carry out what is waiting, stop")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="[log] %(message)s", stream=sys.stdout)

    with (
        connect_recorder() as recorder,
        connect_agent() as knowledge_conn,
        AgentConnection() as reader,
        AgentConnection(connect_actor) as actor,
    ):
        if not try_lock(recorder):
            print("Another worker is already running.", file=sys.stderr)
            return 1
        queue = ApprovalQueue(recorder)
        model = ModelRouter()
        knowledge = KnowledgeBase(knowledge_conn, FastEmbedEmbedder())
        print("Worker started. Waiting for decisions from the console.", flush=True)
        while True:
            carry_out_waiting(queue, model, reader, actor, report=_report)
            write_requested_briefings(recorder, model, reader, report=_report_briefing)
            route_portal_questions(
                reader,
                RunLedger(recorder),
                ModelRouter,
                knowledge=knowledge,
                actor_conn=actor,
                approvals=queue,
                report=_report_question,
                checker=ModelRouter,  # the input screen and the reply checker (0039)
            )
            if args.once:
                return 0
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    sys.exit(main())
