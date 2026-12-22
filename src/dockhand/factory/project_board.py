"""Keep a GitHub Projects board in step with the software factory (decision 0041).

The Factory page (decision 0040) draws the board on the website. This puts the same cards on a
public GitHub Projects board, where the owner works with issues every day:

    uv run python -m dockhand.factory.project_board setup   # once: create the board
    uv run python -m dockhand.factory.project_board sync    # every change (a GitHub Action)

`sync` works out each card's column with the same code as the Factory page (board.py), so the
two always agree, then adds missing cards to the board and moves the ones in the wrong column.
The labels stay in charge: a card dragged by hand moves back on the next sync, and only the
ready-to-build label starts a build.

The board has its own single-select field, "Stage", with the six columns. GitHub's API can't
change a board's views, so the owner sets the board view to group by Stage once, by hand.

Settings (environment):
    PROJECT_TOKEN      a classic token with only the `project` scope (edits boards, nothing else)
    PROJECT_OWNER      the account that owns the board (default: the repository's owner)
    FACTORY_REPO       the repository (default: mikeatredtreelabs/dockhand)
    GITHUB_READ_TOKEN  for reading the repository (in Actions: the workflow's own token)
"""

import argparse
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from dockhand.api.settings import DEFAULT_FACTORY_REPO
from dockhand.factory import board
from dockhand.factory.github import GitHubError, GitHubGraphQL, GitHubReader
from dockhand.factory.snapshot import Memo, gather

TITLE = "Dockhand software factory"
ABOUT = (
    "Specs and pull requests moving through Dockhand's software factory. Kept in step by a "
    "GitHub Action; the labels decide where each card goes."
)
STAGE_FIELD = "Stage"
COLORS = {
    "idea": "GRAY",
    "ready": "BLUE",
    "building": "PURPLE",
    "checks": "YELLOW",
    "review": "ORANGE",
    "done": "GREEN",
}

FIND = """
query($login: String!, $title: String!) {
  user(login: $login) {
    id
    projectsV2(first: 20, query: $title) {
      nodes {
        id number title url public
        field(name: "Stage") { ... on ProjectV2SingleSelectField { id options { id name } } }
      }
    }
  }
}
"""

CREATE = """
mutation($owner: ID!, $title: String!) {
  createProjectV2(input: {ownerId: $owner, title: $title}) { projectV2 { id number url } }
}
"""

MAKE_PUBLIC = """
mutation($project: ID!, $about: String!) {
  updateProjectV2(input: {projectId: $project, public: true, shortDescription: $about}) {
    projectV2 { id }
  }
}
"""

ADD_STAGE_FIELD = """
mutation($project: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]!) {
  createProjectV2Field(input: {projectId: $project, dataType: SINGLE_SELECT, name: "Stage",
                               singleSelectOptions: $options}) {
    projectV2Field { ... on ProjectV2SingleSelectField { id options { id name } } }
  }
}
"""

ITEMS = """
query($project: ID!, $after: String) {
  node(id: $project) {
    ... on ProjectV2 {
      items(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          content {
            ... on Issue { id state stateReason }
            ... on PullRequest { id state merged }
          }
          stage: fieldValueByName(name: "Stage") {
            ... on ProjectV2ItemFieldSingleSelectValue { name }
          }
        }
      }
    }
  }
}
"""

ADD_ITEM = """
mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) { item { id } }
}
"""

SET_STAGE = """
mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {projectId: $project, itemId: $item, fieldId: $field,
                                        value: {singleSelectOptionId: $option}}) {
    projectV2Item { id }
  }
}
"""

ARCHIVE_ITEM = """
mutation($project: ID!, $item: ID!) {
  archiveProjectV2Item(input: {projectId: $project, itemId: $item}) { item { id } }
}
"""


@dataclass
class Project:
    id: str
    number: int
    url: str
    field_id: str
    options: dict[str, str]  # stage name -> option id


@dataclass
class Item:
    id: str
    content_id: str | None  # None for a draft note added on the board by hand
    stage: str | None
    state: str = ""  # the issue's or pull request's own state, from GitHub
    finished: bool = False  # merged, or closed as done
    dropped: bool = False  # closed without merging, or closed as not planned


@dataclass
class Changes:
    added: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    archived: int = 0


def stage_names() -> dict[str, str]:
    """Column key -> the name shown on the board ("checks" -> "Checks")."""
    return {key: name for key, name, _ in board.COLUMNS}


def _project(node: dict[str, Any]) -> Project | None:
    stage = node.get("field") or {}
    if not stage.get("id"):
        return None
    return Project(
        id=node["id"],
        number=node["number"],
        url=node["url"],
        field_id=stage["id"],
        options={o["name"]: o["id"] for o in stage["options"]},
    )


def find(gql: GitHubGraphQL, owner: str) -> tuple[str, dict[str, Any] | None]:
    """The owner's id and the board, if it exists (matched by its exact title)."""
    user = gql.run(FIND, {"login": owner, "title": TITLE})["user"]
    for node in user["projectsV2"]["nodes"]:
        if node["title"] == TITLE:
            return user["id"], node
    return user["id"], None


