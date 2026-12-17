"""Guards on the AI review workflow (decision 0034).

The reviewer holds the owner's subscription token and reads text other people can write,
so it must stay comment-only. These checks read the workflow as plain text and fail if a
later change gives it the power to push, approve, merge or run other commands.
"""

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ai-review.yml"

# Every tool the reviewer may use. Adding one is a decision, so it must be added here too.
ALLOWED_TOOLS = {
    "Read",
    "Glob",
    "Grep",
    "Bash(gh pr view:*)",
    "Bash(gh pr diff:*)",
    "Bash(gh pr comment:*)",
    "mcp__github_inline_comment__create_inline_comment",
}


def workflow_text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def test_reviewer_tools_are_exactly_the_read_and_comment_tools():
    match = re.search(r'--allowedTools "([^"]+)"', workflow_text())
    assert match, "the workflow must list the reviewer's tools"
    assert set(match.group(1).split(",")) == ALLOWED_TOOLS


def test_allowed_tools_are_strict():
    # Without this, narrow allow rules can be widened by the action's automatic mode
    assert "--permission-mode default" in workflow_text()


def test_workflow_cannot_write_code():
    text = workflow_text()
    assert "permissions: {}" in text
    assert "contents: read" in text
    assert "contents: write" not in text
    assert "persist-credentials: false" in text


def test_only_owner_and_factory_pull_requests_from_this_repository():
    text = workflow_text()
    assert "github.event.pull_request.head.repo.full_name == github.repository" in text
    assert "github.event.pull_request.user.login == github.repository_owner" in text
    assert "github.event.sender.login == github.repository_owner" in text
