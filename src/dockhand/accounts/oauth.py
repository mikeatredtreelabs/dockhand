"""OAuth for the MCP server: Dockhand as its own authorization server (decision 0031).

With OAuth, a person connects an assistant such as Claude by pasting the MCP server's
address. The assistant registers itself, sends the person's browser to Dockhand to sign in
and click Allow, and gets keys back without the person copying anything. The MCP library
supplies the standard web addresses and their checks (mcp/oauth.py); this file is where
Dockhand keeps what they hand out, in the accounts schema (mcp_schema.sql), always through
the login desk (dockhand_auth).

The pieces, in the order a connection uses them:

1. A client: an app that registered itself. Anyone can register, so a client proves
   nothing about who the app is; registrations are capped per hour.
2. A request: the app asks to read Dockhand for someone. It gets a random key that goes in
   the address of the website's Allow page (/connect), and lasts 10 minutes.
3. A decision: the signed-in person clicks Allow or Deny. Allow makes the request a
   connection (CON- number), tied to that person and their current password version, and
   hands the app a code that works once, for 5 minutes.
4. Keys: the app swaps the code, with its PKCE secret, for an access token (1 hour) and a
   refresh token (30 days, works once and is replaced each time it is used).

Like personal access tokens, every code, key and request key is random, shown once, and
stored only as its SHA-256 fingerprint. A connection stops working when it is revoked,
when its person's login is turned off, or when their password changes. A code or refresh
token used a second time means it was copied, so the whole connection is revoked.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg

from dockhand.accounts import admin as accounts_admin
from dockhand.accounts.store import User

# The one thing an OAuth key allows: reading Dockhand through the MCP server, as the person
SCOPE = "dockhand.read"

REQUEST_LIFETIME = timedelta(minutes=10)  # time to sign in and click Allow
CODE_LIFETIME = timedelta(minutes=5)
ACCESS_LIFETIME = timedelta(hours=1)
REFRESH_LIFETIME = timedelta(days=30)

# Caps on what anyone on the internet can create, from everyone together, so a script
# cannot fill the tables (like the demo's sign-in cap, decision 0026)
MAX_REGISTRATIONS_PER_HOUR = 60
MAX_REQUESTS_PER_HOUR = 300

# Every key starts with a label so a secret scanner (or a person) can recognize it
ACCESS_PREFIX = "dh_oat_"
REFRESH_PREFIX = "dh_ort_"
MAX_KEY_LENGTH = 100


class Busy(Exception):
    """Too many registrations or requests in the last hour, from everyone together."""


class KeyReused(Exception):
    """A code or refresh token was used a second time; its connection is now revoked."""


@dataclass(frozen=True)
class Client:
    client_id: str
    client_name: str
    redirect_uris: list[str]


@dataclass(frozen=True)
class Request:
    """A request waiting on the Allow page."""

    grant_number: str
    client_name: str
    redirect_uri: str
    requested_at: datetime


@dataclass(frozen=True)
class Grant:
    """What a code or refresh token stands for, as the token endpoint needs it."""

    grant_number: str
    client_id: str
    scopes: list[str]
    resource: str
    expires_at: datetime
    # For a code: the PKCE challenge and the redirect address it must be swapped with
    code_challenge: str
    redirect_uri: str
    redirect_uri_explicit: bool


@dataclass(frozen=True)
class Keys:
    access_token: str
    refresh_token: str
    expires_in: int  # seconds until the access token expires
    scopes: list[str]


@dataclass(frozen=True)
class Connection:
    """A connection as the Tokens pages show it: never a key."""

    grant_number: str
    user_number: str
    name: str
    email: str
    client_name: str
    decided_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    revoked_by: str | None


def _fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _new_secret(prefix: str = "") -> tuple[str, str]:
    """A new random secret (256 bits) and its fingerprint."""
    secret = prefix + secrets.token_urlsafe(32)
    return secret, _fingerprint(secret)


# --- 1. Clients ---------------------------------------------------------------------------


def register_client(
    conn: psycopg.Connection, client_id: str, client_name: str, redirect_uris: list[str]
) -> None:
    """Save an app that registered itself. Raises Busy over the hourly cap."""
    with conn.transaction():
        # One registration at a time, so two at once cannot both pass the count
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('oauth registrations'))")
        recent = conn.execute(
            "SELECT count(*) FROM accounts.oauth_clients "
            "WHERE registered_at > now() - interval '1 hour'"
        ).fetchone()[0]
        if recent >= MAX_REGISTRATIONS_PER_HOUR:
            raise Busy
        conn.execute(
            "INSERT INTO accounts.oauth_clients (client_id, client_name, redirect_uris) "
            "VALUES (%s, %s, %s)",
            (client_id, client_name, redirect_uris),
        )


def load_client(conn: psycopg.Connection, client_id: str) -> Client | None:
    row = conn.execute(
        "SELECT client_id, client_name, redirect_uris FROM accounts.oauth_clients "
        "WHERE client_id = %s",
        (client_id,),
    ).fetchone()
    return Client(*row) if row else None


# --- 2. Requests --------------------------------------------------------------------------


def start_request(
    conn: psycopg.Connection,
    client_id: str,
    redirect_uri: str,
    redirect_uri_explicit: bool,
    code_challenge: str,
    state: str | None,
    scopes: list[str],
    resource: str,
) -> str:
    """Record an app's request to read Dockhand for someone. Returns the request key for the
    Allow page's address, shown once. Raises Busy over the hourly cap."""
    key, fingerprint = _new_secret()
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('oauth requests'))")
        recent = conn.execute(
            "SELECT count(*) FROM accounts.oauth_grants "
            "WHERE requested_at > now() - interval '1 hour'"
        ).fetchone()[0]
        if recent >= MAX_REQUESTS_PER_HOUR:
            raise Busy
        conn.execute(
            """
            INSERT INTO accounts.oauth_grants (request_hash, client_id, redirect_uri,
                redirect_uri_explicit, code_challenge, state, scopes, resource)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (fingerprint, client_id, redirect_uri, redirect_uri_explicit, code_challenge,
             state, scopes, resource),
        )  # fmt: skip
    return key


def waiting_request(conn: psycopg.Connection, key: str) -> Request | None:
    """The request behind an Allow page's key, if it is still waiting for a decision."""
    if len(key) > MAX_KEY_LENGTH:
        return None
    row = conn.execute(
        """
        SELECT g.grant_number, c.client_name, g.redirect_uri, g.requested_at
        FROM accounts.oauth_grants g JOIN accounts.oauth_clients c USING (client_id)
        WHERE g.request_hash = %s AND g.decision IS NULL AND g.requested_at > now() - %s
        """,
        (_fingerprint(key), REQUEST_LIFETIME),
    ).fetchone()
    return Request(*row) if row else None


# --- 3. The person's decision -------------------------------------------------------------


def decide(
    conn: psycopg.Connection, key: str, user: User, allow: bool
) -> tuple[str, str | None, str | None]:
    """Record the signed-in person's Allow or Deny. Returns (redirect address, code, state):
    the code is None after Deny. Raises LookupError if the request is not waiting (unknown,
    expired or already decided)."""
    code, code_hash = _new_secret()
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE accounts.oauth_grants g
            SET decision = %s, decided_at = now(), user_number = u.user_number,
                password_version = u.password_version
            FROM accounts.users u
            WHERE g.request_hash = %s AND g.decision IS NULL
              AND g.requested_at > now() - %s
              AND u.user_number = %s AND u.disabled_at IS NULL
            RETURNING g.grant_number, g.redirect_uri, g.state
            """,
            ("allowed" if allow else "denied", _fingerprint(key), REQUEST_LIFETIME,
             user.user_number),
        ).fetchone()  # fmt: skip
        if row is None:
            raise LookupError("request")
        grant_number, redirect_uri, state = row
        if not allow:
            return redirect_uri, None, state
        conn.execute(
            "INSERT INTO accounts.oauth_tokens (token_hash, grant_number, kind, expires_at) "
            "VALUES (%s, %s, 'code', now() + %s)",
            (code_hash, grant_number, CODE_LIFETIME),
        )
    return redirect_uri, code, state


# --- 4. Codes and keys --------------------------------------------------------------------
# A key counts only while its connection is live: allowed, not revoked, its person's login
# on, and their password unchanged since they clicked Allow.


def load_grant(conn: psycopg.Connection, secret: str, kind: str) -> Grant | None:
    """What an unused, unexpired code or refresh token stands for, if its connection is
    live. Used and expired ones are left for the swap to refuse or catch."""
    if len(secret) > MAX_KEY_LENGTH:
        return None
    row = conn.execute(
        """
        SELECT g.grant_number, g.client_id, g.scopes, g.resource, t.expires_at,
               g.code_challenge, g.redirect_uri, g.redirect_uri_explicit
        FROM accounts.oauth_tokens t
        JOIN accounts.oauth_grants g USING (grant_number), accounts.users u
        WHERE t.token_hash = %s AND t.kind = %s
          AND g.decision = 'allowed' AND g.revoked_at IS NULL
          AND u.user_number = g.user_number AND u.disabled_at IS NULL
          AND u.password_version = g.password_version
        """,
        (_fingerprint(secret), kind),
    ).fetchone()
    return Grant(*row) if row else None


def swap(conn: psycopg.Connection, secret: str, kind: str) -> Keys:
    """Use a code or refresh token, once, for a new access token and refresh token.

    Raises KeyReused if it was already used, after revoking its whole connection (someone
    copied it), and LookupError if it is unknown, expired or its connection is not live.
    """
    if kind not in ("code", "refresh"):
        raise ValueError(kind)
    access, access_hash = _new_secret(ACCESS_PREFIX)
    refresh, refresh_hash = _new_secret(REFRESH_PREFIX)
    with conn.transaction():
        row = conn.execute(
            """
            SELECT t.grant_number, t.used_at IS NOT NULL, t.expires_at > now(), g.scopes
            FROM accounts.oauth_tokens t JOIN accounts.oauth_grants g USING (grant_number),
                 accounts.users u
            WHERE t.token_hash = %s AND t.kind = %s
              AND g.decision = 'allowed' AND g.revoked_at IS NULL
              AND u.user_number = g.user_number AND u.disabled_at IS NULL
              AND u.password_version = g.password_version
            FOR UPDATE OF t
            """,
            (_fingerprint(secret), kind),
        ).fetchone()
        if row is None:
            raise LookupError(kind)
        grant_number, used, unexpired, scopes = row
        if used:
            conn.execute(
                "UPDATE accounts.oauth_grants SET revoked_at = now(), "
                "revoked_by = 'reused key' WHERE grant_number = %s",
                (grant_number,),
            )
        elif unexpired:
            conn.execute(
                "UPDATE accounts.oauth_tokens SET used_at = now() WHERE token_hash = %s",
                (_fingerprint(secret),),
            )
            conn.execute(
                """
                INSERT INTO accounts.oauth_tokens (token_hash, grant_number, kind, expires_at)
                VALUES (%s, %s, 'access', now() + %s), (%s, %s, 'refresh', now() + %s)
                """,
                (access_hash, grant_number, ACCESS_LIFETIME,
                 refresh_hash, grant_number, REFRESH_LIFETIME),
            )  # fmt: skip
    # Raised after the transaction is saved, so a revocation stays
    if used:
        raise KeyReused
    if not unexpired:
        raise LookupError(kind)
    return Keys(access, refresh, int(ACCESS_LIFETIME.total_seconds()), scopes)


def access_user(conn: psycopg.Connection, token: str) -> tuple[User, str, str] | None:
    """The person an access token reads as, its connection's CON- number and the resource it
    works for, or None if it is unknown, expired or its connection is not live. Notes when
    the connection was last used."""
    if not token.startswith(ACCESS_PREFIX) or len(token) > MAX_KEY_LENGTH:
        return None
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE accounts.oauth_grants g SET last_used_at = now()
            FROM accounts.oauth_tokens t, accounts.users u
            WHERE t.token_hash = %s AND t.kind = 'access' AND t.expires_at > now()
              AND g.grant_number = t.grant_number
              AND g.decision = 'allowed' AND g.revoked_at IS NULL
              AND u.user_number = g.user_number AND u.disabled_at IS NULL
              AND u.password_version = g.password_version
            RETURNING u.user_number, u.email, u.name, u.threepl_id, u.brand_id, u.role,
                      u.must_change_password, g.grant_number, g.resource
            """,
            (_fingerprint(token),),
        ).fetchone()
    if row is None:
        return None
    return User(*row[:7]), row[7], row[8]


