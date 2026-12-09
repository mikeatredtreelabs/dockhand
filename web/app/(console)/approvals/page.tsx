"use client";

import Link from "next/link";
import { Badge } from "@/components/Badge";
import { ErrorNote } from "@/components/Card";
import { money, when, words } from "@/lib/format";
import type { ApprovalRow } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// Every action an agent asked a person to approve: waiting ones first.
export default function Approvals() {
  const { data, error } = usePolling<ApprovalRow[]>("/api/console/approvals", 10000);
  const waiting = (data ?? []).filter((a) => a.progress === "pending");
  const decided = (data ?? []).filter((a) => a.progress !== "pending");

  return (
    <div className="space-y-6">
      <ErrorNote message={error} />
      <List title={`Waiting for a decision (${waiting.length})`} rows={waiting} />
      <List title="Decided" rows={decided} />
    </div>
  );
}

function List({ title, rows }: { title: string; rows: ApprovalRow[] }) {
  return (
    <section className="space-y-2">
      <h1 className="text-lg font-semibold">{title}</h1>
      {rows.length === 0 && <p className="text-sm text-slate-500">None.</p>}
      <ul className="divide-y divide-slate-200 overflow-hidden rounded-lg border border-slate-200 bg-white">
        {rows.map((a) => (
          <li key={a.approval_number}>
            <Link href={`/approvals/${a.approval_number}`} className="block px-4 py-3 hover:bg-slate-50">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="font-mono text-sm">{a.approval_number}</span>
                <span className="text-sm font-medium">{words(a.tool)}</span>
                {a.value_cents !== null && <span className="text-sm">{money(a.value_cents)}</span>}
                <span className="text-sm text-slate-500">
                  {a.brand_id} · {a.agent} agent · {a.subject}
                </span>
                <span className="ml-auto">
                  <Badge value={a.decision && a.progress === "done" ? a.decision : a.progress} />
                </span>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                Asked {when(a.requested_at)}
                {a.decided_by && ` · ${a.decision} by ${a.decided_by}`}
                {a.progress === "pending" && !a.can_decide && " · your role cannot decide this"}
              </p>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
