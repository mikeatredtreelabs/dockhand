"""Personal access tokens, and the log of MCP tool calls (Phase 6, decision 0030).

A personal access token lets a person's AI assistant, such as Claude Code, call Dockhand's
MCP server (src/dockhand/mcp/) as that person. The assistant sends it with every call in an
`Authorization: Bearer ...` header.

- A person makes, lists and revokes their own tokens on the Tokens page (decision 0031). That
  runs as the login desk (dockhand_auth), after the person types their password again.
- A 3PL's admins see and revoke their own 3PL's tokens, and read its call log, through the
  admin desk (dockhand_admin), which row-level security holds to that 3PL.
- The owner can also make, list and revoke tokens from the command line, as the development
  user (python -m dockhand.accounts token ...).
- Checking a token and recording a call run as the login desk, which can never move a token
  to another person, extend it or un-revoke it.

Like a session token, the token itself is shown once and only its SHA-256 fingerprint is
stored, so someone who reads the table cannot use the tokens.
"""

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import psycopg

from dockhand.accounts import admin as accounts_admin
from dockhand.accounts.passwords import verify_password
from dockhand.accounts.store import (
    LOCKOUT_WINDOW,
    MAX_FAILED_ATTEMPTS,
    TooManyAttempts,
    User,
    WrongPassword,
    normalize_email,
)

# Long enough to be useful on a laptop, short enough that a forgotten token dies on its own
TOKEN_LIFETIME = timedelta(days=30)
MAX_LIFETIME = timedelta(days=90)

# Every token starts with this, so secret scanners (and people) can recognize one in a file
# or a log and it can be revoked. The rest is 256 random bits.
TOKEN_PREFIX = "dh_pat_"  # noqa: S105 - a public label on every token, not a secret
MAX_TOKEN_LENGTH = 100

# The most tokens one person may have working at once: one per device or assistant is
# plenty, and a stolen session cannot be used to make hundreds
MAX_ACTIVE_TOKENS = 10

# Call limits per token (decision 0031): plenty for a person asking an assistant questions,
# and a stop for a script that loops. Counted from the call log; refused calls count too,
# calls refused for the limit itself do not.
CALL_LIMITS = (
    (timedelta(minutes=1), 30),
    (timedelta(days=1), 500),
)


@dataclass(frozen=True)
class TokenInfo:
    token_number: str
    email: str
    label: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


@dataclass(frozen=True)
class TokenRow:
    """A token as the Tokens pages show it: never the token or its fingerprint."""

    token_number: str
    user_number: str
    name: str
    email: str
    label: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    revoked_by: str | None


@dataclass(frozen=True)
class CallRow:
    """One MCP tool call from the log, for an admin."""

    user_number: str
    name: str
    token_number: str
    tool: str
    inputs: dict[str, Any]
    outcome: str
    called_at: datetime


class TokenRefused(ValueError):
    """A token request that breaks a rule; the message says which, in plain words."""


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _check_request(label: str, lifetime: timedelta) -> None:
    if not 1 <= len(label.strip()) <= 100:
        raise TokenRefused("Give the token a label of 1 to 100 characters, such as 'my laptop'.")
    if not timedelta(0) < lifetime <= MAX_LIFETIME:
        raise TokenRefused(f"A token lasts at most {MAX_LIFETIME.days} days.")


