"""The software factory page (decision 0040): reading GitHub, placing cards, and the API.

No test calls GitHub: the reader is given a fake opener that answers from a dictionary.
"""

import json
import urllib.error
import urllib.parse
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from dockhand.api import factory as factory_api
from dockhand.api.main import app
from dockhand.api.settings import Settings
from dockhand.evals import gate
from dockhand.evals.gate import AgentResult
from dockhand.factory import board
from dockhand.factory.board import Details, EvalResult
from dockhand.factory.github import GitHubError, GitHubReader
from dockhand.factory.snapshot import FactoryCache, Memo, gather

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
REPO = "example/factory"


def iso(delta: timedelta = timedelta(0)) -> str:
    return (NOW - delta).isoformat().replace("+00:00", "Z")


def issue(number, title, labels=(), state="open", state_reason=None, author="example"):
    return {
        "number": number,
        "node_id": f"I_{number}",
        "user": {"login": author},
        "title": title,
        "html_url": f"https://github.com/{REPO}/issues/{number}",
        "state": state,
        "state_reason": state_reason,
        "labels": [{"name": name} for name in labels],
        "updated_at": iso(timedelta(hours=1)),
        "closed_at": iso(timedelta(hours=1)) if state == "closed" else None,
    }


def pull(
    number,
    title,
    closes=None,
    state="open",
    merged=False,
    draft=False,
    branch=None,
    author="example",
):
    return {
        "number": number,
        "node_id": f"PR_{number}",
        "user": {"login": author},
        "title": title,
        "html_url": f"https://github.com/{REPO}/pull/{number}",
        "body": f"Closes #{closes}\n\nWhat changed" if closes else "What changed",
        "state": state,
        "draft": draft,
        "merged_at": iso(timedelta(hours=2)) if merged else None,
        "created_at": iso(timedelta(hours=5)),
        "updated_at": iso(timedelta(hours=2)),
        "head": {"sha": f"sha{number}", "ref": branch or f"branch-{number}"},
    }


def run(run_id, workflow, *, sha="", branch="", title="", status="completed", conclusion="success"):
    return {
        "id": run_id,
        "name": workflow,
        "display_title": title,
        "head_sha": sha,
        "head_branch": branch,
        "status": status,
        "conclusion": conclusion if status == "completed" else None,
        "event": "pull_request",
        "html_url": f"https://github.com/{REPO}/actions/runs/{run_id}",
        "run_started_at": iso(timedelta(minutes=30 - run_id % 30)),
        "created_at": iso(timedelta(minutes=30)),
        "updated_at": iso(timedelta(minutes=10)),
        "run_attempt": 1,
    }


def no_details() -> Details:
    return Details(steps={}, evals={}, reviews={}, progress={})


def place(issues=(), pulls=(), runs=(), details=None):
    cards = board.build_cards(list(issues), list(pulls), list(runs), details or no_details(), NOW)
    return {card.key: card for card in cards}


# --- where cards go ---------------------------------------------------------------------


def test_a_spec_without_the_label_is_an_idea():
    assert place([issue(1, "Add a report")])["spec-1"].column == "idea"


def test_a_labelled_spec_is_ready():
    assert place([issue(1, "Add a report", ["spec", "ready-to-build"])])["spec-1"].column == "ready"


def test_a_spec_the_build_agent_is_working_on_is_building():
    cards = place(
        [issue(1, "Add a report", ["spec", "ready-to-build"])],
        runs=[run(5, board.BUILD, title="Build spec #1", status="in_progress")],
    )
    assert cards["spec-1"].column == "building"


def test_a_build_named_by_the_old_issue_title_still_counts():
    cards = place(
        [issue(1, "Add a report", ["ready-to-build"])],
        runs=[run(5, board.BUILD, title="Add a report", status="in_progress")],
    )
    assert cards["spec-1"].column == "building"


def test_a_build_that_ended_without_a_pull_request_is_flagged():
    cards = place(
        [issue(1, "Add a report", ["ready-to-build"])],
        runs=[run(5, board.BUILD, title="Build spec #1", conclusion="failure")],
    )
    assert cards["spec-1"].column == "ready"
    assert "the last build ended without a pull request" in cards["spec-1"].flags


def test_a_spec_with_running_checks_is_in_checks():
    cards = place(
        [issue(1, "Add a report", ["ready-to-build"])],
        [pull(7, "Add a report", closes=1)],
        [run(10, board.CI, sha="sha7"), run(11, board.EVALS, sha="sha7", status="in_progress")],
    )
    card = cards["spec-1"]
    assert (card.column, card.pr_number) == ("checks", 7)
    assert "pr-7" not in cards  # the pull request joins its spec's card
    assert [(c.name, c.state) for c in card.checks] == [("CI", "passed"), ("Eval gate", "running")]


