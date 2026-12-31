"""Checked citations: every source an answer cites must be a knowledge excerpt the run was
actually given (harness/checks.py, decision 0042).

These tests keep the checks on (the `answer_checks` marker; conftest.py switches them off
for tests about other things).
"""

from datetime import UTC, datetime

import pytest

from dockhand.agents.prompt_files import load_prompt
from dockhand.agents.registry import ALL_AGENTS
from dockhand.evals.scenarios import _parse, demo_source_labels
from dockhand.evals.scoring import score
from dockhand.harness.checks import CHECK_NOTE, citation_problems, same_source
from dockhand.harness.context import ContextManager, Snippet
from dockhand.harness.conversation import FinalAnswer, HarnessNote, ModelError, UserMessage
from dockhand.harness.loop import RunResult, run_agent
from dockhand.harness.state import RunState

pytestmark = pytest.mark.answer_checks

SHORTAGES = "Kettle Ridge Coffee: handling rules > Receiving shortages"
RECOUNT = "Receiving shortages and overages > Confirm the count first"
GIVEN = [SHORTAGES, RECOUNT]


class ScriptedModel:
    """Replies with a fixed list of actions, in order, and records what it was shown."""

    calls: list = []

    def __init__(self, actions):
        self.actions = list(actions)
        self.seen = []

    def next_action(self, system, conversation, tools, seconds_left=None):
        self.seen.append(list(conversation))
        return self.actions.pop(0)


def knowledge(*labels):
    """A context manager whose search returns one excerpt for each label."""
    return ContextManager(retrieve=lambda task: [Snippet(label, "text") for label in labels])


# --- The check ------------------------------------------------------------------------------


def test_sources_that_were_given_pass():
    assert citation_problems({"sources": [SHORTAGES]}, GIVEN) == []


def test_a_source_that_was_not_given_is_named():
    (problem,) = citation_problems({"sources": [SHORTAGES, "Made-up rules > Shortages"]}, GIVEN)
    assert '"Made-up rules > Shortages"' in problem and "not among" in problem


def test_capital_letters_and_extra_spaces_do_not_count():
    assert (
        citation_problems(
            {"sources": ["kettle ridge coffee: handling rules >  receiving shortages"]}, GIVEN
        )
        == []
    )
    assert same_source("  A  >  B ") == same_source("a > b")


def test_an_empty_list_is_allowed_when_nothing_applied():
    assert citation_problems({"sources": []}, GIVEN) == []


def test_a_run_given_knowledge_must_say_what_it_relied_on():
    (problem,) = citation_problems({"action": "hold"}, GIVEN)
    assert '"sources" is missing' in problem


def test_a_run_given_no_knowledge_needs_no_sources_but_may_not_invent_one():
    assert citation_problems({"action": "hold"}, []) == []
    assert citation_problems({"sources": []}, []) == []
    assert len(citation_problems({"sources": [SHORTAGES]}, [])) == 1


def test_sources_must_be_a_list_of_labels():
    assert citation_problems({"sources": SHORTAGES}, GIVEN) == [
        '"sources" must be a list of source labels'
    ]
    assert citation_problems({"sources": [3]}, GIVEN) == [
        '"sources" must be a list of source labels'
    ]


def test_an_answer_without_findings_fails_only_if_knowledge_was_given():
    assert citation_problems(None, GIVEN) == ['the answer has no "findings"']
    assert citation_problems(None, []) == []


def test_a_long_invented_label_is_cut_short():
    (problem,) = citation_problems({"sources": ["x" * 500]}, GIVEN)
    assert len(problem) < 250 and "..." in problem


# --- The loop -------------------------------------------------------------------------------


def test_a_correctly_cited_answer_ends_the_run_normally():
    model = ScriptedModel([FinalAnswer("Accept it.", {"sources": [SHORTAGES]})])
    result = run_agent(model, "system", "task", [], context=knowledge(*GIVEN), check_sources=True)
    assert (result.status, result.stop_reason) == ("completed", "final_answer")
    assert result.knowledge_sources == GIVEN
    checked = [e for e in result.events if e.kind == "answer_checked"]
    assert [e.data["passed"] for e in checked] == [True]


