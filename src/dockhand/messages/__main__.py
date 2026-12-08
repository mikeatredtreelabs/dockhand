"""List messages and how each was routed, or route one with the supervisor (component 10).

    uv run python -m dockhand.messages                   # recent messages and their routes
    uv run python -m dockhand.messages route             # route the oldest unrouted message
    uv run python -m dockhand.messages route MSG-000004  # route a specific one

The simulator writes messages (python -m dockhand.warehouse --steps 24). Routing runs the
supervisor, and, if it hands the message off, the specialist for the exception, which may
act or pause for a person's approval like any specialist run.
"""

import argparse
import logging
import sys

from dockhand.agents.common import print_result
from dockhand.approvals.store import ApprovalQueue
from dockhand.harness.embeddings import FastEmbedEmbedder
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.knowledge.store import KnowledgeBase
from dockhand.messages.route import RoutingError, route_message
from dockhand.messages.store import all_routes, list_messages, load_message, oldest_unrouted
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AgentConnection, connect_actor, connect_agent, connect_recorder


def main() -> None:
    parser = argparse.ArgumentParser(description="List or route messages.")
    commands = parser.add_subparsers(dest="command")
    route = commands.add_parser("route", help="route one message with the supervisor")
    route.add_argument("message", nargs="?", help="e.g. MSG-000004; default: oldest unrouted")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="[log] %(message)s", stream=sys.stdout)

    if args.command == "route":
        route_one(args.message)
        return
    with connect_agent() as reader, connect_recorder() as recorder:
        show(reader, recorder)


def show(reader, recorder) -> None:
    routes = all_routes(recorder, catalog.THREEPL_ID)
    messages = list_messages(reader)
    if not messages:
        print(
            "No messages yet. The simulator writes some: "
            "uv run python -m dockhand.warehouse --steps 24"
        )
    for message in messages:
        sender = message.brand_id if message.sender == "brand" else "floor staff"
        print(f"{message.message_number}  {message.received_at:%Y-%m-%d %H:%M}  {sender}")
        print(f"   {message.body}")
        route = routes.get(message.message_number)
        if route is None:
            print("   not routed yet")
        elif route.outcome == "person":
            print(f"   -> a person: {route.reason}")
        else:
            started = f", run {route.child_run_id}" if route.child_run_id else ", not started"
            print(f"   -> {route.agent} on {route.exception_number}{started}: {route.brief}")


def route_one(message_number: str | None) -> None:
    with (
        connect_agent() as conn,
        AgentConnection() as reader,
        AgentConnection(connect_actor) as actor_conn,
        connect_recorder() as recorder,
    ):
        ledger = RunLedger(recorder)
        try:
            message = (
                load_message(reader, message_number)
                if message_number
                else oldest_unrouted(reader, recorder)
            )
        except LookupError as error:
            sys.exit(str(error))
        month = ledger.monthly(message.threepl_id)
        print(f"Routing {message.message_number}: {message.body}")
        print(f"Monthly AI budget: ${month.remaining_usd:.2f} of ${month.monthly_usd:.2f} left\n")
        try:
            routed = route_message(
                message,
                ClaudeCodeModel,
                reader,
                ledger,
                knowledge=KnowledgeBase(conn, FastEmbedEmbedder()),
                actor_conn=actor_conn,
                approvals=ApprovalQueue(recorder),
            )
        except RoutingError as error:
            sys.exit(str(error))

    s = routed.supervisor
    print(
        f"Supervisor: {s.status} ({s.stop_reason}) after {s.turns} turns, "
        f"${s.cost_usd:.2f} API-equivalent. Trace: uv run python -m dockhand.events trace "
        f"{s.run_id}"
    )
    route = routed.route
    if route.outcome == "person":
        print(f"Sent to a person: {route.reason}")
        return
    print(f"Handed to the {route.agent} agent on {route.exception_number}: {route.brief}")
    if routed.specialist is None:
        print("The specialist did not start: the exception is no longer open, or not the sender's.")
        return
    print()
    print_result(routed.specialist)


if __name__ == "__main__":
    main()
