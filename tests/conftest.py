"""Shared test fixtures.

Database tests use a separate database, dockhand_test, so running the tests never wipes
the data you are working with in the main dockhand database. The fixture creates that
database if it does not exist.

If PostgreSQL is not running, database tests are skipped locally (start it with
`docker compose up -d`). In CI they fail instead, so a broken database setup is never
silently skipped.
"""

import hashlib
import math
import os
import re
from datetime import UTC, datetime

import psycopg
import pytest

from dockhand.accounts.store import add_user, reset_accounts
from dockhand.approvals.demo import DEMO_SETTINGS
from dockhand.approvals.store import ApprovalQueue, reset_approvals
from dockhand.harness.budgets import RunLimits
from dockhand.knowledge.demo import demo_documents
from dockhand.knowledge.store import KnowledgeBase, add_document, reset_knowledge
from dockhand.messages.store import reset_messages
from dockhand.runs.ledger import RunLedger, reset_runs
from dockhand.sales.store import reset_sales
from dockhand.warehouse import catalog
from dockhand.warehouse.db import (
    connect,
    connect_actor,
    connect_agent,
    connect_recorder,
    reset_warehouse,
)

ADMIN_URL = os.environ.get(
    "TEST_ADMIN_DATABASE_URL", "postgresql://dockhand:dockhand@localhost:5433/dockhand"
)
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://dockhand:dockhand@localhost:5433/dockhand_test"
)
TEST_AGENT_DATABASE_URL = os.environ.get(
    "TEST_AGENT_DATABASE_URL",
    "postgresql://dockhand_agent:dockhand_agent@localhost:5433/dockhand_test",
)
TEST_ACTOR_DATABASE_URL = os.environ.get(
    "TEST_ACTOR_DATABASE_URL",
    "postgresql://dockhand_actor:dockhand_actor@localhost:5433/dockhand_test",
)
TEST_RECORDER_DATABASE_URL = os.environ.get(
    "TEST_RECORDER_DATABASE_URL",
    "postgresql://dockhand_recorder:dockhand_recorder@localhost:5433/dockhand_test",
)
TEST_AUTH_DATABASE_URL = os.environ.get(
    "TEST_AUTH_DATABASE_URL",
    "postgresql://dockhand_auth:dockhand_auth@localhost:5433/dockhand_test",
)
TEST_WEB_DATABASE_URL = os.environ.get(
    "TEST_WEB_DATABASE_URL",
    "postgresql://dockhand_web:dockhand_web@localhost:5433/dockhand_test",
)
TEST_APPROVER_DATABASE_URL = os.environ.get(
    "TEST_APPROVER_DATABASE_URL",
    "postgresql://dockhand_approver:dockhand_approver@localhost:5433/dockhand_test",
)
TEST_PORTAL_DATABASE_URL = os.environ.get(
    "TEST_PORTAL_DATABASE_URL",
    "postgresql://dockhand_portal:dockhand_portal@localhost:5433/dockhand_test",
)
TEST_TENANT_ADMIN_DATABASE_URL = os.environ.get(
    "TEST_TENANT_ADMIN_DATABASE_URL",
    "postgresql://dockhand_admin:dockhand_admin@localhost:5433/dockhand_test",
)
TEST_PUBLIC_DATABASE_URL = os.environ.get(
    "TEST_PUBLIC_DATABASE_URL",
    "postgresql://dockhand_public:dockhand_public@localhost:5433/dockhand_test",
)
START_TIME = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)


def _ensure_test_database() -> None:
    # CREATE DATABASE cannot run inside a transaction, hence autocommit
    with psycopg.connect(ADMIN_URL, autocommit=True, connect_timeout=3) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'dockhand_test'"
        ).fetchone()
        if not exists:
            admin.execute("CREATE DATABASE dockhand_test")


@pytest.fixture(scope="session")
def test_database() -> str:
    try:
        _ensure_test_database()
    except psycopg.OperationalError as error:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"PostgreSQL is not running ({error}). Start it with: docker compose up -d")
    return TEST_DATABASE_URL


@pytest.fixture
def warehouse_conn(test_database):
    """A connection to a freshly reset warehouse with the demo catalog loaded."""
    with connect(test_database) as conn:
        reset_warehouse(conn, START_TIME)
        yield conn


@pytest.fixture
def agent_conn(warehouse_conn):
    """A read-only agent connection to the same freshly reset test warehouse."""
    with connect_agent(TEST_AGENT_DATABASE_URL) as conn:
        yield conn


@pytest.fixture
def actor_conn(warehouse_conn):
    """The acting user's connection to the same test warehouse (component 7)."""
    with connect_actor(TEST_ACTOR_DATABASE_URL) as conn:
        yield conn


