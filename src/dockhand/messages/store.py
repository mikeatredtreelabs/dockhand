"""Reading messages, the open exceptions they may be about, and what happened to each.

Messages and exceptions live in the warehouse tables and are read as the read-only agent
user. Routes and hand-offs live in the dockhand schema and are added by the recorder user
(tools/routing.py writes a supervisor's route; messages/route.py writes the rest). The
brand support agent's escalations and approved replies are added by its tools, as the
acting user (tools/brand_support.py), and read back here by the recorder.
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from dockhand import privacy
from dockhand.agents.supervisor import Message, OpenException
from dockhand.tenancy import ensure_tenancy
from dockhand.warehouse.db import AgentConnection

Conn = psycopg.Connection | AgentConnection

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def reset_messages(conn: psycopg.Connection) -> None:
    """Drop and recreate Dockhand's message tables: routes, hand-offs, escalations, replies.

    Setup, so it runs as the development user. Needs the dockhand schema (the run ledger's
    reset), and leaves the ledger and budgets alone.
    """
    with conn.transaction():
        ensure_tenancy(conn)  # the walls in the file call tenancy.web_can_see
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Route:
    """Where one message went."""

    message_number: str
    outcome: str  # "assigned" or "person"
    run_id: str | None  # the supervisor's run
    exception_number: str | None
    agent: str | None
    brief: str | None
    reason: str | None
    routed_at: datetime
    child_run_id: str | None = None  # the specialist's run, once handed off


def _message(row: tuple) -> Message:
    """A message as agents see it: personal data in its body masked (privacy.py, decision
    0038), so none of it reaches the model, the run's checkpoints or the event stream. Every
    message an agent reads is loaded through here."""
    number, threepl_id, brand_id, sender, body, received_at = row
    return Message(number, threepl_id, brand_id, sender, privacy.mask(body), received_at)


def load_message(conn: Conn, message_number: str) -> Message:
    row = conn.execute(
        "SELECT message_number, threepl_id, brand_id, sender, body, received_at "
        "FROM messages WHERE message_number = %s",
        (message_number,),
    ).fetchone()
    if row is None:
        raise LookupError(f"No message {message_number} was found.")
    return _message(row)


def oldest_unrouted(reader: Conn, recorder: psycopg.Connection) -> Message:
    """The oldest message with no route yet."""
    routed = {n for (n,) in recorder.execute("SELECT message_number FROM dockhand.message_routes")}
    rows = reader.execute(
        "SELECT message_number, threepl_id, brand_id, sender, body, received_at "
        "FROM messages ORDER BY received_at, message_number"
    ).fetchall()
    for row in rows:
        if row[0] not in routed:
            return _message(row)
    raise LookupError("Every message has been routed.")


def list_messages(conn: Conn, limit: int = 20) -> list[Message]:
    rows = conn.execute(
        "SELECT message_number, threepl_id, brand_id, sender, body, received_at "
        "FROM messages ORDER BY received_at DESC, message_number DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [_message(row) for row in rows]


def open_exceptions(conn: Conn, message: Message, limit: int) -> list[OpenException]:
    """The open exceptions a message may be about: its brand's, or every brand's of its 3PL
    for a note from floor staff. Newest first."""
    rows = conn.execute(
        """
        SELECT exception_number, type, brand_id, asn_number, order_number, details
        FROM exceptions
        WHERE status = 'open' AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
        ORDER BY created_at DESC, exception_number DESC
        LIMIT %s
        """,
        (message.threepl_id, message.brand_id, message.brand_id, limit),
    ).fetchall()
    return [OpenException(*row) for row in rows]


def load_route(recorder: psycopg.Connection, message_number: str) -> Route | None:
    row = recorder.execute(
        """
        SELECT r.message_number, r.outcome, r.run_id, r.exception_number, r.agent, r.brief,
               r.reason, r.routed_at, h.child_run_id
        FROM dockhand.message_routes r
        LEFT JOIN dockhand.message_handoffs h USING (message_number)
        WHERE r.message_number = %s
        """,
        (message_number,),
    ).fetchone()
    return Route(*row) if row else None


def all_routes(recorder: psycopg.Connection, threepl_id: str) -> dict[str, Route]:
    rows = recorder.execute(
        """
        SELECT r.message_number, r.outcome, r.run_id, r.exception_number, r.agent, r.brief,
               r.reason, r.routed_at, h.child_run_id
        FROM dockhand.message_routes r
        LEFT JOIN dockhand.message_handoffs h USING (message_number)
        WHERE r.threepl_id = %s
        """,
        (threepl_id,),
    ).fetchall()
    return {row[0]: Route(*row) for row in rows}


def record_person_route(
    recorder: psycopg.Connection, message: Message, run_id: str | None, reason: str
) -> bool:
    """Send a message to a person, unless it already has a route. True if this recorded it."""
    row = recorder.execute(
        """
        INSERT INTO dockhand.message_routes (message_number, threepl_id, brand_id, run_id,
                                             outcome, reason)
        VALUES (%s, %s, %s, %s, 'person', %s)
        ON CONFLICT (message_number) DO NOTHING
        RETURNING message_number
        """,
        (message.message_number, message.threepl_id, message.brand_id, run_id, reason),
    ).fetchone()
    return row is not None


def claim_handoff(recorder: psycopg.Connection, message_number: str, child_run_id: str) -> bool:
    """Record that a specialist's run is starting for a message. The primary key allows one
    hand-off per message, so two programs routing the same message cannot both start one.
    True if this call made the claim."""
    row = recorder.execute(
        """
        INSERT INTO dockhand.message_handoffs (message_number, child_run_id)
        VALUES (%s, %s)
        ON CONFLICT (message_number) DO NOTHING
        RETURNING message_number
        """,
        (message_number, child_run_id),
    ).fetchone()
    return row is not None


@dataclass(frozen=True)
class Answer:
    """What the brand support agent did with a brand's message."""

    escalation: str | None  # why it was handed to a person, if it was
    reply: str | None  # the reply in the brand's outbox, once a person approved it
    approval_number: str | None  # the approval the reply was sent under


