"""Component 10: routing one message, from the supervisor's run to the specialist's.

1. The supervisor runs on the message (agents/supervisor.py). Its scope is the message's
   3PL, its brand if a brand sent it, and the message number, all set here from the
   message record, never by the model. It has no approval queue and no checkpoint: its
   routing tools only record a route, and a routing run is short enough to start again.
2. Its run ends when a routing tool works (`ends_run`). If it ends any other way (a limit,
   a final answer instead of a route, routing switched off for the 3PL), the harness sends
   the message to a person, so every message gets a route.
3. For a hand-off, the harness checks again that the exception is still open and the
   sender's, chooses the specialist's run id, and claims the hand-off in the database (one
   per message). Only then does the specialist run, with the message and the brief added
   to its task as information. From there it is an ordinary specialist run: its own
   tools, its own limits, its own permission checks and approvals.
4. A brand's question about no open exception goes to the brand support agent instead
   (decision 0017). The harness checks a brand sent it, claims the hand-off the same way,
   and runs brand support on the message itself (common.py, run_message_agent).

Guardrails (decision 0039): when a checker model is given, a brand's message is screened
first (agents/message_screen.py); abuse, off-topic text and manipulation go to a person
and no agent runs. And when brand support pauses on a drafted reply, the reply checker
(agents/reply_check.py) reads it, so its verdict is on the approval page for the person.

The two runs are linked both ways: the route records the supervisor's run, the hand-off
the specialist's, the supervisor's trace ends with a `handed_off` event naming the
specialist's run, and the specialist's `run_started` event names its parent.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime

from dockhand.agents import supervisor
from dockhand.agents.brand_support import BRAND_SUPPORT
from dockhand.agents.clock import with_warehouse_time
from dockhand.agents.common import (
    Handoff,
    instructions_for,
    load_exception,
    run_exception_agent,
    run_message_agent,
)
from dockhand.agents.message_screen import screen_message
from dockhand.agents.registry import BY_EXCEPTION_TYPE
from dockhand.agents.reply_check import review_held_reply
from dockhand.agents.supervisor import Message
from dockhand.approvals.store import ApprovalQueue, load_settings
from dockhand.events.store import EventStore
from dockhand.harness.context import DEFAULT_TOKEN_BUDGET, ContextManager, model_summarizer
from dockhand.harness.events import EventStream, new_run_id
from dockhand.harness.loop import Model, RunResult, run_agent
from dockhand.harness.permissions import PermissionHook, Settings, fingerprint, load_policy
from dockhand.harness.routing import ModelRouter, RoutedModel, pick_model
from dockhand.harness.tools import RunScope, ToolRegistry
from dockhand.knowledge.store import KnowledgeBase
from dockhand.messages.store import (
    Conn,
    Route,
    claim_handoff,
    load_route,
    open_exceptions,
    record_person_route,
)
from dockhand.runs.ledger import RunLedger
from dockhand.tools.routing import routing_tools

NO_ROUTE = "The supervisor did not choose a route."
GONE = "The exception the supervisor chose is no longer open, or no longer the sender's."
NOT_A_BRAND = "Only a brand's message goes to brand support."


class RoutingError(Exception):
    """A message that cannot be routed now, for example one routed already."""


@dataclass(frozen=True)
class Routed:
    """What happened to one message."""

    supervisor: RunResult  # the screen's run instead, if the screen stopped the message
    route: Route
    specialist: RunResult | None = None  # set when the message was handed off
    screen: RunResult | None = None  # the input screen's run, if it ran
    reply_check: RunResult | None = None  # the reply checker's run, if a reply was held


def route_message(
    message: Message,
    new_model: Callable[[], Model | ModelRouter],
    reader: Conn,
    ledger: RunLedger,
    *,
    knowledge: KnowledgeBase | None = None,
    actor_conn: Conn | None = None,
    approvals: ApprovalQueue | None = None,
    token_budget: int = DEFAULT_TOKEN_BUDGET,
    settings: Settings | None = None,
    hand_off: bool = True,
    checker: Callable[[], Model | ModelRouter] | None = None,
) -> Routed:
    """Route one message, and run the specialist if the supervisor hands it off.

    new_model: makes a fresh model client for each run, so each run's calls are its own.
    reader: the read-only agent user. ledger: the recorder user's ledger, which also
        records routes, hand-offs and events.
    settings: the 3PL's action settings; by default read from the database.
    hand_off: False stops after the route is recorded, without starting the specialist
        (the supervisor's evals score the route alone).
    checker: makes a model client for the checkers (decision 0039): the input screen on a
        brand's message, and the reply checker on a drafted reply. None runs neither
        (tests and the supervisor's evals).
    """
    recorder = ledger.conn
    if load_route(recorder, message.message_number) is not None:
        raise RoutingError(f"{message.message_number} has already been routed.")

    screen = None
    if checker is not None and message.sender == "brand":
        screened = screen_message(message, checker(), reader, ledger)
        screen = screened.run
        if not screened.passed:
            record_person_route(recorder, message, screen.run_id, screened.reason)
            return Routed(screen, load_route(recorder, message.message_number), screen=screen)

    # Model routing (decision 0027): the supervisor's own route picks its model
    model = pick_model(new_model(), supervisor.NAME)
    model_name = str(getattr(model, "model", type(model).__name__))
    policy = load_policy()
    started_at = datetime.now(UTC)

    events = EventStream()
    store = EventStore(recorder)
    instructions = instructions_for(supervisor.INSTRUCTIONS, reader, message.threepl_id)
    version = fingerprint(instructions)
    store.save_instructions(version, supervisor.NAME, instructions)
    events.sinks.append(store.sink(message.threepl_id, message.brand_id))

    # The scope comes from the message record: a brand's message reaches only that brand's
    # exceptions; a floor staff note reaches every brand of its 3PL
    scope = RunScope(
        threepl_id=message.threepl_id,
        brand_id=message.brand_id,
        message_number=message.message_number,
    )
    registry = ToolRegistry()
    for spec in routing_tools(reader, recorder, events.run_id):
        registry.register(spec)
    tools = registry.bind(scope, supervisor.TOOL_NAMES)

    task = supervisor.describe_message(
        message, open_exceptions(reader, message, supervisor.MAX_LISTED)
    )
    task = with_warehouse_time(task, reader)  # the warehouse's clock, not the model's
    budget = ledger.budget_for(message.threepl_id, supervisor.LIMITS)
    events.emit(
        "run_started",
        agent=supervisor.NAME,
        subject=message.message_number,
        threepl_id=message.threepl_id,
        brand_id=message.brand_id,
        model=model_name,
        instructions_version=version,
        policy_version=policy.fingerprint,
        tools=supervisor.TOOL_NAMES,
        limits=asdict(budget.limits),
        task=task,
    )
    if isinstance(model, RoutedModel):
        model.attach(events)
    # No approval queue: a routing call the 3PL has not switched on is not run, and the
    # message goes to a person below
    permissions = PermissionHook(
        policy, settings if settings is not None else load_settings(recorder, message.threepl_id)
    )
    result = run_agent(
        model,
        instructions,
        task,
        tools,
        context=ContextManager(summarize=model_summarizer(model), token_budget=token_budget),
        budget=budget,
        permissions=permissions,
        events=events,
    )
    ledger.record(
        result,
        threepl_id=message.threepl_id,
        brand_id=message.brand_id,
        agent=supervisor.NAME,
        subject=message.message_number,
        model=model_name,
        started_at=started_at,
    )

    route = load_route(recorder, message.message_number)
    if route is None:
        record_person_route(recorder, message, result.run_id, NO_ROUTE)
        events.emit("message_routed", outcome="person", reason=NO_ROUTE)
        return Routed(result, load_route(recorder, message.message_number), screen=screen)
    if route.outcome == "person" or not hand_off:
        return Routed(result, route, screen=screen)
    routed = _hand_off(
        message,
        route,
        result,
        events,
        new_model,
        reader,
        ledger,
        knowledge,
        actor_conn,
        approvals,
        token_budget,
    )
    # The reply checker reads a drafted reply brand support paused on, so its verdict is
    # waiting on the approval page when the person opens it
    reply_check = None
    if checker is not None and routed.specialist is not None:
        reply_check = review_held_reply(routed.specialist, message, checker(), reader, ledger)
    return replace(routed, screen=screen, reply_check=reply_check)


def _hand_off(
    message: Message,
    route: Route,
    parent: RunResult,
    events: EventStream,
    new_model: Callable[[], Model | ModelRouter],
    reader: Conn,
    ledger: RunLedger,
    knowledge: KnowledgeBase | None,
    actor_conn: Conn | None,
    approvals: ApprovalQueue | None,
    token_budget: int,
) -> Routed:
    """Start the specialist for an assigned message, after checking again in code."""
    recorder = ledger.conn
    if route.agent == BRAND_SUPPORT.name:
        return _hand_to_brand_support(
            message, route, parent, events, new_model, reader, ledger, knowledge, actor_conn,
            approvals, token_budget,
        )  # fmt: skip
    specialist = BY_EXCEPTION_TYPE.get(_exception_type(reader, route.exception_number))
    try:
        record = load_exception(reader, specialist.exception_type, route.exception_number)
    except (AttributeError, LookupError):
        record = None
    still_valid = (
        record is not None
        and specialist.name == route.agent
        and record.threepl_id == message.threepl_id
        and (message.brand_id is None or record.brand_id == message.brand_id)
        and _is_open(reader, record.exception_number)
    )
    if not still_valid:
        # The route stays as the supervisor chose it; no specialist starts, and the trace
        # says why. A person picks the message up from the messages list.
        events.emit("handoff_refused", reason=GONE, exception=route.exception_number)
        return Routed(parent, route)

    child_run_id = new_run_id()
    if not claim_handoff(recorder, message.message_number, child_run_id):
        raise RoutingError(f"{message.message_number} has already been handed off.")
    events.emit(
        "handed_off",
        child_run_id=child_run_id,
        agent=specialist.name,
        exception=record.exception_number,
    )
    handoff = Handoff(
        run_id=child_run_id,
        parent_run_id=parent.run_id,
        message_number=message.message_number,
        sender=message.sender,
        body=message.body,
        brief=route.brief or "",
    )
    child = run_exception_agent(
        specialist,
        record,
        new_model(),
        reader,
        knowledge,
        token_budget,
        ledger,
        actor_conn=actor_conn,
        approvals=approvals,
        handoff=handoff,
    )
    return Routed(parent, load_route(recorder, message.message_number), child)


def _exception_type(reader: Conn, exception_number: str | None) -> str | None:
    row = reader.execute(
        "SELECT type FROM exceptions WHERE exception_number = %s", (exception_number,)
    ).fetchone()
    return row[0] if row else None


def _is_open(reader: Conn, exception_number: str) -> bool:
    row = reader.execute(
        "SELECT status FROM exceptions WHERE exception_number = %s", (exception_number,)
    ).fetchone()
    return row is not None and row[0] == "open"


def _hand_to_brand_support(
    message: Message,
    route: Route,
    parent: RunResult,
    events: EventStream,
    new_model: Callable[[], Model | ModelRouter],
    reader: Conn,
    ledger: RunLedger,
    knowledge: KnowledgeBase | None,
    actor_conn: Conn | None,
    approvals: ApprovalQueue | None,
    token_budget: int,
) -> Routed:
    """Start the brand support agent on a brand's message, after checking again in code."""
    if message.sender != "brand" or message.brand_id is None:
        events.emit("handoff_refused", reason=NOT_A_BRAND)
        return Routed(parent, route)
    child_run_id = new_run_id()
    if not claim_handoff(ledger.conn, message.message_number, child_run_id):
        raise RoutingError(f"{message.message_number} has already been handed off.")
    events.emit("handed_off", child_run_id=child_run_id, agent=BRAND_SUPPORT.name)
    handoff = Handoff(
        run_id=child_run_id,
        parent_run_id=parent.run_id,
        message_number=message.message_number,
        sender=message.sender,
        body=message.body,
        brief=route.brief or "",
    )
    child = run_message_agent(
        BRAND_SUPPORT,
        message,
        new_model(),
        reader,
        knowledge,
        token_budget,
        ledger,
        actor_conn=actor_conn,
        approvals=approvals,
        handoff=handoff,
    )
    return Routed(parent, load_route(ledger.conn, message.message_number), child)
