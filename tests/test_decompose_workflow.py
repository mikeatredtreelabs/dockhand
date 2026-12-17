"""Guards on the spec decomposition workflow (decision 0035).

The planner holds the owner's subscription token and reads an issue's text, so it must stay
plan-only: read the repository, create and comment on issues, nothing else. Its new issues
must never start a build on their own. These checks read the workflows as plain text.
"""

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"

# Every tool the planner may use. Adding one is a decision, so it must be added here too.
ALLOWED_TOOLS = {
    "Read",
    "Glob",
    "Grep",
    "Bash(gh issue view:*)",
    "Bash(gh issue create:*)",
    "Bash(gh issue comment:*)",
}


def read(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def test_planner_tools_are_exactly_read_and_issue_tools():
    match = re.search(r'--allowedTools "([^"]+)"', read("decompose-spec.yml"))
    assert match, "the workflow must list the planner's tools"
    assert set(match.group(1).split(",")) == ALLOWED_TOOLS


def test_allowed_tools_are_strict():
    assert "--permission-mode default" in read("decompose-spec.yml")


def test_planner_cannot_write_code():
    text = read("decompose-spec.yml")
    assert "permissions: {}" in text
    assert "contents: read" in text
    assert "contents: write" not in text
    assert "pull-requests" not in text
    assert "persist-credentials: false" in text


def test_only_the_owner_starts_a_decomposition():
    text = read("decompose-spec.yml")
    assert "github.event.label.name == 'decompose'" in text
    assert "github.event.sender.login == github.repository_owner" in text


def test_new_specs_are_built_only_after_the_owner_labels_them():
    # The planner's issues are created with the workflow's own token, so even a
    # ready-to-build label added by the planner would not come from the owner
    text = read("build-from-spec.yml")
    assert "github.event.label.name == 'ready-to-build'" in text
    assert "github.event.sender.login == github.repository_owner" in text
