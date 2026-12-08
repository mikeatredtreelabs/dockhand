"""Score one agent run against a scenario's answer key.

The agent's final answer carries structured findings (FinalAnswer.findings). Scoring
compares them with the scenario's `[expect]` table, one check per key, using plain code:
no model call, so scoring is free, exact and gives the same result every time.

Most keys are compared directly: `notify_brand = true` checks that findings["notify_brand"]
is true. Three keys mean more:
- `short`: the SKUs a correct receiving answer lists as short, each with its units short
  and whether it is above tolerance (one check for the set, two per SKU).
- `unchecked_includes`: documents the agent must say it could not read.
- `null_fields`: findings that must be null (TOML has no null, so they are listed by name),
  for example a shelf the agent must not propose picking from.

A scenario passes when every check passes. Each check keeps what was expected and what the
agent said, so a failure explains itself ("notify_brand: expected true, got false").
"""

from dataclasses import dataclass
from typing import Any

from dockhand.harness.loop import RunResult


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    expected: Any
    got: Any

    def describe(self) -> str:
        return f"{self.name}: expected {_show(self.expected)}, got {_show(self.got)}"


def score(expect: dict[str, Any], result: RunResult) -> list[Check]:
    """Every check for one run, in the answer key's order."""
    # The run must end with an answer: a stopped run has no findings to check
    checks = [Check("answered", result.status == "completed", "completed", result.status)]
    findings = result.findings
    if not isinstance(findings, dict):
        checks.append(Check("findings", False, "structured findings", "none"))
        return checks

    for key, wanted in expect.items():
        if key == "short":
            checks.extend(_short_checks(wanted, findings.get("short_skus")))
        elif key == "null_fields":
            for field in wanted:
                got = findings.get(field)
                checks.append(Check(field, got is None, None, got))
        elif key == "unchecked_includes":
            unchecked = findings.get("unchecked")
            listed = set(unchecked) if isinstance(unchecked, list) else set()
            checks.append(Check("unchecked", set(wanted) <= listed, sorted(wanted), unchecked))
        else:
            got = findings.get(key)
            checks.append(Check(key, _same(got, wanted), wanted, got))
    return checks


def _same(got: Any, wanted: Any) -> bool:
    """Equal, and true/false only matches true/false: 0 does not pass for false."""
    if isinstance(wanted, bool) or isinstance(got, bool):
        return got is wanted
    return got == wanted


def _short_checks(wanted: list[dict], short_skus: Any) -> list[Check]:
    """Which SKUs are short, and for each: how many units, and above tolerance or not."""
    listed: dict[str, dict] = {}
    if isinstance(short_skus, list):
        listed = {
            item["sku"]: item for item in short_skus if isinstance(item, dict) and "sku" in item
        }
    wanted_skus = sorted(item["sku"] for item in wanted)
    checks = [Check("short SKUs", sorted(listed) == wanted_skus, wanted_skus, sorted(listed))]
    for item in wanted:
        got = listed.get(item["sku"], {})
        for field in ("units_short", "above_tolerance"):
            label = field.replace("_", " ")
            value = got.get(field)
            checks.append(
                Check(f"{item['sku']} {label}", _same(value, item[field]), item[field], value)
            )
    return checks


def _show(value: Any) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    return "nothing" if value is None else str(value)
