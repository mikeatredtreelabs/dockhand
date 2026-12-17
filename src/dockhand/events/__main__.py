"""Traces and cost reports from the event stream (component 8).

    uv run python -m dockhand.events                      # the latest runs and their ids
    uv run python -m dockhand.events trace R-3f9a1c2e7b04 # every step of one run
    uv run python -m dockhand.events trace R-3f9a1c2e7b04 --full   # with every detail
    uv run python -m dockhand.events costs                # this month, by agent
    uv run python -m dockhand.events costs --month 2026-12

They read as the recorder user. The web dashboard in the operations console (Phase 5) will
read the same tables.
"""

import argparse
import json
import sys
from datetime import UTC, datetime

from dockhand.events.store import EventStore
from dockhand.harness.events import Event
from dockhand.warehouse import catalog
from dockhand.warehouse.db import connect_recorder


def main() -> None:
    parser = argparse.ArgumentParser(description="Traces and cost reports from the event stream.")
    commands = parser.add_subparsers(dest="command")
    trace = commands.add_parser("trace", help="every step of one run")
    trace.add_argument("run_id", help="e.g. R-3f9a1c2e7b04")
    trace.add_argument("--full", action="store_true", help="print every event's details")
    costs = commands.add_parser("costs", help="what each agent used in a month")
    costs.add_argument("--month", help="YYYY-MM; default: this month (UTC)")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    with connect_recorder() as conn:
        store = EventStore(conn)
        if args.command == "trace":
            events = store.events(args.run_id)
            if not events:
                sys.exit(f"No events for run {args.run_id}.")
            print_trace(events, args.full)
        elif args.command == "costs":
            start, end = _month(parser, args.month)
            print_costs(store, start, end)
        else:
            print_recent(store)


def print_trace(events: list[Event], full: bool = False) -> None:
    started = events[0].at
    for event in events:
        seconds = (event.at - started).total_seconds()
        print(f"{seconds:6.1f} s  {event.kind:<20} {describe(event)}")
        if full:
            for line in json.dumps(event.data, indent=2, default=str).splitlines():
                print(f"{'':30}{line}")


def describe(event: Event) -> str:
    """One line for one event, for a person reading a trace."""
    d = event.data
    match event.kind:
        case "run_started":
            line = (
                f"{d['agent']} agent, {d['subject']} ({d['brand_id'] or 'every brand'}), "
                f"{d['model']}, instructions {d['instructions_version']}, "
                f"policy {d['policy_version']}"
            )
            if d.get("parent_run_id"):
                line += f"; handed {d['message']} by the supervisor run {d['parent_run_id']}"
            return line
        case "knowledge_retrieved":
            if d["failed"]:
                return "the search failed; the run went ahead without knowledge"
            return (
                f"{len(d['sources'])} sections: "
                + "; ".join(d["sources"][:3])
                + ("; ..." if len(d["sources"]) > 3 else "")
            )
        case "model_call":
            what = "summary of earlier turns" if d["purpose"] == "context" else f"turn {d['turn']}"
            model = f" on {d['model']}" if d.get("model") else ""
            return (
                f"{what}{model}: {d['total_tokens']:,} tokens, ${d['cost_usd']:.3f}, "
                f"{d['duration_ms'] / 1000:.1f} s"
            )
        case "harness_note":
            return {"wind_down": "last turn, no tools", "repair": "repair turn"}.get(
                d["why"], d["why"]
            )
        case "tool_requested":
            return f"{d['tool']} {json.dumps(d['input'], sort_keys=True)}"
        case "permission_decision":
            value = "" if d["value_cents"] is None else f", ${d['value_cents'] / 100:,.2f}"
            line = f"{d['outcome']} ({d['rule']}{value})"
            return line if d["outcome"] == "allow" else f"{line}: {d['reason']}"
        case "tool_retry":
            return f"{d['tool']} try {d['attempt']} failed ({d['error_kind']}), retrying"
        case "tool_result":
            how = "error" if d["is_error"] else "ok"
            if not d["ran"]:
                how = "not run: the hook answered"
            text = d["output"].replace("\n", " ")
            short = text[:90] + ("..." if len(text) > 90 else "")
            return f"{how}, {d['duration_ms']} ms: {short}"
        case "approval_requested":
            return f"{d['approval_number']} for {d['tool']}"
        case "run_paused":
            return (
                f"waiting for a person: {d['approval_number']} ({d['tool']}); this part used "
                f"{d['turns']} turns, ${d['cost_usd']:.2f}"
            )
        case "run_resumed":
            if d["reason"] == "crash":
                how = "carried on after a crash"
            else:
                how = f"{d['approval_number']} {d['reason']} by {d['decided_by']}"
            return f"part {d['part']}: {how}"
        case "run_ended":
            return (
                f"{d['status']} ({d['stop_reason']}), {d['turns']} turns, {d['tokens']:,} tokens, "
                f"${d['cost_usd']:.2f}, {d['seconds']:.0f} s"
            )
        case "handed_off":
            return f"{d['agent']} agent on {d['exception']}: run {d['child_run_id']}"
        case "handoff_refused":
            return f"{d['exception']} not handed off: {d['reason']}"
        case "message_routed":
            return f"sent to a person by the harness: {d['reason']}"
        case "model_routed":
            effort = f", effort {d['effort']}" if d.get("effort") else ""
            return f"{d['model']} ({d['tier']} tier{effort}, {d['rule']}): {d['reason']}"
        case "answer_checked":
            if d["passed"]:
                return "matches the records"
            return "does not match the records: " + "; ".join(d["problems"])
        case "model_escalated":
            why = {"unusable_reply": "an unusable reply", "model_unreachable": "no reply"}
            return (
                f"moved up to {d['to_model']} ({d['to_tier']}) after "
                f"{why.get(d['why'], d['why'])} from {d['from_model']}"
            )
    return json.dumps(d, default=str)


