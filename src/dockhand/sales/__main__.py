"""Demo requests and setting up 3PLs, from the command line (decision 0024).

    python -m dockhand.sales --reset             recreate the sales tables (deletes requests)
    python -m dockhand.sales                     list demo requests, newest first
    python -m dockhand.sales show DRQ-000001     one request in full, with its message
    python -m dockhand.sales setup DRQ-000001 --id NEW-3PL-ID
                                                 set up a 3PL and its first admin from it

These are the owner's setup commands and run as the development database user. `setup`
prints the admin's temporary password once: pass it on privately.
"""

import argparse
import sys
from datetime import UTC, datetime

from dockhand.sales.store import list_requests, reset_sales, set_up_threepl
from dockhand.warehouse.db import connect


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m dockhand.sales")
    parser.add_argument("--reset", action="store_true", help="recreate the sales tables")
    sub = parser.add_subparsers(dest="command")
    show = sub.add_parser("show", help="one request in full")
    show.add_argument("request_number")
    setup = sub.add_parser("setup", help="set up a 3PL from a request")
    setup.add_argument("request_number")
    setup.add_argument("--id", required=True, help="the new 3PL's id, e.g. lakeside-logistics")
    args = parser.parse_args()
    today = datetime.now(UTC).date()

    with connect() as conn:
        if args.reset:
            reset_sales(conn, today)
            print("Sales tables recreated; the demo 3PLs are on the Starter plan.")
            return 0
        if args.command == "setup":
            try:
                user_number, password = set_up_threepl(conn, args.request_number, args.id, today)
            except ValueError as error:
                print(error, file=sys.stderr)
                return 1
            print(f"Set up {args.id} with its first admin, {user_number}.")
            print(f"Temporary password (shown once; they must change it): {password}")
            return 0
        requests = list_requests(conn)
        if args.command == "show":
            found = [r for r in requests if r.request_number == args.request_number]
            if not found:
                print(f"No demo request {args.request_number}.", file=sys.stderr)
                return 1
            r = found[0]
            print(f"{r.request_number}  {r.requested_at:%Y-%m-%d %H:%M} UTC")
            print(f"{r.name} <{r.email}>, {r.company}, {r.warehouses} warehouse(s)")
            print(f"Set up as: {r.threepl_id}" if r.threepl_id else "Not set up yet")
            print(f"\n{r.message or '(no message)'}")
            return 0
        if not requests:
            print("No demo requests yet.")
        for r in requests:
            state = f"set up as {r.threepl_id}" if r.threepl_id else "waiting"
            print(f"{r.request_number}  {r.requested_at:%Y-%m-%d}  {r.company:<30.30}  "
                  f"{r.warehouses:>2} wh  {state}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