def test_an_invented_source_gets_one_correction_turn():
    model = ScriptedModel(
        [
            FinalAnswer("Accept it.", {"sources": ["Invented > Rule"]}),
            FinalAnswer("Accept it.", {"sources": [SHORTAGES]}),
        ]
    )
    result = run_agent(model, "system", "task", [], context=knowledge(*GIVEN), check_sources=True)
    assert (result.status, result.stop_reason) == ("completed", "final_answer")
    (note,) = [e for e in model.seen[1] if isinstance(e, HarnessNote)]
    assert note.text.startswith(CHECK_NOTE.split("{problems}")[0])
    assert '"Invented > Rule"' in note.text


def test_an_answer_still_citing_an_invented_source_is_flagged():
    wrong = FinalAnswer("Accept it.", {"sources": ["Invented > Rule"]})
    model = ScriptedModel([wrong, wrong])
    result = run_agent(model, "system", "task", [], context=knowledge(*GIVEN), check_sources=True)
    assert (result.status, result.stop_reason) == ("completed", "check_failed")
    assert len(result.check_problems) == 1


def test_citations_are_not_checked_unless_asked():
    model = ScriptedModel([FinalAnswer("Accept it.", {"sources": ["Invented > Rule"]})])
    result = run_agent(model, "system", "task", [], context=knowledge(*GIVEN))
    assert (result.status, result.stop_reason) == ("completed", "final_answer")
    assert not [e for e in result.events if e.kind == "answer_checked"]


def test_the_agents_check_and_the_citation_check_share_one_correction_turn():
    def wants_seven(answer, conversation):
        value = (answer.findings or {}).get("units")
        return [] if value == 7 else [f'"units" is {value!r}, but the records show 7']

    model = ScriptedModel(
        [
            FinalAnswer("Six.", {"units": 6, "sources": ["Invented > Rule"]}),
            FinalAnswer("Seven.", {"units": 7, "sources": [RECOUNT]}),
        ]
    )
    result = run_agent(
        model,
        "system",
        "task",
        [],
        context=knowledge(*GIVEN),
        check=wants_seven,
        check_sources=True,
    )
    assert (result.status, result.stop_reason) == ("completed", "final_answer")
    (note,) = [e for e in model.seen[1] if isinstance(e, HarnessNote)]
    assert '"units" is 6' in note.text and '"Invented > Rule"' in note.text


def test_the_same_problem_from_both_checks_is_said_once():
    def needs_findings(answer, conversation):
        return [] if answer.findings else ['the answer has no "findings"']

    model = ScriptedModel([FinalAnswer("No findings."), FinalAnswer("Still none.")])
    result = run_agent(
        model,
        "system",
        "task",
        [],
        context=knowledge(*GIVEN),
        check=needs_findings,
        check_sources=True,
    )
    assert result.check_problems == ['the answer has no "findings"']


def saved_state(sources):
    return RunState(
        run_id="R-000000000003",
        part=2,
        step=1,
        status="running",
        started_at=datetime.now(UTC),
        system_prompt="system with knowledge",
        task="task",
        conversation=[UserMessage("task")],
        sources=sources,
    )


def test_a_resumed_run_checks_against_what_the_run_was_first_given():
    model = ScriptedModel(
        [
            FinalAnswer("Accept it.", {"sources": ["Invented > Rule"]}),
            FinalAnswer("Accept it.", {"sources": [RECOUNT]}),
        ]
    )
    # A resumed part searches nothing: its sources come from the saved state
    result = run_agent(model, "system", "task", [], resume=saved_state(GIVEN), check_sources=True)
    assert (result.status, result.stop_reason) == ("completed", "final_answer")
    assert result.knowledge_sources == GIVEN
    checked = [e for e in result.events if e.kind == "answer_checked"]
    assert [e.data["passed"] for e in checked] == [False, True]


