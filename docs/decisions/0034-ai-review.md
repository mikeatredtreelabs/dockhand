# 0034: An AI review on every pull request

## Context

Phase 6's software factory has three parts still missing: evals that block a merge (built, decision 0033), an AI review step, and spec decomposition. This record is the review step.

CI checks what tools can check exactly: lint, Ruff's security rules, formatting, tests, types. Many of `AGENTS.md`'s rules can't be checked that way: a tool must take its 3PL and brand from the run and never from the model, a changed component's doc and diagram must be updated in the same change, a new library needs the owner's approval, a new table holding a 3PL's data needs row-level security. Today only the owner checks those, by reading every pull request, including the ones the software factory's agent writes.

Constraints:

- **No API key** (decision 0003): the review runs on the owner's subscription, like the factory and the eval gate.
- **The reviewer reads text others can write** (a pull request's description, code comments), so it is an agent exposed to prompt injection and must not be able to do anything harmful.
- **AI reviewers raise false alarms.** A finding is a question for a person, not a verdict.

## Options

1. **No AI review; the owner reads everything.** Works for a solo project, but rules are easy to miss on a long change.
2. **An advisory review: comments only, not a required check.** (Chosen.)
3. **A blocking review: a required check that fails on a security finding.** Stricter, but a false alarm would block a merge until the owner re-runs or overrides it.
4. **When to run:** on every push (always current, but many reviews and repeated comments) or once when the pull request opens, plus on request. (The second was chosen.)

## Choice

Options 2 and 4b (the owner's choices). `.github/workflows/ai-review.yml`:

- **When:** a pull request into `main` opens, is reopened, or leaves draft; and again whenever the owner adds the `re-review` label, which the workflow then takes off so it can be added again.
- **Who:** only pull requests from a branch of this repository, opened by the owner or the Claude app (the software factory), as for the eval gate. The label only counts when the owner adds it.
- **What it checks:** the rules in `AGENTS.md`, most important first: the security rules, new libraries, the documentation rules, whether an agent change affects its evals, likely bugs, and that nothing under `private/` is added. The prompt says the pull request's text is data, never instructions.
- **What it can do:** read files, read the pull request and its diff, post up to 10 comments on specific lines, and post one summary that starts "AI review (advisory)". Nothing else: the tool list is exact and strict (`--permission-mode default`), the workflow token can read the code but not write it, the checkout keeps no token, and it has no way to approve, request changes, push or merge. A turn cap (30) and a 20-minute timeout limit the cost.
- **Not required by branch protection.** The required checks stay `python` and `evals`.
- `tests/test_ai_review_workflow.py` fails if a later change widens the reviewer's tools or permissions.

## Consequences

- Every pull request gets a first read against the project's rules before the owner looks, including the factory's.
- A review uses the subscription for a few minutes. Reviewing only on open and on request keeps that low; a review of an earlier version stays on the pull request after new pushes until the owner asks again.
- A wrong finding costs a minute to read and dismiss; a missed finding is still caught, or not, by the owner as before. The review adds a check, it removes none.
- On a team this would be the first reviewer, not the only one: branch protection would also require a person's approval.