def test_a_failed_check_keeps_the_card_in_checks_with_a_flag():
    cards = place(
        pulls=[pull(7, "Session work")],
        runs=[
            run(10, board.CI, sha="sha7"),
            run(11, board.EVALS, sha="sha7", conclusion="failure"),
        ],
    )
    assert cards["pr-7"].column == "checks"
    assert cards["pr-7"].flags == ["a check failed"]


def test_passed_checks_wait_for_the_owner_in_review():
    cards = place(
        pulls=[pull(7, "Session work")],
        runs=[run(10, board.CI, sha="sha7"), run(11, board.EVALS, sha="sha7")],
    )
    assert (cards["pr-7"].column, cards["pr-7"].source) == ("review", "session")


def test_only_the_latest_commits_checks_count():
    cards = place(
        pulls=[pull(7, "Session work")],
        runs=[
            run(10, board.CI, sha="old-sha", conclusion="failure"),
            run(11, board.CI, sha="sha7"),
            run(12, board.EVALS, sha="sha7"),
        ],
    )
    assert cards["pr-7"].column == "review"


def test_a_draft_is_still_being_built():
    assert place(pulls=[pull(7, "Session work", draft=True)])["pr-7"].column == "building"


def test_merged_work_is_done_and_closed_work_is_left_off():
    cards = place(
        [
            issue(1, "Kept", state="closed"),
            issue(2, "Dropped", state="closed", state_reason="not_planned"),
        ],
        [pull(7, "Merged", merged=True, state="closed"), pull(8, "Abandoned", state="closed")],
    )
    assert cards["spec-1"].column == "done"
    assert cards["pr-7"].column == "done"
    assert "spec-2" not in cards and "pr-8" not in cards


def test_old_done_work_drops_off_the_board():
    old = pull(7, "Long ago", merged=True, state="closed")
    old["merged_at"] = iso(timedelta(days=board.DONE_DAYS + 1))
    assert "pr-7" not in place(pulls=[old])


def test_a_spec_being_split_is_flagged():
    cards = place(
        [issue(1, "Big spec", ["spec"])],
        runs=[run(5, board.DECOMPOSE, title="Decompose spec #1", status="in_progress")],
    )
    assert cards["spec-1"].flags == ["being split into smaller specs"]


def test_eval_scores_and_the_ai_review_appear_on_the_card():
    score = board.EvalScore(agent="billing", passed=7, total=7, baseline=7, ok=True)
    details = Details(
        steps={},
        evals={11: EvalResult(scores=(score,))},
        reviews={7: ("No findings.", "https://example.test/c/1")},
        progress={},
    )
    cards = place(
        pulls=[pull(7, "Session work", branch="feat/x")],
        runs=[
            run(10, board.CI, sha="sha7"),
            run(11, board.EVALS, sha="sha7"),
            run(12, board.AI_REVIEW, sha="first-commit", branch="feat/x"),
        ],
        details=details,
    )
    card = cards["pr-7"]
    assert card.evals == [score]
    assert card.review == "No findings."
    assert ("AI review", "passed") in [(c.name, c.state) for c in card.checks]


def test_only_the_owners_and_the_factorys_work_is_shown():
    issues = [
        issue(1, "Owner's idea"),
        issue(2, "Decomposed spec", author="github-actions[bot]"),
        issue(3, "Stranger's spec", ["spec"], author="stranger"),
        issue(4, "Stranger's spec the owner approved", ["ready-to-build"], author="stranger"),
    ]
    pulls = [
        pull(7, "Built by the factory", author="claude[bot]"),
        pull(8, "From a fork", author="stranger"),
    ]
    kept_issues, kept_pulls = board.factory_work(issues, pulls, owner="example")
    assert [i["number"] for i in kept_issues] == [1, 2, 4]
    assert [p["number"] for p in kept_pulls] == [7]


def test_a_strangers_issue_never_reaches_the_snapshot():
    answers = _repo()
    answers["issues"] = answers["issues"] + [issue(9, "Spam", ["spec"], author="stranger")]
    snapshot = gather(GitHubReader(REPO, opener=FakeGitHub(answers)), NOW, Memo())
    assert "spec-9" not in {c.key for c in snapshot.cards}


# --- the agents panel and the totals ----------------------------------------------------