def revoke_by_key(conn: psycopg.Connection, secret: str) -> None:
    """Revoke the connection behind an access or refresh token (the app disconnecting).
    Does nothing for an unknown key, as the standard asks."""
    with conn.transaction():
        conn.execute(
            """
            UPDATE accounts.oauth_grants SET revoked_at = now(), revoked_by = 'the app'
            WHERE revoked_at IS NULL AND grant_number = (
                SELECT grant_number FROM accounts.oauth_tokens
                WHERE token_hash = %s AND kind IN ('access', 'refresh'))
            """,
            (_fingerprint(secret),),
        )


# --- The Tokens pages: connections ----------------------------------------------------------


def own_connections(conn: psycopg.Connection, user_number: str) -> list[Connection]:
    """The signed-in person's connections, newest first (login desk)."""
    rows = conn.execute(
        """
        SELECT g.grant_number, g.user_number, u.name, u.email, c.client_name, g.decided_at,
               g.last_used_at, g.revoked_at, g.revoked_by
        FROM accounts.oauth_grants g
        JOIN accounts.users u USING (user_number)
        JOIN accounts.oauth_clients c USING (client_id)
        WHERE g.user_number = %s AND g.decision = 'allowed'
        ORDER BY g.decided_at DESC
        LIMIT 100
        """,
        (user_number,),
    ).fetchall()
    return [Connection(*r) for r in rows]


