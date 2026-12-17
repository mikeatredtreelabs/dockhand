# Software factory: spec to pull request

## What it does

A *software factory* is a pipeline that turns a written request into reviewed, tested code, with an AI coding agent doing the building. Dockhand's first step toward one is the **build-from-spec** workflow:

1. The owner writes a **spec**: a GitHub issue from the Spec template, with a goal, acceptance criteria, scope and security notes.
2. The owner adds the **`ready-to-build`** label. That is the approval.
3. A GitHub Action runs **Claude Code**, which reads `AGENTS.md`, builds the spec on a new branch, runs the linter, the security checks and the tests, and opens a pull request.
4. **CI** checks the pull request independently, and the **eval gate** runs the evals of any agent the change could affect (decision 0033).
5. An **AI review** reads the change against `AGENTS.md` and comments on anything that breaks a rule (decision 0034). It is advice for the owner, never an approval.
6. The owner reviews and merges. Branch protection blocks merging until CI and the eval gate pass.

This mirrors Dockhand itself: an agent does the work, automated checks catch problems, and a person approves the decision that matters.

## How it works

```mermaid
flowchart TD
    W["Owner writes a spec<br/>(issue from the Spec template)"] --> L{"Owner adds<br/>ready-to-build label"}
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
| `.github/workflows/build-from-spec.yml` | Starts on the label, prepares the machine, and runs Claude Code with the build instructions |
| `.github/pull_request_template.md` | The checklist every pull request answers, whether written by a person or by Claude |
| `.github/workflows/ci.yml` | The independent check: lint, security rules, formatting, tests against a real PostgreSQL |
| `.github/workflows/evals.yml` | The eval gate: runs the affected agents' evals and fails below their baselines (decision 0033) |
| `.github/workflows/ai-review.yml` | The AI review: Claude reads the change against `AGENTS.md` and comments; never approves (decision 0034) |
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
- **Not yet included** (planned for Phase 6): spec decomposition, meaning one big spec split into several pull requests.
- **Future idea, not decided: a kanban board.** The owner adds tasks to a board, and an agent picks up the ones marked ready and makes the change, as the factory does today with a labelled spec issue. A board would show what is waiting, being built, in review and done. GitHub Projects (a board over the same issues) is one possible basis; the choice is the owner's. See "Future ideas" in `AGENTS.md`.

## Setup (one time)

1. Install the Claude GitHub App on the repository: https://github.com/apps/claude
2. Run `claude setup-token` on your machine. It signs in with your Claude subscription and prints a token valid for one year. Save it as the `CLAUDE_CODE_OAUTH_TOKEN` repository secret (Settings → Secrets and variables → Actions). Renew it before it expires.
3. The `spec` and `ready-to-build` labels, branch protection, and the "Allow GitHub Actions to create pull requests" setting are already configured.

## In short

Write a spec as an issue, add a label, and Claude Code builds it on a branch, runs the same lint, security and test checks as CI, and opens a pull request. CI and the eval gate check it again independently, an AI review comments on anything that breaks the project's rules, and nothing reaches `main` until the checks pass and the owner merges. The agent can build but can't approve. The same principle runs through Dockhand's own agents.