def test_agents_show_the_step_a_running_run_is_on():
    agents = board.build_agents(
        [issue(1, "Add a report")],
        [pull(7, "Session work")],
        [
            run(5, board.BUILD, title="Build spec #1", status="in_progress"),
            run(6, board.CI, sha="sha7"),
            run(8, board.CI, title="Merge pull request #6 from someone/branch"),
        ],
        Details(steps={5: "Build the spec with Claude Code"}, evals={}, reviews={}, progress={}),
    )
    by_key = {a.key: a for a in agents}
    builder = by_key["builder"]
    assert [(r.target, r.step) for r in builder.running] == [
        ("#1", "Build the spec with Claude Code")
    ]
    assert by_key["ci"].running == []
    assert by_key["ci"].last.target in ("#7", "#6")
    assert by_key["decomposer"].last is None


def test_totals_count_the_last_week():
    merged = pull(7, "Merged", merged=True, state="closed")
    old = pull(8, "Old", merged=True, state="closed")
    old["merged_at"] = iso(timedelta(days=9))
    totals = board.build_totals(
        [merged, old],
        [
            run(1, board.CI, sha="a"),
            run(2, board.CI, sha="b", conclusion="failure"),
            run(3, board.EVALS, sha="a"),
            run(4, board.BUILD, title="Build spec #1"),
            run(5, board.AI_REVIEW, branch="x"),
        ],
        NOW,
    )
    assert (totals.merged, totals.median_hours_to_merge) == (1, 3.0)
    assert (totals.ci_runs, totals.ci_passed) == (2, 1)
    assert (totals.eval_runs, totals.eval_passed, totals.specs_built, totals.reviews) == (
        1,
        1,
        1,
        1,
    )


# --- the eval gate's notice ---------------------------------------------------------------


def test_the_gate_notice_round_trips():
    results = [AgentResult("billing", 7, 7, 7, 0.1), AgentResult("damage", 7, 6, 7, 0.2)]
    line = gate.notice(results)
    assert line.startswith("::notice title=Eval gate::")
    parsed = board.parse_gate_notice(line.split("::", 2)[2])
    assert [(s.agent, s.passed, s.total, s.baseline, s.ok) for s in parsed.scores] == [
        ("billing", 7, 7, 7, True),
        ("damage", 6, 7, 7, False),
    ]


def test_the_gate_notice_says_when_no_agent_was_affected():
    parsed = board.parse_gate_notice(gate.notice([]).split("::", 2)[2])
    assert parsed.no_agents and parsed.scores == ()


# --- the GitHub reader -----------------------------------------------------------------


class FakeGitHub:
    """Answers GitHub requests from a dictionary of path -> JSON, and records them."""

    def __init__(self, answers: dict[str, object]) -> None:
        self.answers = answers
        self.requests: list = []

    def __call__(self, request) -> bytes:
        self.requests.append(request)
        path = urllib.parse.urlsplit(request.full_url).path.removeprefix(f"/repos/{REPO}/")
        if path not in self.answers:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
        answer = self.answers[path]
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer).encode()


def test_the_reader_refuses_a_strange_repository_or_path():
    with pytest.raises(ValueError):
        GitHubReader("https://evil.example/x")
    reader = GitHubReader(REPO, opener=FakeGitHub({}))
    with pytest.raises(ValueError):
        reader.get("../../users")


def test_the_token_goes_only_in_the_header_and_never_in_an_error():
    fake = FakeGitHub({})
    reader = GitHubReader(REPO, "secret-token", opener=fake)
    with pytest.raises(GitHubError) as error:
        reader.get("issues")
    request = fake.requests[0]
    assert request.full_url.startswith(f"https://api.github.com/repos/{REPO}/issues")
    assert request.get_header("Authorization") == "Bearer secret-token"
    assert request.get_method() == "GET"
    assert "secret-token" not in str(error.value)


def test_the_settings_never_print_the_token():
    # S105: an invented value for the test, not a real token
    token = "secret-token"  # noqa: S105
    settings = Settings("a", "b", "c", secure_cookies=False, github_read_token=token)
    assert "secret-token" not in repr(settings)


def _repo(eval_annotation: str = "billing 7/7 baseline 7 ok") -> dict[str, object]:
    evals_run = run(11, board.EVALS, sha="sha7")
    return {
        "issues": [issue(1, "Add a report", ["ready-to-build"])],
        "pulls": [pull(7, "Session work", branch="feat/x")],
        "actions/runs": {
            "workflow_runs": [
                run(10, board.CI, sha="sha7"),
                evals_run,
                run(12, board.AI_REVIEW, branch="feat/x"),
                run(13, board.BUILD, title="Build spec #1", status="in_progress"),
                run(14, board.BUILD, title="Build spec #2", conclusion="skipped"),
            ]
        },
        "actions/runs/13/jobs": {
            "jobs": [
                {
                    "id": 130,
                    "steps": [{"name": "Build the spec with Claude Code", "status": "in_progress"}],
                }
            ]
        },
        "actions/runs/11/jobs": {"jobs": [{"id": 110, "steps": []}]},
        "check-runs/110/annotations": [{"title": "Eval gate", "message": eval_annotation}],
        "issues/7/comments": [
            {"body": "Thanks", "user": {"login": "someone"}, "html_url": "u1"},
            {
                "body": "AI review (advisory)\n\nNo findings.",
                "user": {"login": "claude[bot]"},
                "html_url": "u2",
            },
        ],
        "issues/1/comments": [
            {"body": "Started building.", "user": {"login": "claude[bot]"}, "html_url": "u3"}
        ],
    }