def all_answers(recorder: psycopg.Connection, threepl_id: str) -> dict[str, Answer]:
    rows = recorder.execute(
        """
        SELECT m.message_number, e.reason, r.body, r.approval_number
        FROM (SELECT message_number FROM dockhand.escalations WHERE threepl_id = %s
              UNION
              SELECT message_number FROM dockhand.brand_replies WHERE threepl_id = %s) m
        LEFT JOIN dockhand.escalations e USING (message_number)
        LEFT JOIN dockhand.brand_replies r USING (message_number)
        """,
        (threepl_id, threepl_id),
    ).fetchall()
    return {row[0]: Answer(*row[1:]) for row in rows}


# --- For the brand portal's Questions page (api/portal.py) ----------------------------
#
# Read as the data desk (dockhand_web) on a connection scoped to the signed-in brand. A
# question is added as the question desk (dockhand_portal), which can only add one for that
# brand, at most 10 in a day (its insert policy). Where each question stands is worked out
# from Dockhand's records:
#
#   answered        a reply was approved and sent (an escalation's holding reply counts)
#   waiting         not routed yet: the worker has not picked it up
#   being_answered  with brand support, whose run is under way or paused for approval
#   with_team       routed to a person, to a specialist for an open exception, or brand
#                   support finished without a reply (its draft rejected, or a limit)

_QUESTIONS_SQL = """
SELECT m.message_number, m.body, m.source, m.asked_by, m.asked_at,
       CASE
           WHEN r.message_number IS NOT NULL THEN 'answered'
           WHEN mr.message_number IS NULL THEN 'waiting'
           WHEN mr.outcome = 'assigned' AND mr.agent = 'brand_support'
                AND coalesce((SELECT a.status FROM dockhand.agent_runs a
                              WHERE a.run_id = h.child_run_id
                              ORDER BY a.part DESC LIMIT 1), 'paused') = 'paused'
               THEN 'being_answered'
           ELSE 'with_team'
       END AS status,
       r.body AS reply, r.sent_at AS replied_at
FROM messages m
LEFT JOIN dockhand.message_routes mr ON mr.message_number = m.message_number
LEFT JOIN dockhand.message_handoffs h ON h.message_number = m.message_number
LEFT JOIN dockhand.brand_replies r ON r.message_number = m.message_number
WHERE m.threepl_id = %s AND m.brand_id = %s AND m.sender = 'brand'
ORDER BY m.asked_at DESC, m.message_number DESC
LIMIT 50
"""


def brand_questions(conn: psycopg.Connection, threepl: str, brand: str) -> list[dict]:
    """The brand's newest 50 messages (portal questions and emails), each with its status
    and the approved reply, if any. Never the supervisor's brief or reason."""
    return conn.cursor(row_factory=dict_row).execute(_QUESTIONS_SQL, (threepl, brand)).fetchall()


def asked_today(conn: psycopg.Connection, threepl: str, brand: str) -> int:
    """Portal questions the brand asked in the last 24 hours."""
    return conn.execute(
        "SELECT count(*) FROM messages WHERE threepl_id = %s AND brand_id = %s "
        "AND source = 'portal' AND asked_at > now() - interval '1 day'",
        (threepl, brand),
    ).fetchone()[0]


def lock_brand_questions(desk: psycopg.Connection, threepl: str, brand: str) -> None:
    """Make two questions sent at once wait for each other, so both cannot slip under the
    limits. The lock lasts until the desk's transaction ends."""
    desk.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"portal:{threepl}:{brand}",))


def add_question(desk: psycopg.Connection, threepl: str, brand: str, body: str, asked_by: str):
    """Add a brand's question as a message, received at the simulator's current time. The
    database sets when it was asked. Returns (message_number, asked_at)."""
    return desk.execute(
        """
        INSERT INTO messages (threepl_id, brand_id, sender, body, received_at, source,
                              asked_by)
        VALUES (%s, %s, 'brand', %s, (SELECT sim_time FROM simulator_clock WHERE id = 1),
                'portal', %s)
        RETURNING message_number, asked_at
        """,
        (threepl, brand, body, asked_by),
    ).fetchone()
