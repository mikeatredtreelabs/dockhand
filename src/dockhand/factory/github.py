"""Read-only calls to the GitHub REST API for the factory page (decision 0040).

Every call goes to one fixed address (https://api.github.com/repos/<repo>/...) with GET.
The repository name is checked when the reader is made, and paths are built from fixed
pieces and numbers, so nothing a visitor sends can change where a request goes.

The token is optional. Without one GitHub allows 60 requests an hour from one address, which
is enough for local development; the hosted site sets GITHUB_READ_TOKEN to a fine-grained
token that can only read public repositories (5,000 requests an hour). The token is sent
only in the Authorization header and never logged or returned.
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

API = "https://api.github.com"
TIMEOUT_SECONDS = 5
REPO_PATTERN = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")


class GitHubError(Exception):
    """GitHub could not be reached or answered with an error. The message never holds the
    token or the response body."""


# Opens a request and returns the response body; tests pass their own
Opener = Callable[[urllib.request.Request], bytes]


def _open(request: urllib.request.Request) -> bytes:
    # S310 warns that urlopen also opens file: and other schemes. Safe: every request is
    # built in GitHubReader.get from the fixed https://api.github.com address.
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
        return response.read()


class GitHubReader:
    def __init__(self, repo: str, token: str | None = None, opener: Opener = _open) -> None:
        if not REPO_PATTERN.match(repo):
            raise ValueError("FACTORY_REPO must look like owner/name")
        self.repo = repo
        self._token = token or None
        self._opener = opener
        self.calls = 0  # how many requests this reader has made, for the page's footer

    def get(self, path: str, params: dict[str, str | int] | None = None) -> Any:
        """GET /repos/<repo>/<path> and return the decoded JSON."""
        if not re.fullmatch(r"[a-z0-9_/-]*", path):
            raise ValueError(f"unexpected GitHub path: {path!r}")
        url = f"{API}/repos/{self.repo}/{path}".rstrip("/")
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "dockhand-factory-page",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        # S310 again: safe for the same reason as in _open, the address starts with API
        request = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310
        self.calls += 1
        try:
            body = self._opener(request)
        except urllib.error.HTTPError as error:
            raise GitHubError(f"GitHub answered {error.code} for {path}") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise GitHubError(f"GitHub could not be reached for {path}") from None
        return json.loads(body)


GRAPHQL = "https://api.github.com/graphql"


class GitHubGraphQL:
    """GitHub's GraphQL API, which is the only way to edit a Projects board. Used by the
    board sync (project_board.py) with a classic token that has only the `project` scope
    (decision 0041). Every request goes to the one fixed address; the query text comes from
    this code and the values travel separately as variables, never pasted into the query."""

    def __init__(self, token: str, opener: Opener = _open) -> None:
        if not token:
            raise ValueError("PROJECT_TOKEN is not set")
        self._token = token
        self._opener = opener
        self.calls = 0

    def run(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps({"query": query, "variables": variables}).encode()
        headers = {
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "dockhand-factory-board",
            "Authorization": f"Bearer {self._token}",
        }
        # S310: safe, the address is the fixed GRAPHQL constant
        request = urllib.request.Request(GRAPHQL, data=body, headers=headers, method="POST")  # noqa: S310
        self.calls += 1
        try:
            answer = json.loads(self._opener(request))
        except urllib.error.HTTPError as error:
            raise GitHubError(f"GitHub's GraphQL API answered {error.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise GitHubError("GitHub's GraphQL API could not be reached") from None
        if answer.get("errors"):
            # GitHub's messages say what was wrong (a missing scope, an unknown field) and
            # never echo the token
            messages = "; ".join(e.get("message", "?") for e in answer["errors"])
            raise GitHubError(f"GitHub's GraphQL API refused the request: {messages}")
        return answer["data"]