def setup(gql: GitHubGraphQL, owner: str) -> Project:
    """Create the board if it doesn't exist, make it public, and give it the Stage field."""
    owner_id, node = find(gql, owner)
    if node is None:
        created = gql.run(CREATE, {"owner": owner_id, "title": TITLE})["createProjectV2"]
        node = {**created["projectV2"], "field": None, "public": False}
    if not node.get("public"):
        gql.run(MAKE_PUBLIC, {"project": node["id"], "about": ABOUT})
    project = _project(node)
    if project is None:
        options = [
            {"name": name, "color": COLORS[key], "description": meaning}
            for key, name, meaning in board.COLUMNS
        ]
        stage = gql.run(ADD_STAGE_FIELD, {"project": node["id"], "options": options})
        node = {**node, "field": stage["createProjectV2Field"]["projectV2Field"]}
        project = _project(node)
    missing = set(stage_names().values()) - set(project.options)
    if missing:
        raise SystemExit(f"The board's Stage field lacks {', '.join(sorted(missing))}.")
    return project


def load(gql: GitHubGraphQL, owner: str) -> Project:
    _, node = find(gql, owner)
    project = _project(node) if node else None
    if project is None:
        raise SystemExit("No board yet: run `python -m dockhand.factory.project_board setup`.")
    return project


def items(gql: GitHubGraphQL, project: Project) -> list[Item]:
    found: list[Item] = []
    after = None
    while True:
        page = gql.run(ITEMS, {"project": project.id, "after": after})["node"]["items"]
        for node in page["nodes"]:
            content = node.get("content") or {}
            closed = content.get("state") in ("CLOSED", "MERGED")
            finished = bool(content.get("merged")) or (
                closed and "stateReason" in content and content["stateReason"] != "NOT_PLANNED"
            )
            found.append(
                Item(
                    id=node["id"],
                    content_id=content.get("id"),
                    stage=(node.get("stage") or {}).get("name"),
                    state=content.get("state", ""),
                    finished=finished,
                    dropped=closed and not finished,
                )
            )
        if not page["pageInfo"]["hasNextPage"]:
            return found
        after = page["pageInfo"]["endCursor"]


def sync(gql: GitHubGraphQL, project: Project, cards: list[board.Card]) -> Changes:
    """Add missing cards, move cards in the wrong column, and tidy cards the page no longer
    shows.

    The page reads only recent activity (the newest pull requests, two weeks of runs), so a
    card missing from it may simply be quiet. A missing card is therefore judged by its own
    state, read from GitHub with the board's items: closed without merging, or as not planned,
    is archived; merged or closed as done goes to Done; still open is left where it is. Notes
    and issues the owner put on the board by hand, without a stage, are never touched."""
    names = stage_names()
    on_board = {item.content_id: item for item in items(gql, project) if item.content_id}
    changes = Changes()
    wanted = set()
    for card in cards:
        if not card.node_id:
            continue
        wanted.add(card.node_id)
        stage = names[card.column]
        item = on_board.get(card.node_id)
        if item is None:
            added = gql.run(ADD_ITEM, {"project": project.id, "content": card.node_id})
            item_id = added["addProjectV2ItemById"]["item"]["id"]
            changes.added.append(f"#{card.number}")
        elif item.stage != stage:
            item_id = item.id
            changes.moved.append(f"#{card.number} {item.stage or '-'} -> {stage}")
        else:
            continue
        gql.run(
            SET_STAGE,
            {
                "project": project.id,
                "item": item_id,
                "field": project.field_id,
                "option": project.options[stage],
            },
        )
    for content_id, item in on_board.items():
        if content_id in wanted or item.stage not in names.values() or item.stage == "Done":
            continue
        if item.dropped:
            gql.run(ARCHIVE_ITEM, {"project": project.id, "item": item.id})
            changes.archived += 1
        elif item.finished:
            gql.run(
                SET_STAGE,
                {
                    "project": project.id,
                    "item": item.id,
                    "field": project.field_id,
                    "option": project.options["Done"],
                },
            )
            changes.moved.append(f"{item.stage} -> Done (finished, no longer on the page)")
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description="Keep the factory's Projects board in step.")
    parser.add_argument("command", choices=["setup", "sync"])
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    repo = os.environ.get("FACTORY_REPO") or DEFAULT_FACTORY_REPO
    owner = os.environ.get("PROJECT_OWNER") or repo.split("/")[0]
    try:
        gql = GitHubGraphQL(os.environ.get("PROJECT_TOKEN", ""))
        if args.command == "setup":
            project = setup(gql, owner)
            print(f"Board ready: {project.url}")
            print("Once, by hand: open it, set the view's layout to Board, columns by Stage.")
            return
        project = load(gql, owner)
        reader = GitHubReader(repo, os.environ.get("GITHUB_READ_TOKEN"))
        snapshot = gather(reader, datetime.now(UTC), Memo())
        changes = sync(gql, project, snapshot.cards)
    except (GitHubError, ValueError) as error:
        sys.exit(f"Board sync failed: {error}")
    print(f"Board: {project.url}")
    print(f"Added: {', '.join(changes.added) or 'none'}")
    print(f"Moved: {', '.join(changes.moved) or 'none'}")
    print(f"Archived: {changes.archived}")


if __name__ == "__main__":
    main()
