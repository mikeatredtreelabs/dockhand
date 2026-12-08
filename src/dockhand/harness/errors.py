"""Component 6: error handling.

Warehouse systems go down, time out and return errors; models sometimes fail to reply or
reply with something unusable. This file decides what happens to each failure, so that no
failure crashes a run. Every run ends either completed or stopped with a handoff, and so
every run is recorded in the ledger.

Failures fall into three kinds, and each gets a different response:

- Temporary (a lost database connection, a query that took too long): likely to work if
  tried again. The harness retries the tool after a short pause that grows each time. The
  agent never knows, unless every try fails.
- Permanent (bad input, a bug in a tool, a temporary failure that kept failing): trying
  again will not help, but the agent can adapt. It gets an error result and can work
  around the gap or say what could not be checked.
- Fatal (the model cannot be reached, the same kind of failure again and again): the run
  cannot usefully continue. The loop stops it with a handoff, like a budget stop.

This file holds the tool side and the settings. The model side is in the model client
(retries with growing pauses) and the loop (one repair turn for an unusable reply, and
stopping on repeated tool failures or an unreachable model).

What the agent is told is always a fixed message chosen by the kind of failure. A raw error
can contain SQL, table names or data, so its details go to the log only (and, from Phase 3,
to the event stream), never to the model.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from dockhand.harness.conversation import (
    TemporaryToolError,
    Tool,
    ToolCall,
    ToolInputError,
    ToolResult,
)

logger = logging.getLogger(__name__)

# What the agent is told. Fixed text: nothing from the error itself is ever included.
TOOL_NOT_RESPONDING = (
    "The system behind this tool is not responding. The harness tried {attempts} times. "
    "Continue with what you have, or say in your answer what could not be checked."
)
TOOL_FAILED = (
    "The tool failed with an internal error, and trying it again will not help. Continue "
    "with what you have, or say in your answer what could not be checked."
)
REPAIR_NOTE = (
    "Your last reply could not be used: {problem}. Reply again with exactly one valid action."
)


@dataclass(frozen=True)
class ErrorPolicy:
    """How hard the harness tries before giving up. Kept low for the demo (decision 0006).

    tool_attempts: tries for a tool whose system fails temporarily (first try + retries).
    tool_retry_delays: seconds to wait before each retry, growing each time.
    max_tool_failures_in_row: tool errors in a row before the run stops (tool_failures).
    repair_attempts: extra tries the model gets after an unusable reply.
    """

    tool_attempts: int = 3
    tool_retry_delays: tuple[float, ...] = (0.5, 1.0)
    max_tool_failures_in_row: int = 3
    repair_attempts: int = 1


def run_tool(
    call: ToolCall,
    tools_by_name: dict[str, Tool],
    policy: ErrorPolicy,
    seconds_left: Callable[[], float] = lambda: float("inf"),
    sleep: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, str], None] | None = None,
) -> ToolResult:
    """Run the tool the model asked for, and turn every failure into an error result.

    seconds_left: how long the run has left. A retry whose pause would not fit is skipped.
    on_retry: told the try number and the kind of error (its type name, never its message)
        after each temporary failure, for the event stream (component 8).
    Never raises: whatever goes wrong, the agent gets a ToolResult.
    """
    tool = tools_by_name.get(call.tool)
    if tool is None:
        # The model asked for something it was never given. Nothing runs; the model is told
        # so it can correct itself. (A tool it was given but the policy does not list is
        # blocked by the permission hook, component 7: unknown means forbidden.)
        return ToolResult(call.tool, f"No tool named '{call.tool}' is available.", is_error=True)

    attempts = 0
    while True:
        attempts += 1
        try:
            return ToolResult(call.tool, tool.run(call.input))
        except ToolInputError as error:
            # Refused before anything ran. The message is the harness's own validation
            # text, so the model sees it and can fix its input.
            return ToolResult(call.tool, f"Invalid input: {error}", is_error=True)
        except TemporaryToolError as error:
            logger.warning("Tool %s failed temporarily (try %d): %s", call.tool, attempts, error)
            if on_retry:
                on_retry(attempts, type(error.__cause__ or error).__name__)
            delay = _retry_delay(policy, attempts)
            if attempts >= policy.tool_attempts or delay >= seconds_left():
                message = TOOL_NOT_RESPONDING.format(attempts=attempts)
                return ToolResult(call.tool, message, is_error=True)
            sleep(delay)
        except Exception:
            # Anything else is a bug or a failure that will not pass: no retry. The full
            # error goes to the log for a person; the model gets the fixed message.
            logger.exception("Tool %s failed", call.tool)
            return ToolResult(call.tool, TOOL_FAILED, is_error=True)


def _retry_delay(policy: ErrorPolicy, attempts: int) -> float:
    """The pause before the next try: the delays in order, then the last one repeated."""
    delays = policy.tool_retry_delays or (0.0,)
    return delays[min(attempts - 1, len(delays) - 1)]