def test_gather_builds_the_whole_picture():
    fake = FakeGitHub(_repo())
    snapshot = gather(GitHubReader(REPO, opener=fake), NOW, Memo())
    cards = {c.key: c for c in snapshot.cards}
    assert cards["spec-1"].column == "building"
    assert cards["spec-1"].progress == "Started building."
    assert cards["pr-7"].column == "review"
    assert [(s.agent, s.passed) for s in cards["pr-7"].evals] == [("billing", 7)]
    assert cards["pr-7"].review == "No findings."
    builder = next(a for a in snapshot.agents if a.key == "builder")
    assert [r.step for r in builder.running] == ["Build the spec with Claude Code"]
    assert all(r.target != "#2" for r in builder.running)  # the skipped run did no work
    assert snapshot.github_calls == len(fake.requests)


def test_finished_details_are_fetched_once():
    fake = FakeGitHub(_repo())
    memo = Memo()
    gather(GitHubReader(REPO, opener=fake), NOW, memo)
    first = len(fake.requests)
    gather(GitHubReader(REPO, opener=fake), NOW, memo)
    again = len(fake.requests) - first
    # The lists and the running run's step again; not the scores, review or comment
    assert again == 4


def test_a_refused_detail_leaves_it_out_instead_of_failing():
    answers = _repo()
    answers["issues/7/comments"] = urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
    snapshot = gather(GitHubReader(REPO, opener=FakeGitHub(answers)), NOW, Memo())
    assert next(c for c in snapshot.cards if c.key == "pr-7").review is None


# --- the shared cache ------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def test_the_cache_asks_github_at_most_once_a_minute():
    fake = FakeGitHub(_repo())
    clock = Clock()
    cache = FactoryCache(lambda: GitHubReader(REPO, opener=fake), clock)
    first = cache.snapshot()
    calls = len(fake.requests)
    clock.now += timedelta(seconds=30)
    assert cache.snapshot() is first and len(fake.requests) == calls
    clock.now += timedelta(seconds=31)
    assert cache.snapshot() is not first


def test_the_cache_shows_the_last_picture_when_github_fails():
    answers = _repo()
    clock = Clock()
    cache = FactoryCache(lambda: GitHubReader(REPO, opener=FakeGitHub(answers)), clock)
    assert not cache.snapshot().stale
    answers["issues"] = urllib.error.URLError("down")
    clock.now += timedelta(minutes=2)
    assert cache.snapshot().stale


def test_visitors_get_the_last_picture_while_a_rebuild_runs():
    fake = FakeGitHub(_repo())
    clock = Clock()
    cache = FactoryCache(lambda: GitHubReader(REPO, opener=fake), clock)
    first = cache.snapshot()
    clock.now += timedelta(minutes=2)
    calls = len(fake.requests)
    with cache._lock:  # as if another request were rebuilding from a slow GitHub
        assert cache.snapshot() is first
    assert len(fake.requests) == calls


def test_the_cache_does_not_retry_a_failure_within_the_minute():
    fake = FakeGitHub({"issues": urllib.error.URLError("down")})
    clock = Clock()
    cache = FactoryCache(lambda: GitHubReader(REPO, opener=fake), clock)
    for _ in range(3):
        with pytest.raises(GitHubError):
            cache.snapshot()
    assert len(fake.requests) == 1


# --- the endpoint ------------------------------------------------------------------------


def test_the_endpoint_needs_no_sign_in():
    cache = FactoryCache(lambda: GitHubReader(REPO, opener=FakeGitHub(_repo())), Clock())
    app.dependency_overrides[factory_api.get_factory] = lambda: cache
    try:
        response = TestClient(app).get("/api/factory")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["repo"] == REPO
    assert [c["key"] for c in body["columns"]] == [
        "idea",
        "ready",
        "building",
        "checks",
        "review",
        "done",
    ]


def test_the_endpoint_answers_503_when_github_cannot_be_read():
    fake = FakeGitHub({"issues": urllib.error.URLError("down")})
    cache = FactoryCache(lambda: GitHubReader(REPO, opener=fake), Clock())
    app.dependency_overrides[factory_api.get_factory] = lambda: cache
    try:
        response = TestClient(app).get("/api/factory")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["detail"] == factory_api.UNAVAILABLE
