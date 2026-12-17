"""The warehouse's date and time in every task (agents/clock.py): the agent is told the
warehouse's "now" by code, so deadlines never depend on the model's own idea of today."""

from datetime import UTC, datetime, timedelta

from dockhand.agents.clock import describe_time, warehouse_now, with_warehouse_time
from dockhand.agents.common import load_exception, run_exception_agent
from dockhand.agents.damage import DAMAGE
from dockhand.evals.damage import FOUND_AT
from dockhand.evals.setup import eval_agents, set_warehouse_clock
from dockhand.harness.conversation import FinalAnswer

EVAL = eval_agents()["damage"]
SCENARIOS = {s.id: s for s in EVAL.scenarios()}


class ScriptedModel:
    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def test_the_sentence_names_the_weekday_date_and_time_in_utc():
    tuesday = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    assert "Tuesday 2026-12-01 15:00 UTC" in describe_time(tuesday)
    assert "not your own sense of today's date" in describe_time(tuesday)


def test_the_time_comes_from_the_simulators_clock(warehouse_conn, agent_conn):
    at = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
    set_warehouse_clock(warehouse_conn, at)
    assert warehouse_now(agent_conn) == at
    assert with_warehouse_time("Investigate.", agent_conn).startswith("Investigate.\n\n")


def test_without_a_connection_the_real_time_is_used():
    assert abs(warehouse_now(None) - datetime.now(UTC)) < timedelta(seconds=5)


def test_the_agent_is_told_the_warehouse_time_not_the_real_date(warehouse_conn, agent_conn):
    # The damage eval sets the clock an hour after the damage was found
    number = EVAL.load(warehouse_conn, SCENARIOS["01-carrier-claim"])
    record = load_exception(agent_conn, "damage", number)
    model = ScriptedModel([FinalAnswer("Done.", {})])

    run_exception_agent(DAMAGE, record, model, agent_conn)

    first_message = model.seen[0][0].text
    when = (FOUND_AT + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
    assert f"{when} UTC" in first_message
