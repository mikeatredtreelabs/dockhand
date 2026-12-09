"""Database connections for the web app: one per request, as one of two users.

- The login desk (dockhand_auth) checks passwords and sessions. It cannot read warehouse
  data.
- The data desk (dockhand_web) reads warehouse rows, inside a transaction whose tenant
  scope is set from the signed-in user's session. Row-level security (warehouse/schema.sql)
  then hides every row of another 3PL, or of another brand for a brand user.
"""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

from dockhand.accounts.roles import is_staff
from dockhand.accounts.store import User

# The longest one web query may take, in milliseconds, so a slow query cannot tie up the app
WEB_STATEMENT_TIMEOUT_MS = 5000
CONNECT_TIMEOUT_S = 5


def connect_auth(url: str) -> psycopg.Connection:
    return psycopg.connect(url, autocommit=True, connect_timeout=CONNECT_TIMEOUT_S)


def brand_scope(user: User) -> str:
    """The value of dockhand.brand_id for this user: their brand, or '*' (every brand of
    their 3PL) for the 3PL's own staff. A brand user without a brand gets no rows at all."""
    if is_staff(user.role):
        return "*"
    return user.brand_id or ""


@contextmanager
def scoped_connection(url: str, user: User, read_only: bool = True) -> Iterator[psycopg.Connection]:
    """A connection whose queries see only this user's 3PL and brand, in one transaction.

    Read only unless asked otherwise (the decision desk writes a decision). The scope is set
    with set_config(..., true), which lasts until the transaction ends, so it can never carry
    over to another request.
    """
    options = "-c search_path=warehouse,public "
    if read_only:
        options += "-c default_transaction_read_only=on "
    options += f"-c statement_timeout={WEB_STATEMENT_TIMEOUT_MS}"
    with (
        psycopg.connect(url, options=options, connect_timeout=CONNECT_TIMEOUT_S) as conn,
        conn.transaction(),
    ):
        conn.execute(
            "SELECT set_config('dockhand.threepl_id', %s, true), "
            "set_config('dockhand.brand_id', %s, true)",
            (user.threepl_id, brand_scope(user)),
        )
        yield conn
