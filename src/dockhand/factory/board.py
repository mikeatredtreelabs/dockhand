"""Arrange the factory's GitHub activity into a board (decision 0040).

Plain functions over GitHub's own JSON, with no calls of their own, so every rule here can
be tested with a few hand-written records. snapshot.py fetches the records and the details
(the step a run is on, eval scores, the AI review's summary) and passes them in.

Where a card goes, in order:

    spec issue closed, or its pull request merged       -> Done
    its pull request open                               -> Checks or Review (below)
    the build agent is working on it                    -> Building
    labelled ready-to-build                             -> Ready
    otherwise                                           -> Idea

    pull request a draft                                -> Building
    CI or the eval gate still running, or one failed    -> Checks
    every check passed                                  -> Review (waiting for the owner)

Pull requests that close no spec issue were built in a session with Claude Code rather than
from a spec; they join the board at Checks, so the page shows all work that passes the gates.
"""

import re
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel

# The factory's workflows, by the name in each file's `name:` line
DECOMPOSE = "Decompose spec"
BUILD = "Build from spec"
CI = "CI"
EVALS = "Evals"
AI_REVIEW = "AI review"

READY_LABEL = "ready-to-build"
DECOMPOSE_LABEL = "decompose"
DONE_DAYS = 14  # merged work stays on the board this long
DONE_LIMIT = 8  # and at most this many cards
TOTALS_DAYS = 7
TEXT_LIMIT = 280  # characters of a review summary or progress comment shown on a card

ColumnKey = Literal["idea", "ready", "building", "checks", "review", "done"]

COLUMNS: list[tuple[ColumnKey, str, str]] = [
    ("idea", "Idea", "Spec issues written, not yet labelled ready-to-build."),
    ("ready", "Ready", "Labelled ready-to-build; the build agent picks it up."),
    ("building", "Building", "The build agent is writing the change, or it's a draft."),
    ("checks", "Checks", "CI and the eval gate are running, or one of them failed."),
    ("review", "Review", "Every check passed; waiting for the owner to read and merge."),
    ("done", "Done", f"Merged in the last {DONE_DAYS} days."),
]

# The factory's agents and checks, in the order work reaches them
AGENTS = [
    ("decomposer", "Decomposer", DECOMPOSE, "Splits a large spec into small ones"),
    ("builder", "Build agent", BUILD, "Writes the code for a spec and opens a pull request"),
    ("ci", "CI", CI, "Lint, formatting, tests, and the web app's build"),
    ("evals", "Eval gate", EVALS, "Runs the affected agents' evals against their baselines"),
    ("review", "AI review", AI_REVIEW, "Reads the change against the project's rules"),
]

CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.IGNORECASE)
ISSUE_IN_RUN_NAME = re.compile(r"#(\d+)\b")


class Column(BaseModel):
    key: ColumnKey
    name: str
    meaning: str


class Check(BaseModel):
    name: str  # "CI", "Eval gate" or "AI review"
    state: Literal["running", "passed", "failed", "cancelled"]
    url: str


class EvalScore(BaseModel):
    agent: str
    passed: int
    total: int
    baseline: int
    ok: bool


@dataclass(frozen=True)
class EvalResult:
    """What the eval gate reported for one run: scores, or that no agent was affected."""

    scores: tuple[EvalScore, ...]
    no_agents: bool = False


class Card(BaseModel):
    key: str
    node_id: str = ""  # GitHub's id for the issue or pull request, for the Projects board
    kind: Literal["spec", "pr"]
    number: int
    title: str
    url: str
    column: ColumnKey
    source: Literal["spec", "session"]  # built from a spec, or in a Claude Code session
    pr_number: int | None = None
    pr_url: str | None = None
    flags: list[str] = []
    checks: list[Check] = []
    evals: list[EvalScore] | None = None
    evals_note: str | None = None
    review: str | None = None
    review_url: str | None = None
    progress: str | None = None
    updated_at: datetime


class AgentRun(BaseModel):
    target: str | None  # "#57", or None when the run isn't about one issue or pull request
    state: Literal["running", "passed", "failed", "cancelled"]
    step: str | None = None  # the step running now
    started_at: datetime | None
    finished_at: datetime | None = None
    url: str


