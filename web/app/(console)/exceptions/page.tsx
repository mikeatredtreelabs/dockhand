"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge } from "@/components/Badge";
import { ErrorNote } from "@/components/Card";
import { money, when, words } from "@/lib/format";
import type { ExceptionRow, WorkState } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

const FILTERS: (WorkState | "all")[] = [
  "all",
  "waiting_for_person",
  "not_yet_worked",
  "worked_by_agent",
];

// The exceptions queue: every open exception, the agent that worked it, and where it stands.
export default function Exceptions() {
  const { data, error } = usePolling<ExceptionRow[]>("/api/console/exceptions");
  const [filter, setFilter] = useState<WorkState | "all">("all");
  const rows = (data ?? []).filter((r) => filter === "all" || r.state === filter);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto text-lg font-semibold">Open exceptions</h1>
        {FILTERS.map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            className={`rounded-full px-3 py-1 text-xs ${
              filter === f ? "bg-slate-900 text-white" : "bg-white text-slate-700 ring-1 ring-slate-300"
            }`}
          >
            {f === "all" ? `All (${data?.length ?? 0})` : words(f)}
          </button>
        ))}
      </div>
      <ErrorNote message={error} />
      {data && rows.length === 0 && <p className="text-sm text-slate-500">Nothing here.</p>}
      <ul className="divide-y divide-slate-200 overflow-hidden rounded-lg border border-slate-200 bg-white">
        {rows.map((r) => (
          <li key={r.exception_number}>
            <Link
              href={`/exceptions/${r.exception_number}`}
              className="block px-4 py-3 hover:bg-slate-50"
            >
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="font-mono text-sm">{r.exception_number}</span>
                <span className="text-sm">{words(r.type)}</span>
                <span className="text-sm text-slate-500">{r.brand_id}</span>
                {r.value_cents > 0 && (
                  <span className="text-sm text-slate-500">{money(r.value_cents)}</span>
                )}
                <span className="ml-auto">
                  <Badge value={r.state} />
                </span>
              </div>
              <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-slate-500">
                <span>Raised {when(r.created_at)} (simulated)</span>
                {r.agent && <span>Agent: {r.agent}</span>}
                {r.pending_approval && <span>Waiting on {r.pending_approval}</span>}
                {r.run_status === "stopped" && <span>Run stopped: {words(r.stop_reason)}</span>}
                {r.stop_reason === "check_failed" && (
                  <span className="font-medium text-amber-700">
                    Answer does not match the records: check it
                  </span>
                )}
              </div>
              {r.summary && (
                <p className="mt-1 line-clamp-2 text-sm text-slate-700">
                  {r.summary.replaceAll("**", "")}
                </p>
              )}
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