def _new_token() -> tuple[str, str]:
    """A new token and its fingerprint: the prefix and 256 random bits."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return token, _fingerprint(token)


def create_token(
    conn: psycopg.Connection, email: str, label: str, lifetime: timedelta = TOKEN_LIFETIME
) -> tuple[str, str]:
    """Make a token for the user with this email, from the command line. Returns (TOK-
    number, token).

    The token is returned once, to be shown to the person; it is never stored. Raises
    TokenRefused for an unknown or disabled user, an empty label or too long a lifetime.
    """
    _check_request(label, lifetime)
    row = conn.execute(
        "SELECT user_number, password_version FROM accounts.users "
        "WHERE email = %s AND disabled_at IS NULL",
        (normalize_email(email),),
    ).fetchone()
    if row is None:
        raise TokenRefused("No active user with that email.")
    token, fingerprint = _new_token()
    number = conn.execute(
        """
        INSERT INTO accounts.access_tokens
            (token_hash, user_number, label, password_version, expires_at)
        VALUES (%s, %s, %s, %s, now() + %s)
        RETURNING token_number
        """,
        (fingerprint, row[0], label.strip(), row[1], lifetime),
    ).fetchone()[0]
    conn.commit()
    return number, token


def list_tokens(conn: psycopg.Connection) -> list[TokenInfo]:
    rows = conn.execute(
        """
        SELECT t.token_number, u.email, t.label, t.created_at, t.expires_at, t.last_used_at,
               t.revoked_at
        FROM accounts.access_tokens t JOIN accounts.users u USING (user_number)
        ORDER BY t.token_number
        """
    ).fetchall()
    return [TokenInfo(*r) for r in rows]


def revoke_token(conn: psycopg.Connection, token_number: str) -> bool:
    """Stop a token working at once, from the command line. False if there is no such token
    still in use."""
    row = conn.execute(
        "UPDATE accounts.access_tokens SET revoked_at = now(), revoked_by = 'command line' "
        "WHERE token_number = %s AND revoked_at IS NULL RETURNING token_number",
        (token_number,),
    ).fetchone()
    conn.commit()
    return row is not None


def token_user(conn: psycopg.Connection, token: str) -> tuple[User, str] | None:
    """The user a token belongs to, and the token's TOK- number, or None if the token is
    unknown, expired, revoked, made before the user's password last changed, or its user is
    disabled. Notes when a valid token was last used. Runs as the login desk."""
    if not token.startswith(TOKEN_PREFIX) or len(token) > MAX_TOKEN_LENGTH:
        return None
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE accounts.access_tokens t SET last_used_at = now()
            FROM accounts.users u
            WHERE t.token_hash = %s
              AND u.user_number = t.user_number
              AND t.revoked_at IS NULL
              AND t.expires_at > now()
              AND u.disabled_at IS NULL
              AND t.password_version = u.password_version
            RETURNING u.user_number, u.email, u.name, u.threepl_id, u.brand_id, u.role,
                      u.must_change_password, t.token_number
            """,
            (_fingerprint(token),),
        ).fetchone()
    if row is None:
        return None
    return User(*row[:7]), row[7]


def record_call(
    conn: psycopg.Connection,
    user: User,
    token_number: str,
    tool: str,
    inputs: dict[str, Any],
    outcome: str,
) -> None:
    """Add one MCP tool call to the log. Runs as the login desk; never given the token."""
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO accounts.mcp_calls
                (user_number, token_number, threepl_id, tool, inputs, outcome)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (user.user_number, token_number, user.threepl_id, tool, json.dumps(inputs), outcome),
        )


def wait_before_next_call(conn: psycopg.Connection, token_number: str) -> int | None:
    """None if this token may make another call now; otherwise how many seconds until it may.

    For each limit, counts the token's logged calls in that window (calls refused for the
    limit are not counted). Over a limit, the wait is until the oldest call in that window
    ages out. Two calls arriving at the same moment can both pass when one call is left, so
    a limit can be passed by a call or two; it is a brake, not an exact meter. Runs as the
    login desk, which can read only the token number, outcome and time of each call.
    """
    longest_wait = 0
    for window, most in CALL_LIMITS:
        count, oldest = conn.execute(
            """
            SELECT count(*), min(called_at) FROM accounts.mcp_calls
            WHERE token_number = %s AND outcome <> 'limited' AND called_at > now() - %s
            """,
            (token_number, window),
        ).fetchone()
        if count >= most:
            left = conn.execute("SELECT %s + %s - now()", (oldest, window)).fetchone()[0]
            longest_wait = max(longest_wait, max(1, int(left.total_seconds()) + 1))
    return longest_wait or None


# --- The Tokens pages (decision 0031) ---------------------------------------------------
# A person's own tokens, through the login desk. Every query names the signed-in person's
# user number, which the API takes from the session, never from the request.


def create_own_token(
    conn: psycopg.Connection, user: User, label: str, lifetime: timedelta, password: str
) -> tuple[TokenRow, str]:
    """Make a token for the signed-in person, after they type their password again. Returns
    the token's row and the token itself, which is shown once and never stored.

    Asking for the password means a session left open on a shared computer, or stolen, is
    not enough to make a long-lived key. Wrong passwords count toward the same lockout as
    signing in (5 in 15 minutes). Raises TooManyAttempts, WrongPassword or TokenRefused.
    """
    _check_request(label, lifetime)
    with conn.transaction():
        failures = conn.execute(
            "SELECT count(*) FROM accounts.login_attempts "
            "WHERE email = %s AND NOT succeeded AND attempted_at > now() - %s",
            (user.email, LOCKOUT_WINDOW),
        ).fetchone()[0]
        if failures >= MAX_FAILED_ATTEMPTS:
            raise TooManyAttempts
        row = conn.execute(
            "SELECT password_hash, password_version FROM accounts.users "
            "WHERE user_number = %s AND disabled_at IS NULL",
            (user.user_number,),
        ).fetchone()
        matches = verify_password(row[0] if row else None, password) and row is not None
        conn.execute(
            "INSERT INTO accounts.login_attempts (email, succeeded) VALUES (%s, %s)",
            (user.email, matches),
        )
    # Raised after the transaction is saved, so the failed attempt stays recorded
    if not matches:
        raise WrongPassword
    with conn.transaction():
        # One request at a time per person, so two at once cannot both pass the count
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (user.user_number,))
        active = conn.execute(
            "SELECT count(*) FROM accounts.access_tokens "
            "WHERE user_number = %s AND revoked_at IS NULL AND expires_at > now()",
            (user.user_number,),
        ).fetchone()[0]
        if active >= MAX_ACTIVE_TOKENS:
            raise TokenRefused(
                f"You already have {MAX_ACTIVE_TOKENS} tokens working. Revoke one you no longer "
                "use first."
            )
        token, fingerprint = _new_token()
        number = conn.execute(
            """
            INSERT INTO accounts.access_tokens
                (token_hash, user_number, label, password_version, expires_at)
            VALUES (%s, %s, %s, %s, now() + %s)
            RETURNING token_number
            """,
            (fingerprint, user.user_number, label.strip(), row[1], lifetime),
        ).fetchone()[0]
    return _own_token(conn, user.user_number, number), token