class FactoryAgent(BaseModel):
    key: str
    name: str
    does: str
    running: list[AgentRun]
    last: AgentRun | None


class Totals(BaseModel):
    days: int
    merged: int
    median_hours_to_merge: float | None
    specs_built: int
    builds_failed: int
    ci_runs: int
    ci_passed: int
    eval_runs: int
    eval_passed: int
    reviews: int


@dataclass(frozen=True)
class Details:
    """What snapshot.py looked up beyond the lists: keyed by run id, pull request or issue."""

    steps: dict[int, str]  # running run -> the step it's on
    evals: dict[int, EvalResult]  # finished Evals run -> what the gate reported
    reviews: dict[int, tuple[str, str]]  # pull request -> (AI review summary, its link)
    progress: dict[int, str]  # spec issue -> the build agent's latest comment


def parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def run_state(run: dict[str, Any]) -> Literal["running", "passed", "failed", "cancelled"]:
    if run.get("status") != "completed":
        return "running"
    conclusion = run.get("conclusion")
    if conclusion in ("success", "skipped", "neutral"):
        return "passed"
    if conclusion == "cancelled":
        return "cancelled"
    return "failed"


def spec_closed_by(pull: dict[str, Any]) -> int | None:
    """The spec issue a pull request closes ("Closes #12" in its description), if any."""
    match = CLOSES.search(pull.get("body") or "")
    return int(match.group(1)) if match else None


def run_issue(run: dict[str, Any], numbers_by_title: dict[str, int]) -> int | None:
    """The issue a build or decompose run worked on. The workflows name each run
    "Build spec #12"; runs from before that carry the issue's title instead."""
    title = run.get("display_title") or ""
    match = ISSUE_IN_RUN_NAME.search(title)
    if match:
        return int(match.group(1))
    return numbers_by_title.get(title)


