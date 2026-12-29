"""Gather the factory's activity from GitHub and keep it for a minute (decision 0040).

One snapshot costs a handful of GitHub calls: the spec issues, the pull requests, the
workflow runs of the last two weeks, the step each running workflow is on, and, for pull
requests on the board, the eval gate's scores and the AI review's summary. Scores and
reviews of finished runs never change, so they are remembered and fetched only once.

The snapshot is shared by every visitor and rebuilt at most once a minute, so a busy page
costs GitHub the same as a quiet one. When GitHub can't be reached, the last snapshot is
shown, marked stale, and GitHub isn't asked again until the minute is up.
"""

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel

from dockhand.factory import board
from dockhand.factory.board import Card, Column, Details, EvalResult, FactoryAgent, Totals
from dockhand.factory.github import GitHubError, GitHubReader

REFRESH = timedelta(seconds=60)
RUN_PAGES = 3  # at most 300 workflow runs from the last two weeks
MEMO_LIMIT = 500  # remembered scores and reviews, then start over
REVIEW_HEADER = "AI review (advisory)"
FACTORY_BOTS = {"claude[bot]", "github-actions[bot]"}


class Snapshot(BaseModel):
    repo: str
    repo_url: str
    fetched_at: datetime
    stale: bool = False
    columns: list[Column]
    cards: list[Card]
    agents: list[FactoryAgent]
    totals: Totals
    github_calls: int


class Memo:
    """Answers that never change once a run or comment exists, kept between snapshots."""

    def __init__(self) -> None:
        self.evals: dict[tuple[int, int], EvalResult | None] = {}
        self.reviews: dict[tuple[int, str], tuple[str, str] | None] = {}
        self.progress: dict[tuple[int, str], str | None] = {}

    def trim(self) -> None:
        for kept in (self.evals, self.reviews, self.progress):
            if len(kept) > MEMO_LIMIT:
                kept.clear()


def _runs(reader: GitHubReader, now: datetime) -> list[dict[str, Any]]:
    since = (now - timedelta(days=board.DONE_DAYS)).date().isoformat()
    runs: list[dict[str, Any]] = []
    for page in range(1, RUN_PAGES + 1):
        batch = reader.get(
            "actions/runs", {"created": f">={since}", "per_page": 100, "page": page}
        )["workflow_runs"]
        # A label other than the one a workflow waits for still starts it, and its job is
        # skipped at once; those runs did no work
        runs += [r for r in batch if r.get("conclusion") != "skipped"]
        if len(batch) < 100:
            break
    return runs


def _current_step(reader: GitHubReader, run: dict[str, Any]) -> str:
    jobs = reader.get(f"actions/runs/{run['id']}/jobs")["jobs"]
    for job in jobs:
        for step in job.get("steps") or []:
            if step.get("status") == "in_progress":
                return step["name"]
    return "Waiting for a runner"


def _eval_result(reader: GitHubReader, run: dict[str, Any]) -> EvalResult | None:
    """The eval gate's notice on a finished Evals run (gate.py, `notice`)."""
    for job in reader.get(f"actions/runs/{run['id']}/jobs")["jobs"]:
        for annotation in reader.get(f"check-runs/{job['id']}/annotations"):
            if annotation.get("title") == "Eval gate":
                return board.parse_gate_notice(annotation.get("message") or "")
    return None


def _review(reader: GitHubReader, number: int) -> tuple[str, str] | None:
    """The newest AI review summary on a pull request, without its header."""
    comments = reader.get(f"issues/{number}/comments", {"per_page": 100})
    for comment in reversed(comments):
        body = comment.get("body") or ""
        if body.startswith(REVIEW_HEADER):
            return board.short(body[len(REVIEW_HEADER) :]), comment["html_url"]
    return None


def _progress(reader: GitHubReader, number: int) -> str | None:
    """The build agent's newest comment on a spec issue."""
    comments = reader.get(f"issues/{number}/comments", {"per_page": 100})
    for comment in reversed(comments):
        if (comment.get("user") or {}).get("login") in FACTORY_BOTS:
            return board.short(comment.get("body") or "")
    return None


