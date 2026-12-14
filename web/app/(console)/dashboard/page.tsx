"use client";

import Link from "next/link";
import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Card, ErrorNote } from "@/components/Card";
import { when, words } from "@/lib/format";
import type { Dashboard } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// One colour per exception type, from a palette that colour-blind readers can tell apart.
const TYPE_COLORS: Record<string, string> = {
  receiving_shortage: "#0072B2",
  cycle_count_discrepancy: "#E69F00",
  short_pick: "#009E73",
  damage: "#CC79A7",
  billing_dispute: "#56B4E9",
};
const BAR = "#0072B2";

// What the agents cost and how people overrule them, for one month (decision 0021). Counts
// only runs since the warehouse's last reset; the budget counts every dollar spent.
export default function DashboardPage() {
  const [month, setMonth] = useState("");
  const { data, error } = usePolling<Dashboard>(
    `/api/console/dashboard${month ? `?month=${month}` : ""}`,
    30000,
  );

  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  const types = [...new Set(data.exception_volume.map((v) => v.type))];
  const byDay = new Map<string, Record<string, number | string>>();
  for (const v of data.exception_volume) {
    const row = byDay.get(v.day) ?? { day: v.day.slice(5) };
    row[v.type] = v.count;
    byDay.set(v.day, row);
  }
  const volume = [...byDay.values()];
  const agentCosts = data.agents.map((a) => ({ agent: words(a.agent), cost: a.cost_usd }));
  const daily = data.daily_cost.map((d) => ({ day: d.day.slice(5), cost: d.cost_usd }));
  const usedPct = data.budget_usd ? (100 * data.spent_this_month_usd) / data.budget_usd : 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Dashboard</h1>
        <select
          value={data.month}
          onChange={(e) => setMonth(e.target.value)}
          className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm"
        >
          {data.months.map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>
        <span className="text-xs text-slate-500">Runs counted from {when(data.since)}</span>
      </div>

      <Card title="AI budget this month">
        {data.budget_usd === null ? (
          <p className="text-sm text-slate-500">No monthly budget is set.</p>
        ) : (
          <>
            <p className="mb-2 text-sm">
              <span className="text-2xl font-semibold">${data.spent_this_month_usd.toFixed(2)}</span>{" "}
              <span className="text-slate-500">of ${data.budget_usd.toFixed(2)}</span>
            </p>
            <div className="h-3 w-full overflow-hidden rounded-full bg-slate-100">
              <div
                className={`h-full ${usedPct >= 90 ? "bg-rose-500" : usedPct >= 70 ? "bg-amber-400" : "bg-emerald-500"}`}
                style={{ width: `${Math.min(100, usedPct)}%` }}
              />
            </div>
          </>
        )}
      </Card>

      <div className="grid gap-4 md:grid-cols-2">
        <Card title="AI cost by agent">
          {agentCosts.length === 0 ? (
            <Empty />
          ) : (
            <ResponsiveContainer width="100%" height={40 + agentCosts.length * 32}>
              <BarChart data={agentCosts} layout="vertical" margin={{ left: 24, right: 16 }}>
                <CartesianGrid horizontal={false} stroke="#e2e8f0" />
                <XAxis type="number" tickFormatter={(v) => `$${v}`} fontSize={12} />
                <YAxis type="category" dataKey="agent" width={110} fontSize={12} />
                <Tooltip formatter={(v) => `$${Number(v).toFixed(3)}`} />
                <Bar dataKey="cost" name="Cost" fill={BAR} radius={[0, 3, 3, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </Card>
        <Card title="AI cost by day">
          {daily.length === 0 ? (
            <Empty />
          ) : (
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={daily} margin={{ right: 16 }}>
                <CartesianGrid vertical={false} stroke="#e2e8f0" />
                <XAxis dataKey="day" fontSize={12} />
                <YAxis tickFormatter={(v) => `$${v}`} fontSize={12} />
                <Tooltip formatter={(v) => `$${Number(v).toFixed(3)}`} />
                <Bar dataKey="cost" name="Cost" fill={BAR} radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </Card>
      </div>

      <Card title="Exceptions raised per simulated day, since the last reset">
        {volume.length === 0 ? (
          <Empty />
        ) : (
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={volume} margin={{ right: 16 }}>
              <CartesianGrid vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey="day" fontSize={12} />
              <YAxis allowDecimals={false} fontSize={12} />
              <Tooltip />
              <Legend formatter={(value) => words(String(value))} wrapperStyle={{ fontSize: 12 }} />
              {types.map((t) => (
                <Bar key={t} dataKey={t} name={t} stackId="types" fill={TYPE_COLORS[t] ?? "#94a3b8"} />
              ))}
            </BarChart>
          </ResponsiveContainer>
        )}
      </Card>

      <Card title="Runs and overrides by agent">
        {data.agents.length === 0 ? (
          <Empty />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500">
                <tr>
                  <th className="py-1">Agent</th>
                  <th className="text-right">Runs</th>
                  <th className="text-right">Stopped</th>
                  <th className="text-right">Held for a person</th>
                  <th className="text-right">Approved</th>
                  <th className="text-right">Rejected</th>
                  <th className="text-right" title="Rejected out of decided">
                    Override rate
                  </th>
                  <th className="text-right">Cost</th>
                </tr>
              </thead>
              <tbody>
                {data.agents.map((a) => (
                  <tr key={a.agent} className="border-t border-slate-100">
                    <td className="py-1">{words(a.agent)}</td>
                    <td className="text-right">{a.runs}</td>
                    <td className="text-right">{a.stopped}</td>
                    <td className="text-right">{a.actions_held}</td>
                    <td className="text-right">{a.approved}</td>
                    <td className="text-right">{a.rejected}</td>
                    <td className="text-right">
                      {a.override_rate_pct === null ? "–" : `${a.override_rate_pct}%`}
                    </td>
                    <td className="text-right">${a.cost_usd.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-slate-500">
              Override rate: of the held actions a person decided, the share they rejected.
            </p>
          </div>
        )}
      </Card>

      <Card title="Cost by model">
        {data.models.length === 0 ? (
          <Empty />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500">
                <tr>
                  <th className="py-1">Model</th>
                  <th className="text-right">Model calls</th>
                  <th className="text-right">Tokens</th>
                  <th className="text-right">Cost</th>
                </tr>
              </thead>
              <tbody>
                {data.models.map((m) => (
                  <tr key={m.model} className="border-t border-slate-100">
                    <td className="py-1 font-mono text-xs">{m.model}</td>
                    <td className="text-right">{m.calls}</td>
                    <td className="text-right">{m.tokens.toLocaleString()}</td>
                    <td className="text-right">${m.cost_usd.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-slate-500">
              Which model answered each call. Each agent&apos;s model is chosen by the routing
              policy; calls from before routing show the name their run recorded.
            </p>
          </div>
        )}
      </Card>

      <Card title="Runs that stopped before finishing">
        {data.stopped_runs.length === 0 ? (
          <p className="text-sm text-slate-500">None.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {data.stopped_runs.map((r, i) => (
              <li key={`${r.run_id}-${i}`} className="flex flex-wrap gap-3">
                <Link href={`/runs/${r.run_id}`} className="font-mono text-xs underline">
                  {r.run_id}
                </Link>
                <span>{words(r.agent)}</span>
                <span className="font-mono text-xs">{r.subject}</span>
                <span className="text-slate-600">{words(r.stop_reason)}</span>
                <span className="text-slate-400">{when(r.ended_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

function Empty() {
  return <p className="text-sm text-slate-500">Nothing yet this month.</p>;
}