def latest(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    return max(
        runs, key=lambda r: r.get("run_started_at") or r.get("created_at") or "", default=None
    )


def runs_for_pull(runs: list[dict[str, Any]], pull: dict[str, Any], workflow: str) -> list:
    """A workflow's runs on the pull request's latest commit. The AI review runs once, when
    the pull request opens (or on the re-review label), so any of its runs on the pull
    request's branch counts."""
    if workflow == AI_REVIEW:
        branch = pull["head"]["ref"]
        return [r for r in runs if r.get("name") == workflow and r.get("head_branch") == branch]
    sha = pull["head"]["sha"]
    return [r for r in runs if r.get("name") == workflow and r.get("head_sha") == sha]


def short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= TEXT_LIMIT else text[: TEXT_LIMIT - 1].rstrip() + "…"


def parse_gate_notice(message: str) -> EvalResult | None:
    """Read the eval gate's one-line notice: "billing 7/7 baseline 7 ok; damage 6/7 baseline
    7 below" or "no agents affected" (gate.py, `notice`)."""
    if "no agents affected" in message:
        return EvalResult(scores=(), no_agents=True)
    scores = tuple(
        EvalScore(
            agent=agent,
            passed=int(passed),
            total=int(total),
            baseline=int(baseline),
            ok=int(passed) >= int(baseline),
        )
        for agent, passed, total, baseline in re.findall(
            r"([a-z_]+) (\d+)/(\d+) baseline (\d+)", message
        )
    )
    return EvalResult(scores=scores) if scores else None


def _checks(pull: dict[str, Any], runs: list[dict[str, Any]]) -> list[Check]:
    checks = []
    for workflow, label in ((CI, "CI"), (EVALS, "Eval gate"), (AI_REVIEW, "AI review")):
        run = latest(runs_for_pull(runs, pull, workflow))
        if run:
            checks.append(Check(name=label, state=run_state(run), url=run["html_url"]))
    return checks


def _pull_column(pull: dict[str, Any], checks: list[Check]) -> tuple[ColumnKey, list[str]]:
    if pull.get("draft"):
        return "building", ["draft"]
    gates = [c for c in checks if c.name in ("CI", "Eval gate")]
    if any(c.state in ("failed", "cancelled") for c in gates):
        return "checks", ["a check failed"]
    if len(gates) < 2 or any(c.state == "running" for c in gates):
        return "checks", []
    return "review", []


def _with_pull(card: Card, pull: dict[str, Any], runs: list, details: Details) -> Card:
    """Fill in a card's pull request, its checks, eval scores and the AI review."""
    card.pr_number = pull["number"]
    card.pr_url = pull["html_url"]
    card.checks = _checks(pull, runs)
    evals_run = latest(
        [r for r in runs_for_pull(runs, pull, EVALS) if r.get("status") == "completed"]
    )
    result = details.evals.get(evals_run["id"]) if evals_run else None
    if result and result.no_agents:
        card.evals_note = "No agent's evals were affected by this change."
    elif result:
        card.evals = list(result.scores)
    if pull["number"] in details.reviews:
        card.review, card.review_url = details.reviews[pull["number"]]
    if pull.get("merged_at"):
        card.column = "done"
    elif pull.get("state") == "open":
        card.column, flags = _pull_column(pull, card.checks)
        card.flags += flags
    return card


# Who may put work on the board. The repository is public, so anyone can open an issue (the
# Spec form even labels it `spec`) or a pull request; only the owner's work and the factory's
# own (the Claude app, and the workflows' token that creates decomposed specs) is shown. A spec
# anyone wrote still appears once the owner labels it ready-to-build.
FACTORY_AUTHORS = ("claude[bot]", "github-actions[bot]")


def factory_work(
    issues: list[dict[str, Any]], pulls: list[dict[str, Any]], owner: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    trusted = {owner, *FACTORY_AUTHORS}

    def author(record: dict[str, Any]) -> str:
        return (record.get("user") or {}).get("login", "")

    def labelled_ready(issue: dict[str, Any]) -> bool:
        return READY_LABEL in {label["name"] for label in issue.get("labels", [])}

    return (
        [i for i in issues if author(i) in trusted or labelled_ready(i)],
        [p for p in pulls if author(p) in trusted],
    )


def build_cards(
    issues: list[dict[str, Any]],
    pulls: list[dict[str, Any]],
    runs: list[dict[str, Any]],
    details: Details,
    now: datetime,
) -> list[Card]:
    numbers_by_title = {i["title"]: i["number"] for i in issues}
    pulls_by_spec: dict[int, list[dict[str, Any]]] = {}
    for pull in pulls:
        spec = spec_closed_by(pull)
        if spec is not None:
            pulls_by_spec.setdefault(spec, []).append(pull)

    cards: list[Card] = []
    spec_numbers = set()
    for issue in issues:
        if "pull_request" in issue:  # the issues list also returns pull requests
            continue
        number = issue["number"]
        spec_numbers.add(number)
        labels = {label["name"] for label in issue.get("labels", [])}
        pull = max(pulls_by_spec.get(number, []), key=lambda p: p["created_at"], default=None)
        card = Card(
            key=f"spec-{number}",
            kind="spec",
            number=number,
            title=issue["title"],
            url=issue["html_url"],
            node_id=issue.get("node_id", ""),
            column="idea",
            source="spec",
            updated_at=parse_time(issue["updated_at"]),
        )
        builds = [
            r for r in runs if r["name"] == BUILD and run_issue(r, numbers_by_title) == number
        ]
        splits = [
            r for r in runs if r["name"] == DECOMPOSE and run_issue(r, numbers_by_title) == number
        ]
        build = latest(builds)

        if issue["state"] == "closed":
            if issue.get("state_reason") == "not_planned" and not (pull and pull.get("merged_at")):
                continue
            card.column = "done"
            if pull:
                _with_pull(card, pull, runs, details)
            closed = parse_time(issue.get("closed_at")) or card.updated_at
            card.updated_at = closed
        elif pull and (pull.get("state") == "open" or pull.get("merged_at")):
            _with_pull(card, pull, runs, details)
        elif build and run_state(build) == "running":
            card.column = "building"
        elif READY_LABEL in labels:
            card.column = "ready"
            if build and run_state(build) != "running":
                card.flags.append("the last build ended without a pull request")
        if any(run_state(r) == "running" for r in splits) or DECOMPOSE_LABEL in labels:
            card.flags.append("being split into smaller specs")
        if number in details.progress and card.column in ("ready", "building"):
            card.progress = details.progress[number]
        cards.append(card)

    for pull in pulls:
        spec = spec_closed_by(pull)
        if spec in spec_numbers:
            continue
        if pull.get("state") != "open" and not pull.get("merged_at"):
            continue  # closed without merging
        card = Card(
            key=f"pr-{pull['number']}",
            kind="pr",
            number=pull["number"],
            title=pull["title"],
            url=pull["html_url"],
            node_id=pull.get("node_id", ""),
            column="checks",
            source="session",
            updated_at=parse_time(pull.get("merged_at") or pull["updated_at"]),
        )
        cards.append(_with_pull(card, pull, runs, details))

    done = sorted(
        (c for c in cards if c.column == "done" and now - c.updated_at <= timedelta(DONE_DAYS)),
        key=lambda c: c.updated_at,
        reverse=True,
    )[:DONE_LIMIT]
    kept = [c for c in cards if c.column != "done"] + done
    return sorted(kept, key=lambda c: c.updated_at, reverse=True)


def _agent_run(run: dict[str, Any], target: int | None, details: Details) -> AgentRun:
    state = run_state(run)
    return AgentRun(
        target=f"#{target}" if target is not None else None,
        state=state,
        step=details.steps.get(run["id"]) if state == "running" else None,
        started_at=parse_time(run.get("run_started_at")),
        finished_at=parse_time(run.get("updated_at")) if state != "running" else None,
        url=run["html_url"],
    )


def build_agents(
    issues: list[dict[str, Any]],
    pulls: list[dict[str, Any]],
    runs: list[dict[str, Any]],
    details: Details,
) -> list[FactoryAgent]:
    numbers_by_title = {i["title"]: i["number"] for i in issues}
    pull_by_sha = {p["head"]["sha"]: p["number"] for p in pulls}
    # The newest pull request from each branch (the list comes newest first)
    pull_by_branch = {p["head"]["ref"]: p["number"] for p in reversed(pulls)}

    def target(run: dict[str, Any]) -> int | None:
        if run["name"] in (BUILD, DECOMPOSE):
            return run_issue(run, numbers_by_title)
        if run.get("head_sha") in pull_by_sha:
            return pull_by_sha[run["head_sha"]]
        if run.get("head_branch") in pull_by_branch:
            return pull_by_branch[run["head_branch"]]
        # A run on main after a merge is named "Merge pull request #55 from ..."
        merge = re.match(r"Merge pull request #(\d+)", run.get("display_title") or "")
        return int(merge.group(1)) if merge else None

    agents = []
    for key, name, workflow, does in AGENTS:
        mine = [r for r in runs if r.get("name") == workflow]
        running = [_agent_run(r, target(r), details) for r in mine if run_state(r) == "running"]
        finished = latest([r for r in mine if run_state(r) != "running"])
        last = _agent_run(finished, target(finished), details) if finished else None
        agents.append(FactoryAgent(key=key, name=name, does=does, running=running, last=last))
    return agents


def build_totals(pulls: list[dict[str, Any]], runs: list[dict[str, Any]], now: datetime) -> Totals:
    since = now - timedelta(days=TOTALS_DAYS)

    def recent(workflow: str) -> list[dict[str, Any]]:
        return [
            r
            for r in runs
            if r.get("name") == workflow
            and r.get("status") == "completed"
            and (parse_time(r.get("updated_at")) or now) >= since
        ]

    merged = [p for p in pulls if p.get("merged_at") and parse_time(p["merged_at"]) >= since]
    hours = [
        (parse_time(p["merged_at"]) - parse_time(p["created_at"])).total_seconds() / 3600
        for p in merged
    ]
    builds = recent(BUILD)
    ci = [r for r in recent(CI) if r.get("event") == "pull_request"]
    evals = recent(EVALS)
    return Totals(
        days=TOTALS_DAYS,
        merged=len(merged),
        median_hours_to_merge=round(statistics.median(hours), 1) if hours else None,
        specs_built=sum(run_state(r) == "passed" for r in builds),
        builds_failed=sum(run_state(r) == "failed" for r in builds),
        ci_runs=len(ci),
        ci_passed=sum(run_state(r) == "passed" for r in ci),
        eval_runs=len(evals),
        eval_passed=sum(run_state(r) == "passed" for r in evals),
        reviews=sum(run_state(r) == "passed" for r in recent(AI_REVIEW)),
    )


def columns() -> list[Column]:
    return [Column(key=key, name=name, meaning=meaning) for key, name, meaning in COLUMNS]
