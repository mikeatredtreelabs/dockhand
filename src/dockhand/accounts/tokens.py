"""Personal access tokens, and the log of MCP tool calls (Phase 6, decision 0030).

A personal access token lets a person's AI assistant, such as Claude Code, call Dockhand's
MCP server (src/dockhand/mcp/) as that person. The assistant sends it with every call in an
`Authorization: Bearer ...` header.

- Making, listing and revoking tokens are setup commands, run from the command line as the
  development user (python -m dockhand.accounts token ...).
- Checking a token and recording a call run as the login desk (dockhand_auth), which can
  read the tokens' fingerprints but never change one, except to note when it was last used.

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

from dockhand.accounts.store import User, normalize_email

# Long enough to be useful on a laptop, short enough that a forgotten token dies on its own
TOKEN_LIFETIME = timedelta(days=30)
MAX_LIFETIME = timedelta(days=90)

# Every token starts with this, so secret scanners (and people) can recognize one in a file
# or a log and it can be revoked. The rest is 256 random bits.
TOKEN_PREFIX = "dh_pat_"  # noqa: S105 - a public label on every token, not a secret
MAX_TOKEN_LENGTH = 100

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


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(
    conn: psycopg.Connection, email: str, label: str, lifetime: timedelta = TOKEN_LIFETIME
) -> tuple[str, str]:
    """Make a token for the user with this email. Returns (TOK- number, token).

    The token is returned once, to be shown to the person; it is never stored. Raises
    ValueError for an unknown or disabled user, an empty label or too long a lifetime.
    """
    if not 1 <= len(label.strip()) <= 100:
        raise ValueError("Give the token a label of 1 to 100 characters, such as 'my laptop'.")
    if not timedelta(0) < lifetime <= MAX_LIFETIME:
        raise ValueError(f"A token lasts at most {MAX_LIFETIME.days} days.")
    row = conn.execute(
        "SELECT user_number, password_version FROM accounts.users "
        "WHERE email = %s AND disabled_at IS NULL",
        (normalize_email(email),),
    ).fetchone()
    if row is None:
        raise ValueError("No active user with that email.")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    number = conn.execute(
        """
        INSERT INTO accounts.access_tokens
            (token_hash, user_number, label, password_version, expires_at)
        VALUES (%s, %s, %s, %s, now() + %s)
        RETURNING token_number
        """,
        (_fingerprint(token), row[0], label.strip(), row[1], lifetime),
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
    """Stop a token working at once. False if there is no such token still in use."""
    row = conn.execute(
        "UPDATE accounts.access_tokens SET revoked_at = now() "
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