def print_costs(store: EventStore, start: datetime, end: datetime) -> None:
    rows = store.costs(catalog.THREEPL_ID, start, end)
    print(f"{catalog.THREEPL_NAME}, {start:%B %Y} (API-equivalent dollars, not billed)\n")
    print(f"{'agent':<14}{'runs':>5}{'stopped':>9}{'tokens':>11}{'cost':>9}   held for approval")
    for row in rows:
        decided = ""
        if row.held:
            decided = f"{row.held} ({row.approved} approved, {row.rejected} rejected"
            rate = row.override_rate
            decided += f", {rate:.0%} overridden)" if rate is not None else ")"
        print(
            f"{row.agent:<14}{row.runs:>5}{row.stopped:>9}{row.tokens:>11,}"
            f"{'$' + format(row.cost_usd, '.2f'):>9}   {decided or '0'}"
        )
    if not rows:
        print("No runs this month.")
    else:
        total = sum(row.cost_usd for row in rows)
        print(f"{'total':<14}{sum(r.runs for r in rows):>5}{'':>20}{'$' + format(total, '.2f'):>9}")


def print_recent(store: EventStore) -> None:
    runs = store.recent_runs(catalog.THREEPL_ID)
    if not runs:
        print("No runs yet.")
    for run_id, part, started, agent, subject, status, reason, turns, cost in runs:
        which = f" part {part}" if part > 1 else ""
        print(
            f"{run_id or '(before events)':<16} {started:%Y-%m-%d %H:%M}  {agent:<12} {subject}  "
            f"{status} ({reason}){which}, {turns} turns, ${cost:.2f}"
        )
    print("\nSee one run: uv run python -m dockhand.events trace RUN_ID")


def _month(parser: argparse.ArgumentParser, value: str | None) -> tuple[datetime, datetime]:
    """The first moment of a month and of the next one, in UTC."""
    if value is None:
        now = datetime.now(UTC)
        year, month = now.year, now.month
    else:
        try:
            year, month = (int(part) for part in value.split("-"))
            datetime(year, month, 1)
        except ValueError:
            parser.error("--month must look like 2026-12")
    start = datetime(year, month, 1, tzinfo=UTC)
    end = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=UTC)
    return start, end


if __name__ == "__main__":
    main()
