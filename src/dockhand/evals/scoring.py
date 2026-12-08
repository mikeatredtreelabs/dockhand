"""Score one agent run against a scenario's answer key.

The agent's final answer carries structured findings (FinalAnswer.findings). Scoring
compares them with the scenario's `[expect]` table, one check per fact, using plain code:
no model call, so scoring is free, exact and gives the same result every time.

A scenario passes when every check passes. Each check keeps what was expected and what the
agent said, so a failure explains itself ("notify_brand: expected true, got false").
"""

from dataclasses import dataclass
from typing import Any

from dockhand.evals.scenarios import Expectation
from dockhand.harness.loop import RunResult


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    expected: Any
    got: Any

    def describe(self) -> str:
        return f"{self.name}: expected {_show(self.expected)}, got {_show(self.got)}"


def score(expect: Expectation, result: RunResult) -> list[Check]:
    """Every check for one run, in a fixed order."""
    # The run must end with an answer: a stopped run has no findings to check
    checks = [Check("answered", result.status == "completed", "completed", result.status)]
    findings = result.findings
    if not isinstance(findings, dict):
        checks.append(Check("findings", False, "structured findings", "none"))
        return checks

    if expect.short is not None:
        checks.extend(_short_checks(expect, findings.get("short_skus")))
    for name in ("notify_brand", "recount", "hold_adjustment"):
        wanted = getattr(expect, name)
        if wanted is not None:
            got = findings.get(name)
            checks.append(Check(name, got is wanted, wanted, got))
    if expect.unchecked_includes:
        unchecked = findings.get("unchecked")
        listed = set(unchecked) if isinstance(unchecked, list) else set()
        wanted = sorted(expect.unchecked_includes)
        checks.append(Check("unchecked", set(wanted) <= listed, wanted, unchecked))
    return checks


def _short_checks(expect: Expectation, short_skus: Any) -> list[Check]:
    """Which SKUs are short, and for each: how many units, and above tolerance or not."""
    listed: dict[str, dict] = {}
    if isinstance(short_skus, list):
        listed = {
            item["sku"]: item for item in short_skus if isinstance(item, dict) and "sku" in item
        }
    wanted = sorted(item.sku for item in expect.short or ())
    checks = [Check("short SKUs", sorted(listed) == wanted, wanted, sorted(listed))]
    for item in expect.short or ():
        got = listed.get(item.sku, {})
        units, above = got.get("units_short"), got.get("above_tolerance")
        wanted_units, wanted_above = item.units_short, item.above_tolerance
        checks.append(Check(f"{item.sku} units short", units == wanted_units, wanted_units, units))
        checks.append(
            Check(f"{item.sku} above tolerance", above is wanted_above, wanted_above, above)
        )
    return checks


def _show(value: Any) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    return "nothing" if value is None else str(value)
