"""Manage Dockhand's users from the command line.

    python -m dockhand.accounts --reset     delete every user, then add the demo users
    python -m dockhand.accounts             list users
    python -m dockhand.accounts add EMAIL --name NAME --threepl ID --role ROLE [--brand ID]
    python -m dockhand.accounts disable EMAIL

The demo users' password comes from DEMO_USER_PASSWORD (.env). `add` asks for a password
without showing it. These are setup commands and run as the development database user.
"""

import argparse
import getpass
import os
import sys

from dockhand.accounts.demo import DEMO_USERS
from dockhand.accounts.passwords import WeakPassword, check_strength
from dockhand.accounts.roles import ROLES
from dockhand.accounts.store import add_user, disable_user, list_users, reset_accounts
from dockhand.warehouse.db import connect


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m dockhand.accounts")
    parser.add_argument("--reset", action="store_true", help="delete all users, add the demo")
    sub = parser.add_subparsers(dest="command")
    add = sub.add_parser("add", help="add a user")
    add.add_argument("email")
    add.add_argument("--name", required=True)
    add.add_argument("--threepl", required=True)
    add.add_argument("--role", required=True, choices=ROLES)
    add.add_argument("--brand")
    disable = sub.add_parser("disable", help="stop a user signing in")
    disable.add_argument("email")
    args = parser.parse_args()

    with connect() as conn:
        if args.reset:
            password = os.environ.get("DEMO_USER_PASSWORD", "")
            try:
                check_strength(password)
            except WeakPassword as error:
                print(
                    f"Set DEMO_USER_PASSWORD first (in .env, run with uv run --env-file .env). "
                    f"{error}",
                    file=sys.stderr,
                )
                return 1
            reset_accounts(conn)
            for email, name, threepl, role, brand in DEMO_USERS:
                add_user(
                    conn,
                    email=email,
                    name=name,
                    password=password,
                    threepl_id=threepl,
                    role=role,
                    brand_id=brand,
                )
            print(f"Added {len(DEMO_USERS)} demo users (password: DEMO_USER_PASSWORD).")
        elif args.command == "add":
            password = getpass.getpass("Password: ")
            if password != getpass.getpass("Again: "):
                print("The passwords do not match.", file=sys.stderr)
                return 1
            try:
                number = add_user(
                    conn,
                    email=args.email,
                    name=args.name,
                    password=password,
                    threepl_id=args.threepl,
                    role=args.role,
                    brand_id=args.brand,
                )
            except ValueError as error:
                print(error, file=sys.stderr)
                return 1
            print(f"Added {number}.")
            return 0
        elif args.command == "disable":
            if not disable_user(conn, args.email):
                print("No active user with that email.", file=sys.stderr)
                return 1
            print("Disabled. Their sessions have ended.")
            return 0
        for number, email, _name, threepl, brand, role, disabled in list_users(conn):
            status = " (disabled)" if disabled else ""
            print(f"{number}  {threepl:<13} {role:<16} {brand or '-':<13} {email}{status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
