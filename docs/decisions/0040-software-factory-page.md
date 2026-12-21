# 0040: A page that shows the software factory at work

## Context

The software factory (decisions 0033 to 0035, `docs/software-factory.md`) runs on GitHub: spec issues, labels, Actions workflows and pull requests. It works, but nothing shows it as a picture: what is waiting, what an agent is building right now, which checks passed, what the eval gate scored. "Future ideas" in `AGENTS.md` listed a kanban board. The owner chose to build it now, in two pull requests: first a Factory page on the website that shows the board and the agents at work, then a GitHub Projects board kept in step with the labels. The owner also chose that the page is public, and that the `ready-to-build` label stays the only thing that starts a build.

## Options

1. **Where the picture lives:** a GitHub Projects board only, a Dockhand page only, or both. (Both. A Projects board can be dragged around but shows nothing of what an agent is doing inside a step; a Dockhand page can show that, and is visible to visitors without a GitHub account.)
2. **Who sees the page:** the public website, or admins in the console. (Public, beside "Built in the open". The repository is public, so the page shows nothing GitHub doesn't already show.)
3. **How the page gets its data:** the browser calls GitHub itself; a GitHub Action writes a snapshot somewhere the site reads; or the API server reads GitHub and keeps the result. (The API server. The browser would spend each visitor's own 60-an-hour GitHub allowance and couldn't use a token; a snapshot written by an Action would need a database secret in Actions and would lag. The server reads GitHub once a minute at most and every visitor shares that picture.)
4. **How the server calls GitHub:** a GitHub library, or Python's own `urllib`. (`urllib`: a handful of GET requests to one address need no new library.)
5. **How eval scores reach the page:** GitHub keeps a job's summary page out of its API. The gate could upload a file, or write a GitHub annotation, which the API does return. (An annotation: one line printed by `gate.py`, no workflow change, readable without downloading anything.)
6. **What starts a build:** the label, or moving a card on the board. (The label, the owner's choice. It already checks that only the owner can start a build; a board column would need a second place to check that.)

## Choice

- **`GET /api/factory`** (`src/dockhand/api/factory.py`), no sign-in, open in the live demo (it changes nothing). It never touches Dockhand's database.
- **`src/dockhand/factory/`:**
  - `github.py`: `GitHubReader`, GET only, to `https://api.github.com/repos/<FACTORY_REPO>/...`. The repository name is checked when the reader is made, and paths may hold only lowercase letters, digits, `-`, `_` and `/`. 5-second timeout. Errors never carry the response or the token.
  - `board.py`: plain functions over GitHub's JSON. A card's column comes from its issue's labels and state, its pull request (linked by "Closes #N" in the description), and the latest runs of CI and the eval gate on the pull request's newest commit: Idea, Ready, Building, Checks, Review (every check passed, waiting for the owner), Done (merged in the last 14 days, at most 8). Pull requests made in a Claude Code session, closing no spec, join at Checks. The agents panel shows each factory agent and check (decomposer, build agent, CI, eval gate, AI review), what it is running and on which step, and its last run. Totals cover 7 days.
  - `snapshot.py`: gathers it all and keeps one snapshot for 60 seconds, shared by every visitor. A lock allows one rebuild at a time; while it runs, other visitors get the last snapshot at once instead of waiting for GitHub (only the very first visitor waits). Eval scores, AI review summaries and the build agent's comments are remembered once fetched. A detail GitHub refuses is left out; if the lists can't be read, the last snapshot is shown marked stale, and GitHub isn't asked again until the minute is up.
- **Settings:** `FACTORY_REPO` (default `mikeatredtreelabs/dockhand`) and `GITHUB_READ_TOKEN`, optional. Without a token GitHub allows 60 requests an hour, enough locally; the hosted API sets a fine-grained token with access to public repositories only and no permissions, which raises it to 5,000. The token is left out of the settings' printed form.
- **The eval gate** prints `::notice title=Eval gate::billing 7/7 baseline 7 ok; ...`, or `no agents affected`, in GitHub Actions (`gate.notice`).
- **Run names:** the build and decompose workflows name each run `Build spec #N` and `Decompose spec #N`, so a run can be tied to its issue. Older runs carry the issue's title and are matched by it. Runs whose job was skipped (a different label) are ignored.
- **The page:** `/factory` on the website (`web/app/(site)/factory/`), in the site's menu as "Software factory" and linked from "Built in the open". It asks for a new picture every 30 seconds.
- **The gate:** `src/dockhand/factory/` affects no agent's evals.

## Consequences

- A first visit after a quiet minute costs about 25 GitHub requests (fewer once details are remembered, about 4 a minute after that), whatever the number of visitors.
- The page shows which step a job is on, not what the model is thinking: GitHub reports steps, and logs only once a job finishes. The build agent's own words appear only if it comments on the issue.
- Eval scores appear only for runs after this change; older runs show their check as passed or failed without scores.
- The hosted API needs `GITHUB_READ_TOKEN` added in Vercel; if it is missing the page still works, but GitHub's 60-an-hour limit will make it go stale under use.
- Pull request 2 adds the GitHub Projects board and a workflow that keeps its columns in step with the labels and pull requests; it needs a token that can edit the board, stored as an Actions secret.