def test_a_run_saved_before_sources_were_kept_is_not_citation_checked():
    model = ScriptedModel([FinalAnswer("Accept it.", {"sources": ["Anything > At all"]})])
    result = run_agent(model, "system", "task", [], resume=saved_state(None), check_sources=True)
    assert (result.status, result.stop_reason) == ("completed", "final_answer")
    assert result.knowledge_sources is None


def test_the_sources_are_kept_in_the_saved_state():
    saved = []
    model = ScriptedModel([FinalAnswer("Accept it.", {"sources": [SHORTAGES]})])
    run_agent(
        model,
        "system",
        "task",
        [],
        context=knowledge(*GIVEN),
        checkpoint=saved.append,
        check_sources=True,
    )
    assert saved[-1].sources == GIVEN
    assert RunState.from_json(saved[-1].to_json()).sources == GIVEN
    # A state saved before this change has no sources and loads as None
    data = saved[-1].to_json()
    del data["sources"]
    assert RunState.from_json(data).sources is None


def test_a_flagged_answer_after_a_pause_keeps_its_citation_problem():
    class Unreachable:
        calls: list = []

        def next_action(self, system, conversation, tools, seconds_left=None):
            raise ModelError("no reply")

    state = saved_state(GIVEN)
    state.conversation = [
        UserMessage("task"),
        FinalAnswer("Accept it.", {"sources": ["Invented > Rule"]}),
        HarnessNote("the problems"),
    ]
    state.checks_left = 0
    result = run_agent(Unreachable(), "system", "task", [], resume=state, check_sources=True)
    assert (result.status, result.stop_reason) == ("completed", "check_failed")
    assert len(result.check_problems) == 1 and "Invented > Rule" in result.check_problems[0]


# --- The agents -----------------------------------------------------------------------------

SEARCHING_AGENTS = {"receiving", "inventory", "fulfillment", "damage", "billing", "brand_support"}


def test_every_agent_that_searches_the_knowledge_base_has_its_citations_checked():
    agents = {agent.name: agent for agent in ALL_AGENTS.values()}
    assert set(agents) == SEARCHING_AGENTS
    for name in SEARCHING_AGENTS:
        assert agents[name].checks_sources(), name
        assert '"sources"' in load_prompt(name), name


def test_agents_that_search_nothing_are_not_citation_checked():
    """The briefing and the two checkers get no knowledge, so they cite nothing. (The
    supervisor has its own runner and no knowledge search either.)"""
    from dockhand.agents.briefing import BRIEFING
    from dockhand.agents.message_screen import MESSAGE_SCREEN
    from dockhand.agents.reply_check import REPLY_CHECK

    for agent in (BRIEFING, MESSAGE_SCREEN, REPLY_CHECK):
        assert not agent.checks_sources(), agent.name


# --- The evals ------------------------------------------------------------------------------


def result_with(sources, given):
    return RunResult(
        status="completed",
        stop_reason="final_answer",
        answer="answer",
        turns=1,
        findings={"sources": sources},
        knowledge_sources=given,
    )


def test_the_eval_says_whether_search_or_the_agent_missed_a_source():
    expect = {"sources_include": [SHORTAGES, RECOUNT, "Damaged goods > Carrier claims"]}
    checks = score(expect, result_with([SHORTAGES], GIVEN))
    assert [(c.passed, c.got) for c in checks[1:]] == [
        (True, "cited"),
        (False, "retrieved, not cited"),
        (False, "not retrieved"),
    ]


def test_an_answer_key_naming_a_section_that_does_not_exist_is_refused():
    frame = {"title": "t", "tests": "t", "brand": "kettle-ridge"}
    _parse("ok", {**frame, "expect": {"sources_include": [SHORTAGES]}})
    with pytest.raises(ValueError, match="no knowledge section"):
        _parse("bad", {**frame, "expect": {"sources_include": ["Kettle Ridge > Typo"]}})


def test_every_demo_label_is_title_then_section():
    assert SHORTAGES in demo_source_labels()
    assert all(" > " in label for label in demo_source_labels())