def _optional[T](fetch: Callable[[], T]) -> T | None:
    """A detail the board can do without: if GitHub refuses it, leave it out this time."""
    try:
        return fetch()
    except GitHubError:
        return None


def _remembered[K, T](kept: dict[K, T | None], key: K, fetch: Callable[[], T | None]) -> T | None:
    """Look a detail up once and remember it; a failed lookup is tried again next time."""
    if key not in kept:
        try:
            kept[key] = fetch()
        except GitHubError:
            return None
    return kept[key]


def gather(reader: GitHubReader, now: datetime, memo: Memo) -> Snapshot:
    issues = reader.get(
        "issues", {"labels": "spec", "state": "all", "sort": "updated", "per_page": 50}
    )
    pulls = reader.get(
        "pulls", {"state": "all", "sort": "updated", "direction": "desc", "per_page": 50}
    )
    runs = _runs(reader, now)
    issues, pulls = board.factory_work(issues, pulls, owner=reader.repo.split("/")[0])

    merged = sorted(
        (
            p
            for p in pulls
            if p.get("merged_at")
            and now - board.parse_time(p["merged_at"]) <= timedelta(board.DONE_DAYS)
        ),
        key=lambda p: p["merged_at"],
        reverse=True,
    )[: board.DONE_LIMIT]
    on_board = [p for p in pulls if p.get("state") == "open"] + merged

    details = Details(steps={}, evals={}, reviews={}, progress={})
    for run in runs:
        if board.run_state(run) == "running":
            step = _optional(lambda run=run: _current_step(reader, run))
            details.steps[run["id"]] = step or "Running"
    for pull in on_board:
        finished = [
            r
            for r in board.runs_for_pull(runs, pull, board.EVALS)
            if r.get("status") == "completed"
        ]
        evals_run = board.latest(finished)
        if evals_run:
            key = (evals_run["id"], evals_run.get("run_attempt", 1))
            result = _remembered(memo.evals, key, lambda r=evals_run: _eval_result(reader, r))
            if result:
                details.evals[evals_run["id"]] = result
        key = (pull["number"], pull["updated_at"])
        review = _remembered(memo.reviews, key, lambda n=pull["number"]: _review(reader, n))
        if review:
            details.reviews[pull["number"]] = review
    for issue in issues:
        labels = {label["name"] for label in issue.get("labels", [])}
        if issue.get("state") == "open" and board.READY_LABEL in labels:
            key = (issue["number"], issue["updated_at"])
            note = _remembered(memo.progress, key, lambda n=issue["number"]: _progress(reader, n))
            if note:
                details.progress[issue["number"]] = note
    memo.trim()

    return Snapshot(
        repo=reader.repo,
        repo_url=f"https://github.com/{reader.repo}",
        fetched_at=now,
        columns=board.columns(),
        cards=board.build_cards(issues, pulls, runs, details, now),
        agents=board.build_agents(issues, pulls, runs, details),
        totals=board.build_totals(pulls, runs, now),
        github_calls=reader.calls,
    )


class FactoryCache:
    """One snapshot shared by every visitor, rebuilt at most once a minute."""

    def __init__(
        self,
        make_reader: Callable[[], GitHubReader],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._make_reader = make_reader
        self._clock = clock
        # One rebuild at a time. While one runs, other visitors get the last snapshot at
        # once rather than waiting for GitHub; only the very first visitor has to wait.
        self._lock = threading.Lock()
        self._memo = Memo()
        self._last: Snapshot | None = None
        self._next_try: datetime | None = None

    def snapshot(self) -> Snapshot:
        last = self._last
        if not self._lock.acquire(blocking=last is None):
            return last  # another request is rebuilding; show what we have
        try:
            now = self._clock()
            if self._next_try and now < self._next_try:
                if self._last is None:
                    raise GitHubError("GitHub could not be reached")
                return self._last
            self._next_try = now + REFRESH
            try:
                self._last = gather(self._make_reader(), now, self._memo)
            except (GitHubError, KeyError, TypeError, ValueError) as error:
                # GitHub down, or an answer shaped differently from what we expect
                if self._last is None:
                    raise GitHubError("The factory's activity could not be read") from error
                self._last = self._last.model_copy(update={"stale": True})
            return self._last
        finally:
            self._lock.release()
