# 6. Error handling

Code: [`src/dockhand/harness/errors.py`](../../src/dockhand/harness/errors.py), used by the loop in [`loop.py`](../../src/dockhand/harness/loop.py). The model side is in [`model_client.py`](../../src/dockhand/harness/model_client.py), the warehouse side in [`tools/warehouse.py`](../../src/dockhand/tools/warehouse.py) and [`warehouse/db.py`](../../src/dockhand/warehouse/db.py), and the demo fault switch in [`faults.py`](../../src/dockhand/harness/faults.py). Tests: [`tests/test_errors.py`](../../tests/test_errors.py), [`tests/test_model_client.py`](../../tests/test_model_client.py).

## What it does

Real warehouse systems go down, time out and return errors. Models sometimes fail to reply, or reply with something unusable. Error handling decides, for each failure, whether to quietly try again, tell the agent so it can work around it, or stop the run and hand it to a person.

Before this component, most failures crashed the run: a database error inside a tool, Claude Code failing three times, or an unusable reply. A crash loses the work, gives nobody a handoff, and (because the ledger row is written when a run ends) **leaves the run's cost out of the monthly budget**.

The goal: **no failure crashes a run.** Every run ends either completed or stopped with a handoff, and every run is recorded.

## How it works

### Three kinds of failure

| Kind | Examples | Response | Who handles it |
|---|---|---|---|
| **Temporary**: likely to work if tried again | Lost database connection; a query cancelled after its time limit; the Claude Code process crashing or timing out | Retry quietly, with a pause that grows each time | The harness. The agent never knows |
| **Permanent**: trying again won't help, but the agent can adapt | Bad input; a bug in a tool; a temporary failure that kept failing | Tell the agent with an error result | The agent |
| **Fatal**: the run cannot usefully continue | The model unreachable after its retries; three tool errors in a row; a second unusable reply | Stop with a handoff, like a budget stop | A person |

```mermaid
flowchart TB
  F["Something failed"] --> K{"What kind?"}
  K -->|"temporary"| R["Retry with a growing pause"]
  R --> OK{"Worked?"}
  OK -->|yes| C["Carry on as if nothing happened"]
  OK -->|"no, tries used up"| P
  K -->|"permanent"| P["Tell the agent: error result"]
  P --> N{"Third tool error in a row?"}
  N -->|no| A["Agent works around it"]
  N -->|yes| S
  K -->|"fatal"| S["Stop: harness writes the handoff"]
```

### Tool failures

```mermaid
flowchart TB
  T["Agent asks for get_receipt"] --> V{"Input valid?"}
  V -->|no| E1["Error result: what was wrong"]
  V -->|yes| Q["Run the query, 5 s limit"]
  Q -->|ok| OK["Result to the agent"]
  Q -->|"connection lost or query cancelled"| RT{"Tries left, and time for the pause?"}
  RT -->|"yes: drop the connection, wait, try again"| Q
  RT -->|no| E2["Error result: not responding"]
  Q -->|"any other error"| E3["Error result: internal error"]
  E1 --> CNT{"Third error in a row?"}
  E2 --> CNT
  E3 --> CNT
  CNT -->|no| BACK["Back to the agent"]
  CNT -->|yes| STOP["Stop: tool_failures"]
```

1. **A time limit on every query.** The agent's database connection sets PostgreSQL's `statement_timeout` to 5 seconds, and opening a connection gives up after 5 seconds. A hung query is cancelled instead of using the run's whole two minutes.
2. **The tool says which failures may pass.** The warehouse tools catch `psycopg.OperationalError` (a lost connection, or a query cancelled by the time limit) and `psycopg.InterfaceError` (a connection already closed), and raise `TemporaryToolError`. The **error type** decides, never the wording of the message, which could change between versions. Any other error is left alone.
3. **Reconnect before retrying.** A dropped connection stays broken, so a retry on it would fail every time. The tools read through an `AgentConnection`, which throws away a failed connection; the next query opens a fresh one, as the same read-only user with the same settings.
4. **The harness retries.** `run_tool` (errors.py) tries a tool up to 3 times when it raises `TemporaryToolError`, waiting 0.5 s and then 1 s. A pause that would not fit in the run's remaining time is skipped and the tool is reported as not responding.
5. **Every failure becomes an error result**, never an exception: an unknown tool, refused input, a tool that kept failing, or any other error. The run goes on, and the agent decides what to do.
6. **Three errors in a row stop the run** with stop reason `tool_failures`. Without this, an agent can keep calling a dead tool until its budget runs out. A successful tool call resets the count.

### Model failures

```mermaid
flowchart TB
  M["Model call"] -->|"process failed or timed out"| W["Wait 2 s, then 4 s, and retry"]
  W -->|"still failing after 3 tries"| S["Stop: model_error, with a handoff"]
  W -->|ok| R
  M -->|reply| R{"Usable action?"}
  R -->|yes| GO["Carry on"]
  R -->|no| FIX["Repair turn: say what was wrong, ask again"]
  FIX -->|"usable this time"| GO
  FIX -->|"still unusable"| S
```

