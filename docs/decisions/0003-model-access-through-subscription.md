# 0003: Model access through the Claude subscription during development

- **Status:** Accepted
- **Date:** 2026-12-07

## Context

Phase 1 needs the agent to call a Claude model. The usual route is the Claude API with an API key, billed per token. The owner wants development to run on the existing Claude subscription instead of a separate per-use bill.

Anthropic's terms for subscription sign-in (https://code.claude.com/docs/en/legal-and-compliance.md) cover "ordinary use of Claude Code and other native Anthropic applications", and say that developers building products or services "should use API key authentication" and may not "route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users". A subscription token sent straight to the Messages API is not a documented, supported use.

AGENTS.md lists the choice of models as an open decision for the owner.

## Options considered

| Option | For | Against |
|---|---|---|
| Claude API with an API key | Native tool calling; fastest; the standard route for products | Separate per-token bill |
| Subscription token sent directly to the Messages API | Native tool calling on the subscription | Not documented or supported; against the spirit of the terms |
| Headless Claude Code (`claude -p`) signed in with the subscription, its own tools switched off, replying with the next action as JSON | Uses the subscription in a supported way; the agent loop stays hand-built | A few seconds per call to start the process; tool calling is implemented by the harness, not the API; the owner's personal Claude Code settings still load |

## Decision

During development, the model client calls headless Claude Code (`claude -p`) signed in with the owner's subscription. Claude Code's built-in tools are switched off (`--tools ""`), and a JSON schema (`--json-schema`) makes every reply either one tool request or a final answer. The harness runs the tools itself.

The model is **Claude Sonnet** (the `sonnet` alias), chosen by Mike on 2026-12-07.

## Consequences

- The agent loop (component 1) talks to a `Model` interface, not to Claude Code directly. The Claude Code client is one implementation of it (component 2), so an API-key client can be added later without touching the loop.
- **The public demo (Phase 5) will need an API key**, because visitors using it would be routing requests through the owner's subscription. That client is added then.
- Tests never call a real model. They use a scripted fake model, so CI is free, repeatable and needs no subscription credentials.
- Each call runs from an empty working folder so the repository's own `CLAUDE.md` and settings do not leak into the agent's context. The owner's global Claude Code settings still load, because the only flag that skips them (`--bare`) also disables subscription sign-in.
- Usage counts against the subscription's limits. The `total_cost_usd` that Claude Code reports is what the call would have cost with an API key, not a charge.