def revoke_own_connection(
    conn: psycopg.Connection, user_number: str, grant_number: str
) -> Connection:
    """Stop one of the signed-in person's connections at once. Raises LookupError if they
    have no such connection still working."""
    with conn.transaction():
        row = conn.execute(
            "UPDATE accounts.oauth_grants SET revoked_at = now(), revoked_by = %s "
            "WHERE grant_number = %s AND user_number = %s AND decision = 'allowed' "
            "AND revoked_at IS NULL RETURNING grant_number",
            (user_number, grant_number, user_number),
        ).fetchone()
    if row is None:
        raise LookupError(grant_number)
    return next(c for c in own_connections(conn, user_number) if c.grant_number == grant_number)


def threepl_connections(conn: psycopg.Connection, admin: User) -> list[Connection]:
    """Every connection of the admin's 3PL's people, newest first (admin desk)."""
    rows = conn.execute(
        """
        SELECT g.grant_number, g.user_number, u.name, u.email, c.client_name, g.decided_at,
               g.last_used_at, g.revoked_at, g.revoked_by
        FROM accounts.oauth_grants g
        JOIN accounts.users u USING (user_number)
        JOIN accounts.oauth_clients c USING (client_id)
        WHERE u.threepl_id = %s AND g.decision = 'allowed'
        ORDER BY g.decided_at DESC
        LIMIT 200
        """,
        (admin.threepl_id,),
    ).fetchall()
    return [Connection(*r) for r in rows]


