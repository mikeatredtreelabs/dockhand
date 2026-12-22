# Software factory: spec to pull request

## What it does

A *software factory* is a pipeline that turns a written request into reviewed, tested code, with an AI coding agent doing the building. Dockhand's first step toward one is the **build-from-spec** workflow:

1. The owner writes a **spec**: a GitHub issue from the Spec template, with a goal, acceptance criteria, scope and security notes. A spec too large for one pull request can be **decomposed** first: the owner adds the `decompose` label, and Claude splits it into 2 to 6 small specs with a checklist on the large one (decision 0035, see "Splitting a large spec" below).
2. The owner adds the **`ready-to-build`** label. That is the approval.
3. A GitHub Action runs **Claude Code**, which reads `AGENTS.md`, builds the spec on a new branch, runs the linter, the security checks and the tests, and opens a pull request.
4. **CI** checks the pull request independently, and the **eval gate** runs the evals of any agent the change could affect (decision 0033).
5. An **AI review** reads the change against `AGENTS.md` and comments on anything that breaks a rule (decision 0034). It is advice for the owner, never an approval.
6. The owner reviews and merges. Branch protection blocks merging until CI and the eval gate pass.

This mirrors Dockhand itself: an agent does the work, automated checks catch problems, and a person approves the decision that matters.

The website's **Software factory** page (`/factory`, decision 0040) shows all of this working, live; see "The factory page" below.

## How it works

```mermaid
flowchart TD
    BIG["Owner writes a large spec<br/>and adds decompose"] --> D["Claude splits it into<br/>2 to 6 small specs + checklist"]
    D --> W
    W["Owner reads or writes a spec<br/>(issue from the Spec template)"] --> L{"Owner adds<br/>ready-to-build label"}
    L -- "someone else labels it" --> X["Workflow skips<br/>(owner-only check)"]
    L -- owner --> A["build-from-spec workflow starts<br/>fresh machine + test database"]
    A --> C["Claude Code reads AGENTS.md<br/>and the spec (as data)"]
    C --> B["Builds on branch spec/N-name<br/>writes code, tests, docs"]
    B --> T{"ruff format, ruff check<br/>(incl. security rules), pytest"}
    T -- fail --> B
    T -- pass --> P["Pushes branch,<br/>opens PR 'Closes #N'"]
    C -- "spec unclear or unsafe" --> Q["Comments on the issue<br/>and stops"]
    P --> CI["CI and the eval gate<br/>run independently"]
    P --> AR["AI review comments<br/>against AGENTS.md (advisory)"]
    CI --> R{"Owner reviews"}
    AR --> R
    R -- "changes needed" --> W
    R -- approve --> M["Merge to main<br/>(blocked until CI passes)"]
```

The pieces:

| File | Role |
|---|---|
| `.github/ISSUE_TEMPLATE/spec.yml` | The spec form: phase and component, goal, acceptance criteria, out of scope, docs to update, security considerations |
| `.github/workflows/decompose-spec.yml` | Starts on the owner's `decompose` label; Claude splits a large spec into small spec issues and comments a checklist (decision 0035) |
| `.github/workflows/build-from-spec.yml` | Starts on the label, prepares the machine, and runs Claude Code with the build instructions |
| `.github/pull_request_template.md` | The checklist every pull request answers, whether written by a person or by Claude |
| `.github/workflows/ci.yml` | The independent check: lint, security rules, formatting, tests against a real PostgreSQL |
| `.github/workflows/evals.yml` | The eval gate: runs the affected agents' evals and fails below their baselines (decision 0033) |
| `.github/workflows/ai-review.yml` | The AI review: Claude reads the change against `AGENTS.md` and comments; never approves (decision 0034) |
| `src/dockhand/factory/`, `/factory` | The factory page: reads the repository's activity and draws the board and the agents at work (decision 0040) |
| `.github/workflows/project-board.yml` | Keeps the public GitHub Projects board "Dockhand software factory" in step with the same columns (decision 0041) |
| Branch protection on `main` | Requires a pull request and the `python` and `evals` checks; applies to the owner too |

## Guards, and why each exists

The workflow holds a Claude sign-in token and can push code to a public repository, so it is locked down like any other agent with real permissions.

| Guard | What it prevents |
|---|---|
| Owner-only trigger (`sender == repository_owner`), on top of the action's own write-access check | Anyone else spending the API budget or getting code built |
| The label is the approval; the spec form tells the owner to read the whole spec first | Building a spec that someone else edited to include hidden instructions (prompt injection) |
| The prompt says the issue is data and must not override `AGENTS.md`, workflows, secrets or permissions | A spec talking the agent into changing its own guardrails |
| A narrow allowed-tools list: file edits, `uv run ruff`/`pytest`, specific `git` and `gh` commands only | The agent running arbitrary shell commands |
| `permissions: {}` by default; the job asks only for what it needs | A compromised step getting broad repository access |
| `--max-turns 40` and a 30-minute timeout | Runaway cost |
| The agent opens a pull request and never merges | Unreviewed code reaching `main` |
| Branch protection with required CI, enforced for admins too | Merging anything that fails the checks, by anyone |
| `CLAUDE_CODE_OAUTH_TOKEN` stored as an encrypted repository secret | The token appearing in code or logs |

