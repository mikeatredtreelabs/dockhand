"""The GitHub Projects board sync (decision 0041). No test calls GitHub: a fake answers the
GraphQL requests and records the changes, and the workflow is read as plain text."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dockhand.factory import board, project_board
from dockhand.factory.github import GitHubError, GitHubGraphQL

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "project-board.yml"
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
OPTIONS = [{"id": f"opt-{key}", "name": name} for key, name, _ in board.COLUMNS]


class FakeBoard:
    """Answers the sync's GraphQL requests like a small Projects board."""

    def __init__(self, items=None, exists=True, has_field=True, public=True):
        self.items = items or []  # dicts: id, content id, stage name
        self.exists = exists
        self.has_field = has_field
        self.public = public
        self.sent: list[tuple[str, dict]] = []

    def node(self):
        return {
            "id": "P1",
            "number": 3,
            "title": project_board.TITLE,
            "url": "https://github.com/users/example/projects/3",
            "public": self.public,
            "field": {"id": "F1", "options": OPTIONS} if self.has_field else None,
        }

    def __call__(self, request) -> bytes:
        body = json.loads(request.data)
        query, variables = body["query"], body["variables"]
        assert request.full_url == "https://api.github.com/graphql"
        assert request.get_header("Authorization") == "Bearer project-token"
        name = next(
            n
            for n in (
                "FIND",
                "CREATE",
                "MAKE_PUBLIC",
                "ADD_STAGE_FIELD",
                "ITEMS",
                "ADD_ITEM",
                "SET_STAGE",
                "ARCHIVE_ITEM",
            )
            if getattr(project_board, n) == query
        )
        self.sent.append((name, variables))
        data = self.answer(name, variables)
        return json.dumps({"data": data}).encode()

    def answer(self, name, variables):
        if name == "FIND":
            nodes = [self.node()] if self.exists else []
            return {"user": {"id": "U1", "projectsV2": {"nodes": nodes}}}
        if name == "CREATE":
            self.exists = True
            return {"createProjectV2": {"projectV2": {"id": "P1", "number": 3, "url": "u"}}}
        if name == "MAKE_PUBLIC":
            return {"updateProjectV2": {"projectV2": {"id": "P1"}}}
        if name == "ADD_STAGE_FIELD":
            return {"createProjectV2Field": {"projectV2Field": {"id": "F1", "options": OPTIONS}}}
        if name == "ITEMS":
            nodes = [
                {
                    "id": i["id"],
                    "content": (
                        {"id": i["content"], **i.get("github", {"state": "OPEN"})}
                        if i["content"]
                        else None
                    ),
                    "stage": {"name": i["stage"]} if i["stage"] else None,
                }
                for i in self.items
            ]
            return {
                "node": {
                    "items": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}
                }
            }
        if name == "ADD_ITEM":
            return {"addProjectV2ItemById": {"item": {"id": f"item-{variables['content']}"}}}
        if name == "SET_STAGE":
            return {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": variables["item"]}}}
        return {"archiveProjectV2Item": {"item": {"id": variables["item"]}}}

    def names(self):
        return [name for name, _ in self.sent]


def gql(fake: FakeBoard) -> GitHubGraphQL:
    return GitHubGraphQL("project-token", opener=fake)


def card(number, column, node_id=None) -> board.Card:
    return board.Card(
        key=f"pr-{number}",
        kind="pr",
        number=number,
        title="t",
        url="u",
        node_id=node_id or f"PR_{number}",
        column=column,
        source="session",
        updated_at=NOW,
    )


def test_setup_creates_a_public_board_with_the_six_stages():
    fake = FakeBoard(exists=False)
    project = project_board.setup(gql(fake), "example")
    assert fake.names() == ["FIND", "CREATE", "MAKE_PUBLIC", "ADD_STAGE_FIELD"]
    options = dict(fake.sent[3][1])["options"]
    assert [o["name"] for o in options] == ["Idea", "Ready", "Building", "Checks", "Review", "Done"]
    assert set(project.options) == {o["name"] for o in options}


def test_setup_leaves_a_finished_board_alone():
    fake = FakeBoard()
    project_board.setup(gql(fake), "example")
    assert fake.names() == ["FIND"]


def test_sync_adds_moves_and_leaves_correct_cards():
    fake = FakeBoard(
        items=[
            {"id": "item-a", "content": "PR_1", "stage": "Checks"},
            {"id": "item-b", "content": "PR_2", "stage": "Checks"},
        ]
    )
    project = project_board.load(gql(fake), "example")
    changes = project_board.sync(
        gql(fake), project, [card(1, "checks"), card(2, "review"), card(3, "done")]
    )
    assert changes.added == ["#3"]
    assert changes.moved == ["#2 Checks -> Review"]
    sets = [v for n, v in fake.sent if n == "SET_STAGE"]
    assert [(v["item"], v["option"]) for v in sets] == [
        ("item-b", "opt-review"),
        ("item-PR_3", "opt-done"),
    ]


def test_a_card_missing_from_the_page_is_judged_by_its_own_state():
    # The page reads only recent activity, so a missing card may just be quiet
    closed_pr = {"state": "CLOSED", "merged": False}
    fake = FakeBoard(
        items=[
            {"id": "quiet-open-pr", "content": "PR_7", "stage": "Review"},
            {"id": "closed-pr", "content": "PR_8", "stage": "Checks", "github": closed_pr},
            {
                "id": "merged-pr",
                "content": "PR_10",
                "stage": "Review",
                "github": {"state": "MERGED", "merged": True},
            },
            {
                "id": "dropped-spec",
                "content": "I_11",
                "stage": "Idea",
                "github": {"state": "CLOSED", "stateReason": "NOT_PLANNED"},
            },
            {
                "id": "done-spec",
                "content": "I_12",
                "stage": "Ready",
                "github": {"state": "CLOSED", "stateReason": "COMPLETED"},
            },
            {"id": "old-done", "content": "PR_9", "stage": "Done", "github": closed_pr},
            {
                "id": "owners-issue",
                "content": "I_50",
                "stage": None,
                "github": {"state": "CLOSED", "stateReason": "NOT_PLANNED"},
            },
            {"id": "a-note", "content": None, "stage": "Idea"},
        ]
    )
    project = project_board.load(gql(fake), "example")
    changes = project_board.sync(gql(fake), project, [])
    archived = [v["item"] for n, v in fake.sent if n == "ARCHIVE_ITEM"]
    to_done = [v["item"] for n, v in fake.sent if n == "SET_STAGE"]
    assert archived == ["closed-pr", "dropped-spec"]
    assert to_done == ["merged-pr", "done-spec"]
    assert changes.archived == 2


def test_sync_refuses_to_run_without_a_board():
    with pytest.raises(SystemExit, match="setup"):
        project_board.load(gql(FakeBoard(exists=False)), "example")


def test_graphql_errors_are_reported_without_the_token():
    def refuse(request) -> bytes:
        return json.dumps(
            {"errors": [{"message": "Your token has not been granted the required scopes"}]}
        ).encode()

    with pytest.raises(GitHubError) as error:
        GitHubGraphQL("project-token", opener=refuse).run("query { viewer { login } }", {})
    assert "scopes" in str(error.value) and "project-token" not in str(error.value)


def test_the_client_needs_a_token():
    with pytest.raises(ValueError):
        GitHubGraphQL("")


# --- the workflow ----------------------------------------------------------------------


def test_the_workflow_only_reads_the_repository():
    text = WORKFLOW.read_text(encoding="utf-8")
    for line in ("contents: read", "issues: read", "pull-requests: read", "actions: read"):
        assert line in text
    assert ": write" not in text
    assert "persist-credentials: false" in text


def test_the_board_token_reaches_one_step_and_forks_get_nothing():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert text.count("secrets.PROJECT_TOKEN") == 1
    assert "github.event.pull_request.head.repo.full_name == github.repository" in text


def test_pull_requests_never_run_their_own_code_with_the_token():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target:" in text
    assert not re.search(r"^  pull_request:", text, re.MULTILINE)
    assert "ref:" not in text  # the checkout stays on main


def test_no_event_text_reaches_the_shell():
    # Issue titles and bodies are written by anyone; they must never be pasted into a command
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "github.event.issue" not in text
    assert "github.event.pull_request.title" not in text
    assert "github.event.pull_request.body" not in text