def own_tokens(conn: psycopg.Connection, user_number: str) -> list[TokenRow]:
    """The signed-in person's tokens, newest first, working and not."""
    rows = conn.execute(
        """
        SELECT t.token_number, t.user_number, u.name, u.email, t.label, t.created_at,
               t.expires_at, t.last_used_at, t.revoked_at, t.revoked_by
        FROM accounts.access_tokens t JOIN accounts.users u USING (user_number)
        WHERE t.user_number = %s
        ORDER BY t.created_at DESC
        LIMIT 100
        """,
        (user_number,),
    ).fetchall()
    return [TokenRow(*r) for r in rows]


def _own_token(conn: psycopg.Connection, user_number: str, token_number: str) -> TokenRow:
    return next(t for t in own_tokens(conn, user_number) if t.token_number == token_number)


def revoke_own_token(conn: psycopg.Connection, user_number: str, token_number: str) -> TokenRow:
    """Stop one of the signed-in person's tokens working at once. Raises LookupError if they
    have no such token still in use (someone else's token counts as no such token)."""
    with conn.transaction():
        row = conn.execute(
            "UPDATE accounts.access_tokens SET revoked_at = now(), revoked_by = %s "
            "WHERE token_number = %s AND user_number = %s AND revoked_at IS NULL "
            "RETURNING token_number",
            (user_number, token_number, user_number),
        ).fetchone()
    if row is None:
        raise LookupError(token_number)
    return _own_token(conn, user_number, token_number)


# A 3PL's tokens and call log, for its admins, through the admin desk (api/admin.py's
# admin_desk). Row-level security already holds the desk to the admin's 3PL; the queries
# say so too.


def threepl_tokens(conn: psycopg.Connection, admin: User) -> list[TokenRow]:
    """Every token of the admin's 3PL's people, newest first."""
    rows = conn.execute(
        """
        SELECT t.token_number, t.user_number, u.name, u.email, t.label, t.created_at,
               t.expires_at, t.last_used_at, t.revoked_at, t.revoked_by
        FROM accounts.access_tokens t JOIN accounts.users u USING (user_number)
        WHERE u.threepl_id = %s
        ORDER BY t.created_at DESC
        LIMIT 200
        """,
        (admin.threepl_id,),
    ).fetchall()
    return [TokenRow(*r) for r in rows]


def admin_revoke_token(conn: psycopg.Connection, admin: User, token_number: str) -> TokenRow:
    """Stop a token of someone in the admin's 3PL working at once, and log it in the change
    log. Raises LookupError if the 3PL has no such token still in use."""
    row = conn.execute(
        """
        UPDATE accounts.access_tokens t SET revoked_at = now(), revoked_by = %s
        FROM accounts.users u
        WHERE t.token_number = %s AND t.revoked_at IS NULL
          AND u.user_number = t.user_number AND u.threepl_id = %s
        RETURNING u.name, t.label
        """,
        (admin.user_number, token_number, admin.threepl_id),
    ).fetchone()
    if row is None:
        raise LookupError(token_number)
    name, label = row
    accounts_admin.record(
        conn, admin, f"{token_number} ({name}, {label})", "token", "working", "revoked"
    )
    return next(t for t in threepl_tokens(conn, admin) if t.token_number == token_number)


def recent_calls(conn: psycopg.Connection, admin: User, limit: int = 100) -> list[CallRow]:
    """The admin's 3PL's latest MCP tool calls, newest first."""
    rows = conn.execute(
        """
        SELECT c.user_number, coalesce(u.name, c.user_number), c.token_number, c.tool,
               c.inputs, c.outcome, c.called_at
        FROM accounts.mcp_calls c LEFT JOIN accounts.users u USING (user_number)
        WHERE c.threepl_id = %s
        ORDER BY c.called_at DESC
        LIMIT %s
        """,
        (admin.threepl_id, limit),
    ).fetchall()
    return [CallRow(*r) for r in rows]
