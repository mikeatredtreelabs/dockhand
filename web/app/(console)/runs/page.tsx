"use client";

import Link from "next/link";
import { useState } from "react";
import { ErrorNote } from "@/components/Card";
import { when, words } from "@/lib/format";
import type { RunSummary } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

const AGENTS = [
  "supervisor",
  "receiving",
  "inventory",
  "fulfillment",
  "damage",
  "billing",
  "brand_support",
  "briefing",
];

// The newest agent runs since the warehouse's last reset. Each opens its audit trail.
export default function RunsPage() {
  const [agent, setAgent] = useState("");
  const { data, error } = usePolling<RunSummary[]>(
    `/api/console/runs${agent ? `?agent=${agent}` : ""}`,
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Agent runs</h1>
        <select
          value={agent}
          onChange={(e) => setAgent(e.target.value)}
          className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm"
        >
          <option value="">All agents</option>
          {AGENTS.map((a) => (
            <option key={a} value={a}>
              {words(a)}
            </option>
          ))}
        </select>
      </div>
      <ErrorNote message={error} />
      {!data ? (
        <p className="text-sm text-slate-500">Loading…</p>
      ) : data.length === 0 ? (
        <p className="text-sm text-slate-500">No runs since the warehouse was last reset.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500">
              <tr>
                <th className="px-3 py-2">Run</th>
                <th>Agent</th>
                <th>About</th>
                <th>How it ended</th>
                <th className="text-right">Turns</th>
                <th className="text-right">Cost</th>
                <th className="px-3">Ended</th>
              </tr>
            </thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.run_id} className="border-t border-slate-100">
                  <td className="px-3 py-2 font-mono text-xs">
                    <Link href={`/runs/${r.run_id}`} className="underline">
                      {r.run_id}
                    </Link>
                    {r.parts > 1 && <span className="text-slate-500"> ({r.parts} parts)</span>}
                  </td>
                  <td>{words(r.agent)}</td>
                  <td className="font-mono text-xs">{r.subject}</td>
                  <td>
                    {r.status} · {words(r.stop_reason)}
                  </td>
                  <td className="text-right">{r.turns}</td>
                  <td className="text-right">${r.cost_usd.toFixed(3)}</td>
                  <td className="px-3 text-slate-500">{when(r.ended_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
