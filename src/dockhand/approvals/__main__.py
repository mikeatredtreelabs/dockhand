"""See and decide the tool calls held for a person's approval (component 7).

    uv run python -m dockhand.approvals --reset          # demo settings, empty queue
    uv run python -m dockhand.approvals                  # every request, newest first
    uv run python -m dockhand.approvals approve APR-000001 --by "Dana Ruiz" --note "Recount ok"
    uv run python -m dockhand.approvals reject APR-000002 --by "Dana Ruiz" --note "Found it"

Approving runs exactly the call the agent asked for, through the same tool code, as the
dockhand_actor user. Who may approve is not checked yet: sign-in and roles come in Phase 5,
so the name is recorded as typed.

Since component 9, deciding also carries on the run that is paused on the request: the
agent is told the decision and writes its final answer (agents/resume.py). That makes a
model call, so it takes a few seconds.
"""

import argparse
import logging
import sys

from dockhand.agents.common import print_result
from dockhand.agents.resume import ResumeError, decide
from dockhand.approvals.demo import DEMO_SETTINGS
from dockhand.approvals.store import (
    ApprovalError,
    ApprovalQueue,
    ApprovalRequest,
    describe_input,
    load_settings,
    reset_approvals,
)
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AgentConnection, connect, connect_actor, connect_recorder


def main() -> None:
    parser = argparse.ArgumentParser(description="See and decide held tool calls.")
    parser.add_argument("--reset", action="store_true", help="demo settings, empty queue")
    commands = parser.add_subparsers(dest="command")
    for name in ("approve", "reject"):
        command = commands.add_parser(name, help=f"{name} a pending request")
        command.add_argument("approval_number", help="e.g. APR-000001")
        command.add_argument("--by", required=True, help="who decides (recorded as typed)")
        command.add_argument("--note", default="", help="why")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.reset:
        # Creating tables is setup, so it uses the development user
        with connect() as conn:
            reset_approvals(conn, {catalog.THREEPL_ID: DEMO_SETTINGS})
        print("Approval queue emptied; demo settings loaded.")

    with connect_recorder() as rec:
        queue = ApprovalQueue(rec)
        if args.command in ("approve", "reject"):
            logging.basicConfig(
                level=logging.WARNING, format="[log] %(message)s", stream=sys.stdout
            )
            decision = "approved" if args.command == "approve" else "rejected"
            try:
                with AgentConnection() as reader, AgentConnection(connect_actor) as actor:
                    outcome, resumed = decide(
                        queue,
                        args.approval_number,
                        decision,
                        args.by,
                        args.note,
                        ClaudeCodeModel(),
                        reader,
                        actor,
                    )
            except (ApprovalError, ResumeError) as error:
                sys.exit(f"Not done: {error}")
            if outcome is not None:
                print(f"Approved {args.approval_number}. The action ran:\n   {outcome}")
            else:
                print(f"Rejected {args.approval_number}. Nothing ran.")
            if resumed is None:
                print("No paused run is waiting on this request, so nothing else happens.")
            else:
                print(f"\nRun {resumed.run_id} carried on:\n")
                print_result(resumed)
            return
        settings = load_settings(rec, catalog.THREEPL_ID)
        print(_describe_settings(settings))
        requests = queue.list_requests()
    if not requests:
        print("No approval requests.")
    for request in requests:
        print(_describe(request))


def _describe_settings(settings) -> str:
    on = ", ".join(sorted(settings.enabled_actions)) or "none"
    limits = ", ".join(
        f"{name} ${cents / 100:,.2f}" for name, cents in sorted(settings.limits_cents.items())
    )
    return f"{catalog.THREEPL_NAME}: actions on: {on}; limits: {limits or 'none'}\n"


def _describe(request: ApprovalRequest) -> str:
    value = "" if request.value_cents is None else f"  ${request.value_cents / 100:,.2f}"
    lines = [
        f"{request.approval_number}  {request.status:<8}  {request.brand_id}  "
        f"{request.tool}{value}  ({request.agent} agent, {request.subject})",
        f"    asked for: {describe_input(request.tool_input)}",
        f"    held because: {request.reason}",
    ]
    if request.decision:
        note = f": {request.note}" if request.note else ""
        lines.append(f"    {request.decision} by {request.decided_by}{note}")
    if request.result:
        lines.append(f"    result: {request.result}")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