def admin_revoke_connection(conn: psycopg.Connection, admin: User, grant_number: str) -> Connection:
    """Stop a connection of someone in the admin's 3PL at once, and log it (admin desk).
    Raises LookupError if the 3PL has no such connection still working."""
    row = conn.execute(
        """
        UPDATE accounts.oauth_grants g SET revoked_at = now(), revoked_by = %s
        FROM accounts.users u
        WHERE g.grant_number = %s AND g.decision = 'allowed' AND g.revoked_at IS NULL
          AND u.user_number = g.user_number AND u.threepl_id = %s
        RETURNING u.name
        """,
        (admin.user_number, grant_number, admin.threepl_id),
    ).fetchone()
    if row is None:
        raise LookupError(grant_number)
    found = next(c for c in threepl_connections(conn, admin) if c.grant_number == grant_number)
    accounts_admin.record(
        conn,
        admin,
        f"{grant_number} ({row[0]}, {found.client_name})",
        "connection",
        "working",
        "revoked",
    )
    return found


def load_access(conn: psycopg.Connection, token: str) -> Grant | None:
    """What a working access token stands for, without noting a use (for the app's own
    disconnect request, which must name a key of its own)."""
    if not token.startswith(ACCESS_PREFIX) or len(token) > MAX_KEY_LENGTH:
        return None
    grant = load_grant(conn, token, "access")
    return grant if grant and grant.expires_at > datetime.now(grant.expires_at.tzinfo) else None


def demo_user(conn: psycopg.Connection, email: str) -> User | None:
    """A live demo login, for connecting an assistant as one of the demo's roles. The email
    comes from a fixed list in the API, never from the visitor."""
    row = conn.execute(
        "SELECT user_number, email, name, threepl_id, brand_id, role, must_change_password "
        "FROM accounts.users WHERE email = %s AND disabled_at IS NULL "
        "AND NOT must_change_password",
        (email,),
    ).fetchone()
    return User(*row) if row else None
