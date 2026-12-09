"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { AnswerText } from "@/components/AnswerText";
import { Badge } from "@/components/Badge";
import { Card, ErrorNote } from "@/components/Card";
import { money, when, words } from "@/lib/format";
import type { ExceptionDetail } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// One exception: what the warehouse recorded, every agent run on it, its approvals, and the
// agent's latest answer (its proposed resolution).
export default function ExceptionPage() {
  const { number } = useParams<{ number: string }>();
  const { data, error } = usePolling<ExceptionDetail>(`/api/console/exceptions/${number}`);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;
  const e = data.exception;

  return (
    <div className="space-y-4">
      <Link href="/exceptions" className="text-sm text-slate-600 underline">
        ← All exceptions
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="font-mono text-lg font-semibold">{e.exception_number}</h1>
        <span>{words(e.type)}</span>
        <span className="text-slate-500">{e.brand_id}</span>
        <Badge value={e.state} />
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Card title="Proposed resolution">
          {data.answer ? (
            <AnswerText text={data.answer} />
          ) : (
            <p className="text-sm text-slate-500">No agent has worked this exception yet.</p>
          )}
        </Card>
        <Card title="What the warehouse recorded">
          <p className="mb-2 text-xs text-slate-500">
            Raised {when(e.created_at)} (simulated)
            {e.value_cents > 0 && ` · value ${money(e.value_cents)}`}
          </p>
          <pre className="overflow-x-auto rounded bg-slate-50 p-3 text-xs">
            {JSON.stringify(data.details, null, 2)}
          </pre>
        </Card>
      </div>

      {data.approvals.length > 0 && (
        <Card title="Approvals">
          <ul className="space-y-2">
            {data.approvals.map((a) => (
              <li key={a.approval_number} className="flex flex-wrap items-center gap-3 text-sm">
                <Link href={`/approvals/${a.approval_number}`} className="font-mono underline">
                  {a.approval_number}
                </Link>
                <span>{words(a.tool)}</span>
                {a.value_cents !== null && <span>{money(a.value_cents)}</span>}
                <Badge value={a.decision ?? a.progress} />
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card title="Agent runs">
        {data.runs.length === 0 ? (
          <p className="text-sm text-slate-500">None yet.</p>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-1">Run</th>
                <th>Agent</th>
                <th>How it ended</th>
                <th className="text-right">Turns</th>
                <th className="text-right">Cost</th>
              </tr>
            </thead>
            <tbody>
              {data.runs.map((r) => (
                <tr key={`${r.run_id}-${r.part}`} className="border-t border-slate-100">
                  <td className="py-1 font-mono text-xs">
                    <Link href={`/runs/${r.run_id}`} className="underline">
                      {r.run_id}
                    </Link>
                    {r.part > 1 && ` (part ${r.part})`}
                  </td>
                  <td>{r.agent}</td>
                  <td>
                    {r.status} · {words(r.stop_reason)}
                  </td>
                  <td className="text-right">{r.turns}</td>
                  <td className="text-right">${r.cost_usd.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
