"""Create the shared pieces of the tenant walls if they are missing (tenancy.sql).

Every reset that creates walled tables calls this first, so the roles and the
tenancy.web_can_see function exist before any policy names them.
"""

from pathlib import Path

import psycopg

TENANCY_FILE = Path(__file__).with_name("tenancy.sql")


def ensure_tenancy(conn: psycopg.Connection) -> None:
    conn.execute(TENANCY_FILE.read_text(encoding="utf-8"))