The AI review (`ai-review.yml`) reads text anyone with a pull request can write, so it has its own guards:

| Guard | What it prevents |
|---|---|
| Runs only for branches of this repository opened by the owner or the Claude app; the `re-review` label counts only when the owner adds it | Strangers spending the owner's subscription |
| Exact, strict tool list: read files, `gh pr view`, `gh pr diff`, `gh pr comment`, inline comments (`--permission-mode default`) | A pull request's text talking the reviewer into running commands |
| Workflow token can read the code, not write it; the checkout keeps no token; no approve, push or merge | A fooled reviewer changing code or letting a change through |
| The prompt says the pull request is data; at most 10 line comments, 30 turns, 20 minutes | Injected instructions, comment floods, runaway cost |
| Not a required check | A false alarm blocking a merge |
| `tests/test_ai_review_workflow.py` | A later change quietly widening any of the above |

## Splitting a large spec

Decision 0035. The owner writes a large spec as usual and adds the `decompose` label (the workflow takes it off afterwards, so it can be added again after an edit).

```mermaid
flowchart LR
    S["Large spec #P"] -- "owner adds decompose" --> C["Claude reads AGENTS.md,<br/>the spec and the code"]
    C -- "unclear or too small" --> Q["Comments why,<br/>creates nothing"]
    C --> N["Creates 2 to 6 spec issues<br/>'Part K of N of #P', label spec"]
    N --> K["Comments a checklist on #P<br/>in build order"]
    K --> O{"Owner reads each<br/>small spec"}
    O -- "adds ready-to-build" --> B["build-from-spec<br/>(one pull request each)"]
```

Each small spec has the Spec form's sections, is one pull request a person can review in one sitting, and leaves the project working when merged. GitHub ticks a checklist line when its issue closes. The planner has its own guards:

| Guard | What it prevents |
|---|---|
| Only the owner's `decompose` label starts it | Anyone else spending the subscription or flooding the issue list |
| Exact, strict tool list: read files, `gh issue view`, `gh issue create`, `gh issue comment` (`--permission-mode default`) | A spec talking the planner into running commands |
| Workflow token can read the code but not write it, and has no pull request access; the checkout keeps no token | A fooled planner changing code |
| It never adds `ready-to-build`; its issues are created with the workflow's own token, and the build starts only for the owner's label | A small spec being built without the owner reading it |
| The prompt says the spec is data; at most 6 issues, 25 turns, 20 minutes | Injected instructions, runaway cost |
| `tests/test_decompose_workflow.py` | A later change quietly widening any of the above |

## The factory page

`/factory` on the public website draws the factory as a board, with the agents at work above it (decision 0040). It only reads the public GitHub repository; it can't start, stop or change anything.

```mermaid
flowchart LR
    V["Visitor's browser<br/>/factory, every 30 s"] --> API["GET /api/factory<br/>(no sign-in)"]
    API --> C{"Snapshot younger<br/>than 60 s?"}
    C -- yes --> S["Shared snapshot"]
    C -- no --> G["snapshot.py asks GitHub (GET only):<br/>spec issues, pull requests, runs,<br/>running steps, eval notices, AI reviews"]
    G -- "GitHub down" --> OLD["Last snapshot,<br/>marked stale"]
    G --> B["board.py places each card<br/>and works out the agents and totals"]
    B --> S
    S --> V
```

Where a card goes:

| Column | When |
|---|---|
| Idea | An open spec issue without the `ready-to-build` label |
| Ready | Labelled `ready-to-build`, no pull request yet (flagged if the last build ended without one) |
| Building | The build agent is running for it (`Build spec #N`), or its pull request is a draft |
| Checks | Its pull request is open and CI or the eval gate is still running, or one of them failed (flagged) |
| Review | Every check passed on the pull request's newest commit; waiting for the owner to merge |
| Done | Merged (or the spec closed as done) in the last 14 days, at most 8 cards |

