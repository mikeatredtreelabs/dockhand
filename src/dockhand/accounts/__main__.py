"""Manage Dockhand's users from the command line.

    python -m dockhand.accounts --reset     delete every user, then add the demo users
    python -m dockhand.accounts             list users
    python -m dockhand.accounts add EMAIL --name NAME --threepl ID --role ROLE [--brand ID]
    python -m dockhand.accounts disable EMAIL
    python -m dockhand.accounts token create EMAIL --label LABEL [--days N]
    python -m dockhand.accounts token list
    python -m dockhand.accounts token revoke TOK-...

The demo users' password comes from DEMO_USER_PASSWORD (.env). `add` asks for a password
without showing it. `token create` prints a personal access token for the MCP server once
(decision 0030); it is never stored or shown again. These are setup commands and run as the
development database user.
"""

import argparse
import getpass
import os
import sys
from datetime import timedelta

from dockhand.accounts.demo import DEMO_USERS
from dockhand.accounts.passwords import WeakPassword, check_strength
from dockhand.accounts.roles import ROLES
from dockhand.accounts.store import add_user, disable_user, list_users, reset_accounts
from dockhand.accounts.tokens import TOKEN_LIFETIME, create_token, list_tokens, revoke_token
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
    token = sub.add_parser("token", help="personal access tokens for the MCP server")
    token_sub = token.add_subparsers(dest="action", required=True)
    make = token_sub.add_parser("create", help="make a token, shown once")
    make.add_argument("email")
    make.add_argument("--label", required=True, help="where it will be used, e.g. 'my laptop'")
    make.add_argument("--days", type=int, default=TOKEN_LIFETIME.days)
    token_sub.add_parser("list", help="list tokens (never the tokens themselves)")
    revoke = token_sub.add_parser("revoke", help="stop a token working")
    revoke.add_argument("token_number")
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
        elif args.command == "token":
            return _token_command(conn, args)
        for number, email, _name, threepl, brand, role, disabled in list_users(conn):
            status = " (disabled)" if disabled else ""
            print(f"{number}  {threepl:<13} {role:<16} {brand or '-':<13} {email}{status}")
    return 0


def _token_command(conn, args) -> int:
    if args.action == "create":
        try:
            number, token = create_token(conn, args.email, args.label, timedelta(days=args.days))
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"Made {number}. The token is shown this once; keep it somewhere safe:")
        print(token)
        return 0
    if args.action == "revoke":
        if not revoke_token(conn, args.token_number):
            print("No token with that number still in use.", file=sys.stderr)
            return 1
        print("Revoked. It stops working at once.")
        return 0
    for t in list_tokens(conn):
        if t.revoked_at:
            state = "revoked"
        else:
            state = f"expires {t.expires_at:%Y-%m-%d}"
        used = f"last used {t.last_used_at:%Y-%m-%d %H:%M}" if t.last_used_at else "never used"
        print(f"{t.token_number}  {t.email:<28} {t.label:<20} {state:<18} {used}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
