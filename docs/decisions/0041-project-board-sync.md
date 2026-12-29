# 0041: A GitHub Projects board kept in step with the factory

## Context

Decision 0040 put the software factory on the website as a board. The owner also wanted the board where they already work: a GitHub Projects board they can open beside the issues, with the same columns. They chose that the `ready-to-build` label stays the only thing that starts a build, that the board is public like the repository, and that the sync job uses a classic token with only the `project` scope.

## Options

1. **Who moves the cards:** GitHub's own built-in board automations, or a job of ours. (Ours. The built-in ones can set a column when an item is added, closed or merged, but can't read labels or check runs, so Ready, Building, Checks and Review would be wrong.)
2. **Where the column rules live:** written again for the board, or shared with the Factory page. (Shared: the sync calls the page's own code, `board.py`, so the two can never disagree.)
3. **The token.** GitHub's fine-grained tokens can't edit a board owned by a personal account (GitHub's documentation lists it as a limitation). A classic token with only the `project` scope, a GitHub App, or moving the board to an organization. (Classic, `project` only, the owner's choice: it can edit boards and nothing else, no code or repositories. An App would not be tied to one account, but takes more setup and a private key to keep.)
4. **Dragging a card by hand:** let it start or change work, or put it back. (Put it back on the next sync: the labels, pull requests and checks are the truth, as the owner chose.)
5. **The board's columns:** reuse the built-in Status field (Todo, In Progress, Done), or add a field. (A single-select field "Stage" with the six columns, created by the setup command; changing the built-in field's options through the API is less dependable. GitHub's API can't edit views, so the owner sets the view to group by Stage once, by hand.)

## Choice

- **`src/dockhand/factory/project_board.py`:** `setup` finds the board "Dockhand software factory" by its exact title or creates it, makes it public with a short description, and adds the Stage field (Idea, Ready, Building, Checks, Review, Done). `sync` gathers the Factory page's snapshot with the workflow's own read-only token, then for each card adds it to the board if missing and sets its Stage if wrong. The page reads only recent activity, so a card missing from it may just be quiet: each board item's own state comes back with the board's items, and a missing card closed without merging or as not planned is archived, one merged or closed as done moves to Done, and one still open stays where it is. Items the owner added by hand without a stage, and Done items, are left alone. Only changes are sent, so a quiet sync makes 2 GraphQL calls.
- **`GitHubGraphQL`** (`github.py`): POST to the fixed `https://api.github.com/graphql`, query text from the code, values as variables. GraphQL errors are reported by GitHub's message, never with the token.
- **`.github/workflows/project-board.yml`:** runs on issue and pull request changes (pull requests through `pull_request_target`, which runs the workflow and code from `main` and never the pull request's own, so a branch can't change what runs while the token is present), when a factory workflow (build, decompose, CI, Evals, AI review) is requested or completes, every hour as a safety net, and by hand (`sync` or `setup`). Read-only workflow permissions; `PROJECT_TOKEN` is given to the one step that needs it; pull requests from forks don't run it; no event text reaches the shell. One sync at a time (`concurrency`). Without the secret it skips.
- **Owner's work only, on the board and the Factory page:** anyone can open an issue on a public repository, and the Spec form labels it `spec`. `board.factory_work` keeps issues and pull requests opened by the owner, the Claude app or the workflows' token (decomposed specs), plus any spec the owner has labelled `ready-to-build`.

## Consequences

- One more secret, `PROJECT_TOKEN`, that expires; when it does the board stops moving (the workflow fails), and the Factory page is unaffected. Renew it before it expires.
- The board lags an event by the time a workflow takes to start, usually under a minute.
- A stranger's spec issue no longer appears on the Factory page until the owner labels it.
- The token can edit any of the owner's boards, not just this one; that is the narrowest classic scope there is.
