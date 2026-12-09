"""Write today's operations briefing, or list the saved ones (decision 0018).

    uv run python -m dockhand.briefing            # write and save a briefing
    uv run python -m dockhand.briefing --list     # the saved briefings, newest first
    uv run python -m dockhand.briefing --show BRF-000001
    uv run python -m dockhand.briefing --reset    # delete every saved briefing

Writing one runs the briefing agent on the demo 3PL: two read-only tools, then the text.
It costs a few cents (API-equivalent) of the 3PL's monthly AI budget.
"""

import argparse
import json
import logging
import sys

from dockhand.agents.common import print_result
from dockhand.briefing.store import list_briefings, reset_briefings, write_briefing
from dockhand.harness.model_client import ClaudeCodeModel
from dockhand.runs.ledger import RunLedger
from dockhand.warehouse import catalog
from dockhand.warehouse.db import AgentConnection, connect, connect_recorder


def main() -> None:
    parser = argparse.ArgumentParser(description="Write or list operations briefings.")
    parser.add_argument("--list", action="store_true", help="list the saved briefings")
    parser.add_argument("--show", metavar="BRF-...", help="print one saved briefing")
    parser.add_argument("--reset", action="store_true", help="delete every saved briefing")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, format="[log] %(message)s", stream=sys.stdout)

    if args.reset:
        # Creating tables is setup, so it uses the development user
        with connect() as conn:
            reset_briefings(conn)
        print("Briefings reset: none saved.")
        return
    if args.list or args.show:
        with connect_recorder() as recorder:
            show(recorder, args.show)
        return

    with AgentConnection() as tools_conn, connect_recorder() as recorder:
        ledger = RunLedger(recorder)
        month = ledger.monthly(catalog.THREEPL_ID)
        print(f"Writing the briefing for {catalog.THREEPL_NAME}...")
        print(f"Monthly AI budget: ${month.remaining_usd:.2f} of ${month.monthly_usd:.2f} left\n")
        result, number = write_briefing(catalog.THREEPL_ID, ClaudeCodeModel(), tools_conn, ledger)
    print_result(result)
    if number:
        print(f"\nSaved as {number}. Show it: uv run python -m dockhand.briefing --show {number}")
    else:
        print("\nNot saved: the run did not finish with a briefing.")


def show(recorder, number: str | None) -> None:
    briefings = list_briefings(recorder, catalog.THREEPL_ID, limit=50 if number else 10)
    if number:
        match = [b for b in briefings if b.briefing_number == number]
        if not match:
            print(f"No saved briefing {number} (only the newest 50 are searched).")
            return
        b = match[0]
        print(f"{b.briefing_number}, written {b.written_at:%Y-%m-%d %H:%M} UTC, run {b.run_id}\n")
        print(b.body)
        print("\nFigures counted by code:")
        print(json.dumps(b.figures, indent=2))
        return
    if not briefings:
        print("No briefings saved yet. Write one: uv run python -m dockhand.briefing")
        return
    for b in briefings:
        as_of = b.figures.get("get_open_exceptions", {}).get("as_of", "unknown time")
        print(f"{b.briefing_number}  written {b.written_at:%Y-%m-%d %H:%M} UTC  as of {as_of}")


if __name__ == "__main__":
    main()
