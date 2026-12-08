"""Fault injection: make a tool fail on purpose, to show error handling (component 6) working.

Phase 2's demo includes agents recovering from tool failures, so failures must be
reproducible on demand. `inject_fault` wraps one tool from the outside: the tool's own code
is untouched, and only the demo command line and tests use it. Nothing a 3PL runs does.

Two faults:

- flaky: the first call fails as a temporary failure; later calls work. The harness's
  retry hides it, and the agent never notices.
- down: every call fails as a temporary failure. After the retries the agent gets an
  error result and has to answer without that tool's data.
"""

from dataclasses import replace
from typing import Any, Literal

from dockhand.harness.conversation import TemporaryToolError, Tool

Fault = Literal["flaky", "down"]
FAULTS: tuple[Fault, ...] = ("flaky", "down")


def inject_fault(tools: list[Tool], tool_name: str, fault: Fault) -> list[Tool]:
    """The same tools, with `tool_name` failing as `fault` describes."""
    if tool_name not in {tool.name for tool in tools}:
        raise ValueError(f"No tool named {tool_name!r} to inject a fault into")
    return [_faulty(tool, fault) if tool.name == tool_name else tool for tool in tools]


def _faulty(tool: Tool, fault: Fault) -> Tool:
    calls = 0

    def run(tool_input: dict[str, Any]) -> str:
        nonlocal calls
        calls += 1
        if fault == "down" or calls == 1:
            raise TemporaryToolError(f"injected fault: {tool.name} is {fault}")
        return tool.run(tool_input)

    return replace(tool, run=run)