Pull requests made in a Claude Code session, which close no spec, appear too, from Checks onward: they pass the same gates. Each card shows its checks, the eval gate's score per agent (from the gate's `Eval gate` annotation), the AI review's summary and the build agent's latest comment. The agents panel shows the decomposer, the build agent, CI, the eval gate and the AI review, each with the step it is running now (GitHub reports steps, not the model's thinking) or its last run. Totals cover the last 7 days.

Code: `src/dockhand/factory/` (`github.py` reads GitHub, `board.py` places cards, `snapshot.py` gathers and keeps the picture for a minute), `src/dockhand/api/factory.py`, `web/app/(site)/factory/`. Settings: `FACTORY_REPO` and `GITHUB_READ_TOKEN` (a fine-grained token that can only read public repositories; optional locally, needed on the hosted API for GitHub's higher limit).

### The GitHub Projects board

The same board also lives on GitHub, as the public project "Dockhand software factory" (decision 0041), so the owner can see it beside the issues. A GitHub Action, `project-board.yml`, keeps it in step: whenever an issue or pull request changes, or a factory workflow starts or finishes (and every hour as a safety net), it runs `python -m dockhand.factory.project_board sync`. That works out every card's column with the Factory page's own code and moves the cards on the board to match, through a field called **Stage**.

```mermaid
flowchart LR
    E["Issue or pull request changes,<br/>a factory workflow starts or ends,<br/>or the hourly safety net"] --> A["project-board.yml<br/>(read-only workflow token)"]
    A --> S["Same snapshot as the Factory page<br/>(board.py decides each column)"]
    S --> D{"Card on the board,<br/>in the right Stage?"}
    D -- missing --> ADD["Add it, set its Stage"]
    D -- wrong Stage --> MOVE["Set its Stage"]
    D -- right --> NOTHING["Leave it"]
    S --> GONE["Card no longer on the page:<br/>closed unfinished: archive<br/>finished: Done; open: leave"]
```

- The labels stay in charge. Dragging a card by hand doesn't start anything; the next sync puts it back. Only the `ready-to-build` label starts a build.
- The board and the page show only the owner's and the factory's work (`board.factory_work`): anyone can open an issue on a public repository, and the Spec form labels it `spec`. A stranger's spec appears once the owner labels it `ready-to-build`.
- The sync edits the board with `PROJECT_TOKEN`, a classic token with only the `project` scope (fine-grained tokens can't edit a personal account's board). It reads the repository with the workflow's own read-only token. Pull requests start it through `pull_request_target`, which runs the code on `main`, never the pull request's own, so a branch can't reach the token.
- Setup, once: `python -m dockhand.factory.project_board setup` with `PROJECT_TOKEN` set (or Actions → Project board → Run workflow → `setup`) creates the board, makes it public and adds the Stage field. GitHub's API can't edit views, so then open the board, set the view's layout to **Board** and its columns to **Stage**.

### The token detail

GitHub does not let actions taken with a workflow's built-in token trigger other workflows, so a pull request opened that way would never get a CI run. The checkout step therefore does not keep the built-in token (`persist-credentials: false`), and the build pushes and opens its pull request as the Claude GitHub App. Those actions do trigger workflows, so CI runs on the pull request like on any other. Confirmed on the first real run (issue #2, pull request #3).

## Design decisions and tradeoffs

- **Claude Code's official GitHub Action** instead of a hand-written script that calls the API. The factory is tooling, not the product, so using the maintained action is the right trade. The hand-built work goes into Dockhand's harness.
- **Subscription token instead of an API key.** Builds draw on the owner's Claude subscription limits rather than per-token API billing, which keeps the cost of a solo project predictable. The tradeoffs: the token is tied to one person's account, expires after a year, and heavy use competes with interactive use for the same limits. A team would use an API key with a spending limit instead, and the workflow comments show the one-line switch.
- **Issues as specs** instead of spec files in the repository. Issues come with a form, labels for approval, comments for questions, and automatic linking to the pull request that closes them.
- **One label as the approval gate.** It's simple and visible, and only people with write access can add labels.
- **The agent may stop and ask.** A comment on the issue is a better outcome than a guess.
- **Evals that block a merge** are built (decision 0033): every pull request, including the factory's, runs the evals of the agents it could affect and can't merge below their baselines (see `evals.md`, "The eval gate").
- **An AI review that advises, not blocks** (decision 0034). AI reviewers raise false alarms, so its findings are comments for the owner, and CI and the eval gate stay the hard gates. It reviews once when a pull request opens and again when the owner adds the `re-review` label, rather than after every push, to keep subscription use low.
- **Decomposition creates the small specs directly** (decision 0035) instead of proposing a split for approval first: a bad split costs closing a few issues, and nothing is built until the owner labels each small spec. They are linked by a checklist comment on the large spec rather than GitHub sub-issues, which keeps it simple; the checklist is edited by hand if specs are added or dropped later.
- **A board on the website, read from GitHub** (decision 0040), rather than only a GitHub Projects board: Projects shows columns but nothing of what an agent is doing inside a step, and visitors need no GitHub account to see the website. The label stays the only thing that starts a build. A GitHub Projects board, kept in step by an Action using the same code, shows the same cards beside the issues (decision 0041).

## Setup (one time)

1. Install the Claude GitHub App on the repository: https://github.com/apps/claude
2. Run `claude setup-token` on your machine. It signs in with your Claude subscription and prints a token valid for one year. Save it as the `CLAUDE_CODE_OAUTH_TOKEN` repository secret (Settings → Secrets and variables → Actions). Renew it before it expires.
3. The `spec` and `ready-to-build` labels, branch protection, and the "Allow GitHub Actions to create pull requests" setting are already configured.

## In short

Write a spec as an issue (or a large one, which Claude splits into small specs when you add `decompose`), add a label, and Claude Code builds it on a branch, runs the same lint, security and test checks as CI, and opens a pull request. CI and the eval gate check it again independently, an AI review comments on anything that breaks the project's rules, and nothing reaches `main` until the checks pass and the owner merges. The agent can build but can't approve. The same principle runs through Dockhand's own agents.
