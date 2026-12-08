"""Run the warehouse simulator from the command line.

    uv run python -m dockhand.warehouse --reset --seed 42 --steps 24
    uv run python -m dockhand.warehouse --steps 0 --delay 5     # run until Ctrl+C
    uv run python -m dockhand.warehouse --status                # print a summary, run nothing

Each step is one simulated hour.
"""

import argparse
import itertools
import time
from datetime import UTC, datetime

from dockhand.warehouse.db import connect, reset_warehouse
from dockhand.warehouse.simulator import StepSummary, WarehouseSimulator
from dockhand.warehouse.status import format_status, warehouse_status


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the simulated warehouse.")
    parser.add_argument("--reset", action="store_true", help="delete all warehouse data first")
    parser.add_argument("--seed", type=int, help="fixed seed for repeatable data")
    parser.add_argument("--steps", type=int, default=24, help="hours to simulate; 0 = forever")
    parser.add_argument("--delay", type=float, default=0, help="real seconds between steps")
    parser.add_argument("--shortage-rate", type=float, default=0.3)
    parser.add_argument(
        "--status", action="store_true", help="print a summary per brand and exit (no steps run)"
    )
    args = parser.parse_args()

    with connect() as conn:
        if args.reset:
            start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
            reset_warehouse(conn, start)
            print(f"Warehouse reset. Simulated time starts at {start:%Y-%m-%d %H:%M} UTC.")

        if args.status:
            print(format_status(warehouse_status(conn)))
            return

        simulator = WarehouseSimulator(conn, seed=args.seed, shortage_rate=args.shortage_rate)
        steps = itertools.count() if args.steps == 0 else range(args.steps)
        try:
            for _ in steps:
                _print_summary(simulator.step())
                if args.delay:
                    time.sleep(args.delay)
        except KeyboardInterrupt:
            print("Stopped.")


def _print_summary(summary: StepSummary) -> None:
    parts = [
        f"{len(summary.asns_created)} ASN",
        f"{len(summary.receipts_created)} received",
        f"{len(summary.orders_created)} orders",
        f"{len(summary.orders_shipped)} shipped",
        f"{len(summary.orders_delivered)} delivered",
        f"{len(summary.counts_done)} counted",
    ]
    line = f"{summary.sim_time:%Y-%m-%d %H:%M}  " + ", ".join(parts)
    if summary.recounts_done:
        line += "  recounted: " + ", ".join(summary.recounts_done)
    if summary.exceptions_created:
        line += "  ! exception: " + ", ".join(summary.exceptions_created)
    if summary.damage_reports:
        line += "  damage: " + ", ".join(summary.damage_reports)
    if summary.invoices:
        line += "  invoices: " + ", ".join(summary.invoices)
    if summary.messages_received:
        line += "  message: " + ", ".join(summary.messages_received)
    print(line)


if __name__ == "__main__":
    main()