class WordEmbedder:
    """A fake embedding model for tests: no download, same answer every time.

    Each word is hashed to one of 384 positions, so texts that share words get similar
    vectors. That is enough to test storing, ranking and scope filtering; how well the real
    model understands meaning is checked by hand (docs/harness/04-context-manager.md).
    """

    name = "test-word-hash"
    dimensions = 384

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            position = int(hashlib.sha256(word.encode()).hexdigest(), 16) % self.dimensions
            vector[position] += 1.0
        length = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / length for value in vector]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


@pytest.fixture
def embedder() -> WordEmbedder:
    return WordEmbedder()


@pytest.fixture
def knowledge_base(warehouse_conn, agent_conn, embedder):
    """The demo knowledge base, loaded with the fake embedder, searched as the agent user."""
    reset_knowledge(warehouse_conn)
    for document in demo_documents():
        add_document(warehouse_conn, document, embedder)
    return KnowledgeBase(agent_conn, embedder)


# The demo-sized budget the ledger tests use: $5 a month, the default per-run limits
TEST_MONTHLY_USD = 5.00


@pytest.fixture
def ledger(warehouse_conn):
    """A freshly reset run ledger with a budget for the demo 3PL, used as the recorder user."""
    reset_runs(warehouse_conn, {catalog.THREEPL_ID: (TEST_MONTHLY_USD, RunLimits())})
    reset_messages(warehouse_conn)
    with connect_recorder(TEST_RECORDER_DATABASE_URL) as conn:
        yield RunLedger(conn)


@pytest.fixture
def approvals(warehouse_conn):
    """An empty approval queue with the demo 3PL's settings, used as the recorder user.

    The approval tables live in the dockhand schema, which the run ledger's reset creates.
    """
    reset_runs(warehouse_conn, {catalog.THREEPL_ID: (TEST_MONTHLY_USD, RunLimits())})
    reset_messages(warehouse_conn)
    reset_approvals(warehouse_conn, {catalog.THREEPL_ID: DEMO_SETTINGS})
    with connect_recorder(TEST_RECORDER_DATABASE_URL) as conn:
        yield ApprovalQueue(conn)


@pytest.fixture
def sales(warehouse_conn):
    """Fresh sales tables (demo requests, plans, subscriptions), with the demo 3PLs on the
    Starter plan from two months before this one."""
    reset_sales(warehouse_conn, datetime.now(UTC).date())
    yield warehouse_conn


# The password every test user gets (test database only)
TEST_PASSWORD = "correct horse battery"  # noqa: S105 - test database only, not a secret

# (email, name, 3PL, role, brand) for the account and web tests
TEST_USERS = (
    ("admin@redclay.example", "Rosa", catalog.THREEPL_ID, "admin", None),
    ("viewer@redclay.example", "Victor", catalog.THREEPL_ID, "viewer", None),
    ("supervisor@redclay.example", "Sam", catalog.THREEPL_ID, "supervisor", None),
    ("accounts@redclay.example", "Ava", catalog.THREEPL_ID, "account_manager", None),
    ("kettle@brands.example", "Kettle team", catalog.THREEPL_ID, "brand_user", "kettle-ridge"),
    ("switch@brands.example", "Switch team", catalog.THREEPL_ID, "brand_user", "switchgrass"),
    ("tide@brands.example", "Tide team", catalog.OTHER_THREEPL_ID, "brand_user", "tidewater"),
    ("admin@harborpoint.example", "Hana", catalog.OTHER_THREEPL_ID, "admin", None),
)


@pytest.fixture
def accounts(warehouse_conn):
    """Fresh accounts with TEST_USERS added, next to a freshly reset warehouse. Yields the
    development connection (for setup and for checking rows in the tests)."""
    reset_accounts(warehouse_conn)
    for email, name, threepl, role, brand in TEST_USERS:
        add_user(
            warehouse_conn,
            email=email,
            name=name,
            password=TEST_PASSWORD,
            threepl_id=threepl,
            role=role,
            brand_id=brand,
        )
    yield warehouse_conn


@pytest.fixture
def auth_conn(accounts):
    """The login desk's connection (dockhand_auth) to the test database."""
    with psycopg.connect(TEST_AUTH_DATABASE_URL, autocommit=True) as conn:
        yield conn


@pytest.fixture(autouse=True)
def answer_checks_off(request, monkeypatch):
    """Switch off the agents' answer checks (self-verification, agents/checks.py) and the
    harness's citation check unless a test is marked `answer_checks`.

    Most tests script a placeholder final answer, such as {"action": "adjust"}, because they
    test something else: permissions, approvals, routing, the ledger. A real check rejects
    such an answer and asks for a correction the script doesn't have. Tests of the checks
    themselves, and anything that should run with them, carry the marker.
    """
    if request.node.get_closest_marker("answer_checks"):
        return
    from dockhand.agents.common import AgentDefinition

    monkeypatch.setattr(AgentDefinition, "answer_check", lambda self, record: None)
    # Checked citations too (decision 0042): a placeholder answer cites no sources
    monkeypatch.setattr(AgentDefinition, "checks_sources", lambda self: False)
