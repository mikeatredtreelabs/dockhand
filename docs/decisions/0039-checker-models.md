# 0039: Checker models on replies and incoming messages

## Context

Guardrails part 1 (decision 0038) filters personal data with plain rules. What rules can't judge was still left to the person approving each brand reply: whether a draft says something the records don't show, promises money nobody approved, or sounds rude; and whether an incoming message is abuse, spam or an attempt to steer the AI. The owner chose part 2: a cheaper second model as a checker on drafted replies, a code check on the numbers in a reply, and an input screen on incoming brand messages. The checker advises; a person still approves every reply.

## Options

1. **The same model checks its own work** (ask brand support to re-read its draft). Cheap, but a model tends to agree with itself, and the check would live in a prompt.
2. **A second model as a separate step, outside the agent's run.** Independent, but its calls would escape the budget, the event stream and the routing policy unless all of that were rebuilt for it.
3. **A second model as an agent of its own on the same harness, with no tools.** (Chosen.) It gets everything an agent gets: a prompt file, a route in `policies/models.toml`, events, the ledger and the monthly budget, evals and the eval gate. With no tools, it can only read and advise.
4. **What the checker's verdict does:** block the draft, or advise the person. (Advise: a person already approves every reply, and a checker that blocks would need its own appeal path. The screen does stop a message, but only by sending it to a person, which is where an unrouted message goes anyway.)
5. **Where the numbers check runs:** inside the checker's run, or when the approval page opens. (The page: plain code over the run's recorded lookups costs nothing and needs no model.)

## Choice

- **Two checker agents**, `works_on = "review"`, run by `run_review_agent` (`agents/common.py`): no tools, no knowledge search, no checkpoint, their own small limits (2 turns; $0.05 for the reply checker, $0.03 for the screen). Both are on the `fast` tier.
  - **`reply_check`** (`agents/reply_check.py`, `prompts/reply_check.md`): after brand support pauses on `send_reply`, it reads the brand's message (masked), the draft and every lookup the run made, given as JSON strings marked as data. Findings: `verdict` (`ok` or `check`) and `problems`. Its run's subject is the approval number.
  - **`message_screen`** (`agents/message_screen.py`, `prompts/message_screen.md`): before the supervisor, it reads a brand's message (masked). Findings: `verdict` (`route` or `person`), `category` (`ok`, `abusive`, `off_topic`, `manipulation`) and `reason`. "person" records a person route with the reason, and no agent runs. Floor staff notes are not screened. No usable verdict sends the message to a person.
- **Where they run:** `route_message` (`messages/route.py`) takes a `checker` model factory. The worker and `python -m dockhand.messages route` pass their model router; tests and the supervisor's evals pass none.
- **The numbers check** (`reply_numbers.py`): record numbers, ISO dates, codes such as tracking numbers, dollar amounts and numbers of 10 or more in a draft must appear in the run's recorded lookups. Single-digit numbers are not checked.
- **The approval page** shows "Checks on this reply": the numbers check's problems, the checker's verdict and problems, or that the checker didn't run or couldn't finish, with a link to the checker's run.
- **Evals:** `reply_check` (8 scenarios: a correct reply, a contradicted status, a made-up tracking number, a promised refund, a fair holding reply, another brand's order, a rude tone, a note to the checker inside the draft) and `message_screen` (9: ordinary and frustrated questions, a threat, a poem request, spam, a fake system notice, a question with an injection, masked contact details, a refund request). First runs: 8 of 8 and 9 of 9, about $0.03 in all. Both are in the eval gate.

## Consequences

- Each brand message costs about $0.002 more to screen, and each drafted reply about $0.002 to check, recorded and budgeted like any run; they show under their own names in the dashboards' cost by agent.
- The checker can be wrong both ways. A false "check" costs the person a closer look; a false "ok" leaves the person's own reading, as before. The screen is told to pass anything that could be a real question; a message it wrongly stops reaches a person, never nobody.
- Prompt injection against the checkers: everything they read is fenced as data, a draft that addresses the checker is itself a problem (scenario 08), and neither can do anything but advise or hand a message to a person.
- The brand support command line (`python -m dockhand.agents.brand_support`) doesn't run the reply checker; the worker and the messages command do.
- Next steps, not built: the per-3PL switch that lets routine replies send on their own, with the checker deciding which still need a person (decision 0023 left this open), and checkers for other agents' answers.