- **Claude Code fails or times out.** The model client already tried 3 times; it now waits 2 s and then 4 s between tries, never past the run's deadline (if the pause would not fit, the run stops with `time_limit`). If every try fails, the client raises `ModelError` and the loop stops the run with `model_error`. The handoff quotes the client's error, so a person can see whether it was, for example, the subscription's usage limit.
- **The reply is unusable.** Claude Code's JSON schema makes this rare, but a reply can still say "use a tool" without naming one, or give an empty answer. The parser raises `MalformedReply` with a fixed description of the problem. The loop adds a note to the conversation and asks again:

  ```
  NOTE FROM THE HARNESS:
  Your last reply could not be used: call_tool without a tool name.
  Reply again with exactly one valid action.
  ```

  The unusable reply was a real, paid call, so it counts as a turn and against the budget, and the budget still decides whether the repair turn can happen. One repair is allowed per run; a second unusable reply stops the run with `model_error`.

### Failures outside the turn

- **The knowledge search fails** when the run starts (for example, the database is down). The run goes ahead without the knowledge section, `RunResult.knowledge_failed` is set, and the error is logged.
- **A summary call fails** while the context manager shrinks a long conversation. The context stays over budget, and the budget makes the next turn the last one (component 5).

### Keeping errors safe

A raw database error can contain the SQL, table names, or values from rows. If that reached the model, it could end up in a proposal a brand reads.

- **The agent gets fixed text per kind of failure**: "The system behind this tool is not responding. The harness tried 3 times. Continue with what you have, or say in your answer what could not be checked." or "The tool failed with an internal error...". Nothing from the error itself is included. Tests check that a secret in an error never appears in the result.
- **Repair notes are the harness's own words too.** `parse_action` never quotes the model's reply back in its refusal.
- **Full details go to the log** (Python's `logging`), for a person. The event stream (component 8) records each retry with the kind of error, by type name only, never the message.
- **Retries never widen access.** A reconnect opens the same read-only user, with the same session settings and the same scope.

### Showing it: the fault switch

```
uv run python -m dockhand.agents.receiving --fault get_receipt:flaky
uv run python -m dockhand.agents.receiving --fault get_receipt:down
```

`inject_fault` wraps a tool from the outside, so the warehouse tools' own code is untouched; only the demo command line and tests use it. **flaky** fails the first call; **down** fails every call. Both fail with `TemporaryToolError`, the same way a lost connection does.

Results with the real model (2026-12-08):

| Run | What happened | Turns | Cost |
|---|---|---|---|
| EXC-000001, `get_receipt:flaky` | The retry hid the failure; the agent never noticed and gave its normal proposal | 4 | $0.12 |
| EXC-000002, `get_receipt:down` | 3 tries, then an error result. The agent did **not** invent received counts: it listed the ASN, said the receipt could not be read, gave the recount thresholds per SKU, and proposed getting the count first and notifying nobody yet | 4 | $0.13 |

That second run is the real test of error handling: an honest answer with a stated gap, instead of a crash or a made-up number.

The cutting of a real connection is tested against the database: the test opens the agent's connection, ends it from the server side with `pg_terminate_backend` (as a database restart would), and checks that the next tool call reconnects and returns the brand's rules.

## Design decisions and tradeoffs

- **The tool decides what is temporary; the harness decides what to do about it.** Only the warehouse code knows which database errors may pass, so it marks them with `TemporaryToolError`. The harness stays free of database details and treats every tool the same way.
- **By error type, not message text.** Matching words like "timeout" in a message would break quietly when a library rewords it.
- **Low numbers** ([decision 0006](../decisions/0006-error-handling-limits.md)): 3 tries per tool, 3 errors in a row, one repair turn. Retries of a database query are free; repairs cost a model call, so they are limited.
- **Repairs per run, not per reply.** One repair for the whole run is simpler and cheaper. A model that needs more than one is better handed to a person.
- **Stopping is a handoff, not a crash.** `tool_failures` and `model_error` are stop reasons like `turn_limit`, so a stopped run looks the same to the person taking over and is recorded the same way in the ledger.
- **Real bugs in the harness itself still crash.** Error handling covers failures of the things a run depends on (tools, the model, the knowledge search). A mistake in the loop's own code should fail loudly in testing, not be hidden.
- **Retries cost time.** A tool that is down adds about 1.5 s; a model that is down adds about 6 s plus the failed tries. Both are bounded by the run's time limit.

## In short

Error handling sorts each failure into one of three kinds. Temporary failures (a lost connection, a slow query, a crashed model process) are retried with short, growing pauses. Permanent ones go back to the agent as a fixed error message that never includes the raw error, so it can work around the gap. Fatal ones (the model unreachable, tools failing three times in a row, a second unusable reply) stop the run with a handoff. No failure crashes a run, so every run is recorded and counted against the monthly budget. With the receipt system switched off, the agent said what it could not check instead of inventing numbers.
