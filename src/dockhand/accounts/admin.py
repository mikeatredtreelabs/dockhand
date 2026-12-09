"""Tenant admin: a 3PL's admins manage their own users (Phase 5 step 4, decision 0023).

Everything here runs on the admin desk connection (dockhand_admin), scoped to the signed-in
admin's 3PL and user number (api/admin.py). The database's row-level security lets that
desk see and add only the 3PL's users, and change only other people, never the admin
themselves (accounts/schema.sql). This code checks the same rules first, to give a clear
message, and records every change in accounts.admin_changes in the same transaction.

A new user, or one whose password an admin resets, gets a random temporary password. It is
shown once, to the admin, and never stored or logged; the user must replace it at their
next sign-in (accounts/store.py, change_password).
"""

import secrets
from dataclasses import dataclass
from datetime import datetime

import psycopg

from dockhand.accounts.passwords import hash_password
from dockhand.accounts.roles import ROLES
from dockhand.accounts.store import User, normalize_email


class AdminError(ValueError):
    """A change an admin may not make, with a message to show them."""


class EmailTaken(AdminError):
    """Another login already uses this email (logins are unique across all 3PLs)."""


class NotFound(LookupError):
    """No such user at this 3PL."""


@dataclass(frozen=True)
class ManagedUser:
    user_number: str
    email: str
    name: str
    brand_id: str | None
    role: str
    created_at: datetime
    disabled: bool
    must_change_password: bool


@dataclass(frozen=True)
class Change:
    change_number: str
    changed_by: str
    subject: str
    field: str
    old_value: str | None
    new_value: str | None
    changed_at: datetime


def temporary_password() -> str:
    """16 random URL-safe characters (96 bits), above the 12-character minimum."""
    return secrets.token_urlsafe(12)


def actor(admin: User) -> str:
    return f"{admin.name} ({admin.user_number})"


def record(
    conn: psycopg.Connection,
    admin: User,
    subject: str,
    field: str,
    old: str | None,
    new: str | None,
) -> None:
    conn.execute(
        "INSERT INTO accounts.admin_changes (threepl_id, changed_by, subject, field, "
        "old_value, new_value) VALUES (%s, %s, %s, %s, %s, %s)",
        (admin.threepl_id, actor(admin), subject, field, old, new),
    )


def _check_role(conn: psycopg.Connection, admin: User, role: str, brand_id: str | None) -> None:
    if role not in ROLES:
        raise AdminError(f"Unknown role. Roles: {', '.join(ROLES)}.")
    if (role == "brand_user") != (brand_id is not None):
        raise AdminError("A brand user needs a brand, and only brand users have one.")
    if brand_id is not None and brand_id not in brands(conn, admin):
        raise AdminError("That brand is not one of yours.")


def brands(conn: psycopg.Connection, admin: User) -> dict[str, str]:
    """The 3PL's brands, by id: name."""
    rows = conn.execute(
        "SELECT id, name FROM warehouse.brands WHERE threepl_id = %s ORDER BY name",
        (admin.threepl_id,),
    ).fetchall()
    return dict(rows)


def list_users(conn: psycopg.Connection, admin: User) -> list[ManagedUser]:
    rows = conn.execute(
        """
        SELECT user_number, email, name, brand_id, role, created_at, disabled_at IS NOT NULL,
               must_change_password
        FROM accounts.users WHERE threepl_id = %s
        ORDER BY role = 'brand_user', name, user_number
        """,
        (admin.threepl_id,),
    ).fetchall()
    return [ManagedUser(*r) for r in rows]


def _load(conn: psycopg.Connection, admin: User, user_number: str) -> ManagedUser:
    found = [u for u in list_users(conn, admin) if u.user_number == user_number]
    if not found:
        raise NotFound(user_number)
    return found[0]


def add_user(
    conn: psycopg.Connection,
    admin: User,
    *,
    email: str,
    name: str,
    role: str,
    brand_id: str | None,
) -> tuple[ManagedUser, str]:
    """Add a user to the admin's 3PL. Returns the user and their temporary password."""
    name = name.strip()
    if not 1 <= len(name) <= 100:
        raise AdminError("Give a name of 1 to 100 characters.")
    _check_role(conn, admin, role, brand_id)
    password = temporary_password()
    try:
        with conn.transaction():
            number = conn.execute(
                """
                INSERT INTO accounts.users (email, name, password_hash, threepl_id, brand_id,
                                            role, must_change_password)
                VALUES (%s, %s, %s, %s, %s, %s, true)
                RETURNING user_number
                """,
                (normalize_email(email), name, hash_password(password), admin.threepl_id,
                 brand_id, role),
            ).fetchone()[0]  # fmt: skip
            record(conn, admin, number, "added", None, f"{role} {normalize_email(email)}")
    except psycopg.errors.UniqueViolation:
        raise EmailTaken("That email already has a login.") from None
    except psycopg.errors.CheckViolation:
        raise AdminError("That is not a valid email address.") from None
    return _load(conn, admin, number), password


def change_user(
    conn: psycopg.Connection,
    admin: User,
    user_number: str,
    *,
    role: str | None = None,
    brand_id: str | None = None,
    disabled: bool | None = None,
) -> ManagedUser:
    """Change another user's role (and brand) or turn their login off or on.

    A role change gives the new role at once: roles are read from the database on every
    request. Turning a login off ends their sessions at once (accounts/store.py).
    """
    if user_number == admin.user_number:
        raise AdminError("You cannot change your own login. Ask another admin.")
    before = _load(conn, admin, user_number)
    with conn.transaction():
        if role is not None and (role, brand_id) != (before.role, before.brand_id):
            _check_role(conn, admin, role, brand_id)
            conn.execute(
                "UPDATE accounts.users SET role = %s, brand_id = %s WHERE user_number = %s",
                (role, brand_id, user_number),
            )
            old_role = _role_text(before.role, before.brand_id)
            record(conn, admin, user_number, "role", old_role, _role_text(role, brand_id))
        if disabled is not None and disabled != before.disabled:
            conn.execute(
                "UPDATE accounts.users SET disabled_at = CASE WHEN %s THEN now() END "
                "WHERE user_number = %s",
                (disabled, user_number),
            )
            record(conn, admin, user_number, "login",
                   "off" if before.disabled else "on", "off" if disabled else "on")  # fmt: skip
    return _load(conn, admin, user_number)


def reset_password(conn: psycopg.Connection, admin: User, user_number: str) -> str:
    """Give another user a new temporary password. Their sessions end at once, and they
    must choose their own password at the next sign-in."""
    if user_number == admin.user_number:
        raise AdminError("Change your own password from your account instead.")
    _load(conn, admin, user_number)
    password = temporary_password()
    with conn.transaction():
        conn.execute(
            "UPDATE accounts.users SET password_hash = %s, must_change_password = true, "
            "password_version = password_version + 1 WHERE user_number = %s",
            (hash_password(password), user_number),
        )
        record(conn, admin, user_number, "password", None, "temporary password issued")
    return password


def list_changes(conn: psycopg.Connection, admin: User, limit: int = 100) -> list[Change]:
    rows = conn.execute(
        "SELECT change_number, changed_by, subject, field, old_value, new_value, changed_at "
        "FROM accounts.admin_changes WHERE threepl_id = %s "
        "ORDER BY changed_at DESC, change_number DESC LIMIT %s",
        (admin.threepl_id, limit),
    ).fetchall()
    return [Change(*r) for r in rows]


def _role_text(role: str, brand_id: str | None) -> str:
    return f"{role} ({brand_id})" if brand_id else role
