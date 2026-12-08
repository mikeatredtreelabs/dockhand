"""The supervisor's tools (component 10): look up an exception, and route a message.

The supervisor reads one free-text message (a note from floor staff, or a question from a
brand) and decides where it goes:

- `get_exception` looks up one open exception, to check the message is about it. It reads
  as the read-only agent user, within the run's 3PL, and within the message's brand if a
  brand sent it.
- `assign_agent` hands the message to the specialist for one open exception, with a short
  brief. The harness then starts that specialist's run (messages/route.py).
- `assign_brand_support` hands a brand's question about no open exception to the brand
  support agent, which answers it (decision 0017).
- `route_to_person` sends the message to a person, with the reason.

The routing tools end the supervisor's run when they work (`ends_run`): routing is the
supervisor's whole job, so there is nothing left for it to do. Before recording anything,
`assign_agent` checks in code, whatever the model asked:

- the exception exists, is open, belongs to the message's 3PL, and to the message's brand
  if a brand sent it (a brand can never steer work onto another brand's exception);
- the specialist is the one for the exception's type (the inventory agent only ever works
  count exceptions);
- (`assign_brand_support`) a brand sent the message: a floor staff note has no brand to
  answer;
- the message has not been routed already. The route's primary key is the message number,
  so a second route for the same message fails in the database.

A refusal raises ToolInputError, so the model is told why and the run does not end: it can
pick again, or send the message to a person. Routes are written by the recorder user,
which can only add rows to the dockhand tables, never change the warehouse.
"""

from typing import Any

import psycopg

from dockhand.agents.brand_support import BRAND_SUPPORT
from dockhand.agents.registry import BY_EXCEPTION_TYPE, SPECIALISTS
from dockhand.harness.conversation import ToolInputError
from dockhand.harness.tools import Field, RunScope, ToolSpec
from dockhand.tools.warehouse import scope_params, temporary_failures
from dockhand.warehouse.db import AgentConnection

Conn = psycopg.Connection | AgentConnection

EXCEPTION_NUMBER = Field(
    "exception",
    "string",
    "The exception's number, for example EXC-000012",
    max_length=10,
    pattern=r"EXC-\d{6}",
)
AGENT = Field(
    "agent",
    "string",
    "The specialist: " + ", ".join(sorted(SPECIALISTS)),
    max_length=20,
    pattern="|".join(sorted(SPECIALISTS)),
)
BRIEF = Field(
    "brief",
    "string",
    "One or two sentences for the specialist: what the message adds to the exception",
    max_length=300,
)
QUESTION = Field(
    "brief",
    "string",
    "One sentence for the brand support agent: what the brand is asking about",
    max_length=300,
)
REASON = Field(
    "reason", "string", "Why a person should handle the message, in a sentence", max_length=300
)

EXCEPTION_COLUMNS = """
    SELECT exception_number, type, brand_id, status, asn_number, count_number, order_number,
           details, created_at
    FROM exceptions
    WHERE exception_number = %s AND threepl_id = %s AND (%s::text IS NULL OR brand_id = %s)
"""


