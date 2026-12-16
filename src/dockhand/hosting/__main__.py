"""Set up the hosted live demo's database (Phase 5 step 7, decision 0026).

    uv run --env-file .env python -m dockhand.hosting roles
    uv run --env-file .env python -m dockhand.hosting load --replace
    uv run --env-file .env python -m dockhand.hosting mcp-tables

Both read HOSTED_OWNER_URL: the hosted database's owner connection (Neon's direct, not
pooled, connection string), kept in .env and never printed.

- roles: creates Dockhand's database users on the hosted database, each with a new random
  password, and writes the web app's six connection strings to .env.hosted (git-ignored),
  to copy into Vercel. The agent, actor and recorder users exist only so the copied grants
  and policies can name them: they cannot log in, because agents never run in the demo. The
  desks that write (decisions, questions, admin) are set to read-only transactions, a second
  wall behind the API's demo mode.
- load: replaces the hosted schemas with a snapshot of the local demo database, run through
  Docker's pg_dump and psql. Sessions, sign-in attempts, demo requests and saved run
  conversations (checkpoints) are left out, and every login's password is replaced with an
  unknown one: in the demo, people enter with one click, never a password.
- mcp-tables: adds (or recreates) only the MCP server's accounts tables (access tokens, the
  call log, OAuth; accounts/mcp_schema.sql), leaving every other row as it is. For a hosted
  database loaded before those tables existed (decision 0031).
"""

import argparse
import os
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
from psycopg import sql

from dockhand.accounts.passwords import hash_password
from dockhand.accounts.store import MCP_SCHEMA_FILE

# The web app's users, the setting each connection string goes in, and whether it may write
LOGIN_ROLES = {
    "dockhand_auth": ("AUTH_DATABASE_URL", True),  # sessions
    "dockhand_web": ("WEB_DATABASE_URL", False),
    "dockhand_approver": ("APPROVER_DATABASE_URL", False),
    "dockhand_portal": ("PORTAL_DATABASE_URL", False),
    "dockhand_admin": ("ADMIN_DATABASE_URL", False),
    "dockhand_public": ("REQUEST_DESK_DATABASE_URL", True),  # "request a demo" forms
}
NO_LOGIN_ROLES = ("dockhand_agent", "dockhand_actor", "dockhand_recorder")

SCHEMAS = ("tenancy", "accounts", "warehouse", "dockhand", "sales", "knowledge")
# Copied without their rows: visitors' and testers' traces, and full agent conversations
SKIPPED_ROWS = (
    "accounts.sessions",
    "accounts.login_attempts",
    # Personal access tokens, OAuth connections and keys, and the MCP call log (decisions
    # 0030, 0031): a key must never leave the database it was made in
    "accounts.access_tokens",
    "accounts.mcp_calls",
    "accounts.oauth_tokens",
    "accounts.oauth_grants",
    "accounts.oauth_clients",
    "sales.demo_requests",
    "dockhand.run_checkpoints",
)

OUTPUT = Path(".env.hosted")


def owner_url() -> str:
    url = os.environ.get("HOSTED_OWNER_URL")
    if not url:
        sys.exit("Set HOSTED_OWNER_URL in .env (the hosted database's owner connection).")
    return url


def role_url(owner: str, role: str, password: str) -> str:
    """The owner's connection string with another user and password."""
    parts = urlsplit(owner)
    host = parts.hostname + (f":{parts.port}" if parts.port else "")
    return urlunsplit(parts._replace(netloc=f"{role}:{quote(password, safe='')}@{host}"))


def set_up_roles(conn: psycopg.Connection) -> dict[str, str]:
    """Create or update every Dockhand user; return the new password of each login user."""
    passwords = {}
    with conn.transaction():
        for role in (*LOGIN_ROLES, *NO_LOGIN_ROLES):
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
            if not exists:
                conn.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
        for role, (_, writes) in LOGIN_ROLES.items():
            password = secrets.token_urlsafe(32)
            conn.execute(
                sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            )
            if not writes:
                conn.execute(
                    sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(
                        sql.Identifier(role)
                    )
                )
            passwords[role] = password
        for role in NO_LOGIN_ROLES:
            conn.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(role)))
    return passwords


def roles() -> None:
    owner = owner_url()
    with psycopg.connect(owner, autocommit=True) as conn:
        passwords = set_up_roles(conn)
    lines = [f"{LOGIN_ROLES[r][0]}={role_url(owner, r, pw)}" for r, pw in passwords.items()]
    # Plain line endings: on Windows a carriage return would end up inside the strings
    OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"Set new passwords for {len(passwords)} users; connection strings in {OUTPUT}.")


def load() -> None:
    owner = owner_url()
    with psycopg.connect(owner, autocommit=True) as conn:
        for schema in reversed(SCHEMAS):
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    dump_cmd = ["docker", "compose", "exec", "-T", "db", "pg_dump", "-U", "dockhand"]
    dump_cmd += ["-d", "dockhand", "--no-owner", *(f"--schema={s}" for s in SCHEMAS)]
    dump_cmd += [f"--exclude-table-data={t}" for t in SKIPPED_ROWS]
    # The hosted connection string reaches psql through the environment, never the command line
    restore_cmd = ["docker", "compose", "exec", "-T", "-e", "TARGET", "db", "sh", "-c"]
    restore_cmd += ['psql "$TARGET" -q -v ON_ERROR_STOP=1 --single-transaction']
    # Fixed argument lists, no shell on this side: no outside input reaches the commands
    with subprocess.Popen(dump_cmd, stdout=subprocess.PIPE) as dump:  # noqa: S603
        restore = subprocess.run(  # noqa: S603
            restore_cmd, stdin=dump.stdout, env=os.environ | {"TARGET": owner}, check=False
        )
    if dump.returncode or restore.returncode:
        sys.exit("The copy failed; see the messages above.")
    with psycopg.connect(owner) as conn:
        # Nobody signs in with a password in the demo: replace every one with an unknown one
        conn.execute(
            "UPDATE accounts.users SET password_hash = %s, must_change_password = false, "
            "password_version = password_version + 1",
            (hash_password(secrets.token_urlsafe(32)),),
        )
        counts = conn.execute(
            "SELECT (SELECT count(*) FROM warehouse.exceptions), "
            "(SELECT count(*) FROM dockhand.agent_runs), (SELECT count(*) FROM accounts.users)"
        ).fetchone()
    print(f"Loaded: {counts[0]} exceptions, {counts[1]} runs, {counts[2]} logins.")


def mcp_tables() -> None:
    with psycopg.connect(owner_url()) as conn:
        conn.execute(MCP_SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.commit()
    print("Added the MCP server's tables (tokens, call log, OAuth); no other rows changed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Set up the hosted live demo's database.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("roles", help="create the database users with new passwords")
    loader = commands.add_parser("load", help="replace the hosted data with a local snapshot")
    loader.add_argument("--replace", action="store_true", help="confirm: drops hosted data")
    commands.add_parser("mcp-tables", help="add only the MCP server's tables (tokens, OAuth)")
    args = parser.parse_args()
    if args.command == "roles":
        roles()
    elif args.command == "mcp-tables":
        mcp_tables()
    elif not args.replace:
        sys.exit("load drops the hosted schemas first; add --replace to confirm.")
    else:
        load()


if __name__ == "__main__":
    main()
