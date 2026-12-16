"""Users, sign-in and sessions, in the accounts schema (schema.sql).

Sign-in, sessions, sign-out and changing one's own password run as the dockhand_auth
database user, the only one that can read password hashes. Adding and disabling users is
done from the command line (as the development user) or by a 3PL's admin in the console
(accounts/admin.py, as the admin desk).
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import psycopg

from dockhand.accounts.passwords import WeakPassword, check_strength, hash_password, verify_password
from dockhand.accounts.roles import ROLES
from dockhand.tenancy import ensure_tenancy

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
# The MCP server's tables: access tokens, the call log and OAuth (decisions 0030, 0031)
MCP_SCHEMA_FILE = Path(__file__).with_name("mcp_schema.sql")

# A session ends 12 hours after sign-in however active it is, or after 2 hours unused
SESSION_LIFETIME = timedelta(hours=12)
SESSION_IDLE_LIMIT = timedelta(hours=2)

# Five wrong passwords for one email within 15 minutes, and that email is locked until the
# oldest of them is 15 minutes old. Slows down guessing without a permanent lockout that
# anyone could trigger on someone else's account.
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_WINDOW = timedelta(minutes=15)


@dataclass(frozen=True)
class User:
    user_number: str
    email: str
    name: str
    threepl_id: str
    brand_id: str | None
    role: str
    # Signed in with a temporary password that must be replaced first (decision 0023)
    must_change_password: bool = False


class SignInRefused(Exception):
    """Wrong email or password, or a disabled account. One message for all of them."""


class TooManyAttempts(Exception):
    """This email had too many wrong passwords recently."""


def reset_accounts(conn: psycopg.Connection) -> None:
    """Drop and recreate the accounts schema. Deletes every user and session."""
    with conn.transaction():
        ensure_tenancy(conn)  # the admin desk role the file grants to
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.execute(MCP_SCHEMA_FILE.read_text(encoding="utf-8"))


def normalize_email(email: str) -> str:
    return email.strip().lower()


def add_user(
    conn: psycopg.Connection,
    *,
    email: str,
    name: str,
    password: str,
    threepl_id: str,
    role: str,
    brand_id: str | None = None,
) -> str:
    """Add a user and return their USR- number. Checks that the 3PL and brand exist."""
    if role not in ROLES:
        raise ValueError(f"Unknown role {role!r}. Roles: {', '.join(ROLES)}")
    if (role == "brand_user") != (brand_id is not None):
        raise ValueError("A brand user needs a brand, and only brand users have one.")
    found = conn.execute("SELECT 1 FROM warehouse.threepls WHERE id = %s", (threepl_id,))
    if found.fetchone() is None:
        raise ValueError(f"No 3PL {threepl_id!r}.")
    if brand_id is not None:
        found = conn.execute(
            "SELECT 1 FROM warehouse.brands WHERE id = %s AND threepl_id = %s",
            (brand_id, threepl_id),
        ).fetchone()
        if found is None:
            raise ValueError(f"No brand {brand_id!r} at 3PL {threepl_id!r}.")
    row = conn.execute(
        """
        INSERT INTO accounts.users (email, name, password_hash, threepl_id, brand_id, role)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING user_number
        """,
        (normalize_email(email), name, hash_password(password), threepl_id, brand_id, role),
    ).fetchone()
    conn.commit()
    return row[0]


def disable_user(conn: psycopg.Connection, email: str) -> bool:
    """Stop someone signing in; their open sessions stop working at once."""
    row = conn.execute(
        "UPDATE accounts.users SET disabled_at = now() "
        "WHERE email = %s AND disabled_at IS NULL RETURNING user_number",
        (normalize_email(email),),
    ).fetchone()
    conn.commit()
    return row is not None


def list_users(conn: psycopg.Connection) -> list[tuple]:
    return conn.execute(
        "SELECT user_number, email, name, threepl_id, brand_id, role, disabled_at "
        "FROM accounts.users ORDER BY threepl_id, user_number"
    ).fetchall()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def sign_in(conn: psycopg.Connection, email: str, password: str) -> tuple[str, User]:
    """Check the password and open a session. Returns the session token and the user.

    The token is shown to the browser once (in a cookie) and stored only as its SHA-256
    fingerprint. Raises TooManyAttempts or SignInRefused.
    """
    email = normalize_email(email)
    with conn.transaction():
        failures = conn.execute(
            "SELECT count(*) FROM accounts.login_attempts "
            "WHERE email = %s AND NOT succeeded AND attempted_at > now() - %s",
            (email, LOCKOUT_WINDOW),
        ).fetchone()[0]
        if failures >= MAX_FAILED_ATTEMPTS:
            raise TooManyAttempts
        row = conn.execute(
            "SELECT user_number, email, name, threepl_id, brand_id, role, must_change_password, "
            "password_hash, disabled_at IS NULL FROM accounts.users WHERE email = %s",
            (email,),
        ).fetchone()
        # Always run the slow check, even with no such account (passwords.py)
        matches = verify_password(row[7] if row else None, password)
        succeeded = matches and row is not None and row[8]
        conn.execute(
            "INSERT INTO accounts.login_attempts (email, succeeded) VALUES (%s, %s)",
            (email, succeeded),
        )
        token = secrets.token_urlsafe(32) if succeeded else None  # 256 random bits
        if token:
            _open_session(conn, token, row[0])
    # Raised after the transaction is saved, so the failed attempt stays recorded
    if token is None:
        raise SignInRefused
    return token, User(*row[:7])


class DemoBusy(Exception):
    """Too many demo sessions were opened in the last hour."""


# The most demo sessions opened in one hour, from everyone together, so a script cannot fill
# the sessions table (decision 0026)
MAX_DEMO_SESSIONS_PER_HOUR = 300


def open_demo_session(conn: psycopg.Connection, email: str) -> tuple[str, User]:
    """Open a session for one of the live demo's logins, with no password (decision 0026).

    Only the API's demo entry calls this, and only while demo mode is on; it chooses the
    email from a fixed list, never from the visitor. Raises DemoBusy over the hourly limit,
    and LookupError if the login is missing, disabled or still on a temporary password.
    """
    with conn.transaction():
        recent = conn.execute(
            "SELECT count(*) FROM accounts.sessions WHERE created_at > now() - interval '1 hour'"
        ).fetchone()[0]
        if recent >= MAX_DEMO_SESSIONS_PER_HOUR:
            raise DemoBusy
        row = conn.execute(
            "SELECT user_number, email, name, threepl_id, brand_id, role, must_change_password "
            "FROM accounts.users "
            "WHERE email = %s AND disabled_at IS NULL AND NOT must_change_password",
            (email,),
        ).fetchone()
        if row is None:
            raise LookupError(email)
        token = secrets.token_urlsafe(32)  # 256 random bits, as for a normal sign-in
        _open_session(conn, token, row[0])
    return token, User(*row)


def session_user(conn: psycopg.Connection, token: str) -> User | None:
    """The user a session token belongs to, or None if it is unknown, ended, expired, idle
    too long, opened before the password last changed, or its user is disabled. A valid
    session's last-seen time is refreshed."""
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE accounts.sessions s SET last_seen_at = now()
            FROM accounts.users u
            WHERE s.token_hash = %s
              AND u.user_number = s.user_number
              AND s.ended_at IS NULL
              AND s.expires_at > now()
              AND s.last_seen_at > now() - %s
              AND u.disabled_at IS NULL
              AND s.password_version = u.password_version
            RETURNING u.user_number, u.email, u.name, u.threepl_id, u.brand_id, u.role,
                      u.must_change_password
            """,
            (_token_hash(token), SESSION_IDLE_LIMIT),
        ).fetchone()
    return User(*row) if row else None


def sign_out(conn: psycopg.Connection, token: str) -> None:
    with conn.transaction():
        conn.execute(
            "UPDATE accounts.sessions SET ended_at = now() "
            "WHERE token_hash = %s AND ended_at IS NULL",
            (_token_hash(token),),
        )


class WrongPassword(Exception):
    """The current password given to change it was wrong."""


def change_password(conn: psycopg.Connection, user_number: str, current: str, new: str) -> str:
    """Replace a user's password and open a fresh session, returning its token.

    The current password must match, and the new one must be strong enough and different.
    Every older session stops working (password_version), including those on other devices
    and the one used to make this change, which the new session replaces.
    """
    check_strength(new)
    if new == current:
        raise WeakPassword("Choose a password different from the current one.")
    with conn.transaction():
        row = conn.execute(
            "SELECT password_hash FROM accounts.users "
            "WHERE user_number = %s AND disabled_at IS NULL",
            (user_number,),
        ).fetchone()
        if not verify_password(row[0] if row else None, current):
            raise WrongPassword
        conn.execute(
            "UPDATE accounts.users SET password_hash = %s, must_change_password = false, "
            "password_version = password_version + 1 WHERE user_number = %s",
            (hash_password(new), user_number),
        )
        token = secrets.token_urlsafe(32)
        _open_session(conn, token, user_number)
    return token


def _open_session(conn: psycopg.Connection, token: str, user_number: str) -> None:
    """Store a new session's fingerprint under the user's current password version."""
    conn.execute(
        "INSERT INTO accounts.sessions (token_hash, user_number, password_version, expires_at) "
        "SELECT %s, user_number, password_version, now() + %s FROM accounts.users "
        "WHERE user_number = %s",
        (_token_hash(token), SESSION_LIFETIME, user_number),
    )