def routing_tools(reader: Conn, recorder: psycopg.Connection | None, run_id: str) -> list[ToolSpec]:
    """The supervisor's tools for one run.

    reader: the read-only agent user, for looking up exceptions.
    recorder: the recorder user, for writing the route. Without it (some tests) the routing
        tools say they are not set up.
    run_id: the supervisor's run, recorded with the route so each points to the other.
    """

    def get_exception(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        row = reader.execute(
            EXCEPTION_COLUMNS, (tool_input["exception"], *scope_params(scope))
        ).fetchone()
        if row is None:
            return f"No exception {tool_input['exception']} was found for this message's sender."
        number, kind, brand, status, asn, count, order, details, created = row
        return {
            "exception": number,
            "type": kind,
            "brand_id": brand,
            "status": status,
            "asn_number": asn,
            "count_number": count,
            "order_number": order,
            "details": details,
            "created_at": created.isoformat(),
        }

    def assign_agent(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        number, agent_name = tool_input["exception"], tool_input["agent"]
        row = reader.execute(EXCEPTION_COLUMNS, (number, *scope_params(scope))).fetchone()
        if row is None:
            raise ToolInputError(f"No exception {number} was found for this message's sender.")
        kind, brand, status = row[1], row[2], row[3]
        if status != "open":
            raise ToolInputError(f"{number} is already resolved; nothing is left to work on.")
        specialist = BY_EXCEPTION_TYPE.get(kind)
        if specialist is None or specialist.name != agent_name:
            right = specialist.name if specialist else "no agent"
            raise ToolInputError(f"{number} is a {kind} exception; it goes to {right}.")
        recorded = _record_route(
            recorder,
            scope,
            run_id,
            "assigned",
            exception_number=number,
            brand_id=brand,
            agent=agent_name,
            brief=tool_input["brief"],
        )
        return {
            "routed": recorded,
            "exception": number,
            "agent": agent_name,
            "status": "handed off; the specialist's run starts next",
        }

    def assign_brand_support(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        if scope.brand_id is None:
            raise ToolInputError(
                "Only a brand's message goes to brand support; this one is from floor staff."
            )
        recorded = _record_route(
            recorder,
            scope,
            run_id,
            "assigned",
            brand_id=scope.brand_id,
            agent=BRAND_SUPPORT.name,
            brief=tool_input["brief"],
        )
        return {
            "routed": recorded,
            "agent": BRAND_SUPPORT.name,
            "status": "handed off; the brand support agent's run starts next",
        }

    def route_to_person(scope: RunScope, tool_input: dict[str, Any]) -> Any:
        recorded = _record_route(
            recorder, scope, run_id, "person", brand_id=scope.brand_id, reason=tool_input["reason"]
        )
        return {"routed": recorded, "status": "sent to a person"}

    lookup = (
        "Look up one exception of this message's sender, to check whether the message is "
        "about it. Changes nothing."
    )
    return [
        ToolSpec(
            "get_exception",
            lookup,
            [EXCEPTION_NUMBER],
            temporary_failures(reader, get_exception),
        ),
        ToolSpec(
            "assign_agent",
            "Hand the message to the specialist for one open exception it is about. Ends "
            "your run; the specialist's run starts next.",
            [EXCEPTION_NUMBER, AGENT, BRIEF],
            temporary_failures(reader, assign_agent),
            ends_run=True,
        ),
        ToolSpec(
            "assign_brand_support",
            "Hand a brand's question that is about no open exception (an order, stock, an "
            "invoice, a refund) to the brand support agent, which answers the brand. Ends "
            "your run.",
            [QUESTION],
            assign_brand_support,
            ends_run=True,
        ),
        ToolSpec(
            "route_to_person",
            "Send the message to a person: it is about no open exception, asks for "
            "something no agent can do, or you are unsure. Ends your run.",
            [REASON],
            route_to_person,
            ends_run=True,
        ),
    ]


def _record_route(
    recorder: psycopg.Connection | None,
    scope: RunScope,
    run_id: str,
    outcome: str,
    *,
    brand_id: str | None,
    exception_number: str | None = None,
    agent: str | None = None,
    brief: str | None = None,
    reason: str | None = None,
) -> str:
    """Save the route; refuse if the run is not routing a message, or it is already routed."""
    if recorder is None:
        raise ToolInputError("Routing is not set up for this run.")
    if scope.message_number is None:
        raise ToolInputError("This run is not routing a message.")
    row = recorder.execute(
        """
        INSERT INTO dockhand.message_routes (message_number, threepl_id, brand_id, run_id,
                                             outcome, exception_number, agent, brief, reason)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (message_number) DO NOTHING
        RETURNING message_number
        """,
        (
            scope.message_number,
            scope.threepl_id,
            brand_id,
            run_id,
            outcome,
            exception_number,
            agent,
            brief,
            reason,
        ),
    ).fetchone()
    if row is None:
        raise ToolInputError(f"{scope.message_number} has already been routed.")
    return row[0]
