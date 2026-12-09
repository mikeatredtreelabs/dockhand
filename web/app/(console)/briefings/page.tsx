"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, ErrorNote } from "@/components/Card";
import { post } from "@/lib/api";
import { when } from "@/lib/format";
import type { BriefingRequest, Briefings } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// The saved operations briefings, newest first. An admin or supervisor can ask for a new
// one; the click only records the request, and the worker writes it (decision 0021).
export default function BriefingsPage() {
  const { data, error, reload } = usePolling<Briefings>("/api/console/briefings", 5000);
  const [asking, setAsking] = useState(false);
  const [askError, setAskError] = useState<string | null>(null);

  async function ask() {
    setAsking(true);
    setAskError(null);
    try {
      await post<BriefingRequest>("/api/console/briefings/request");
      await reload();
    } catch (e) {
      setAskError(e instanceof Error ? e.message : "Could not ask for a briefing.");
    } finally {
      setAsking(false);
    }
  }

  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;
  const latest = data.latest_request;
  const writing = latest !== null && latest.result === null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Operations briefings</h1>
        {data.can_request && (
          <button
            onClick={ask}
            disabled={asking || writing}
            className="ml-auto rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {writing ? "Writing…" : "Write today's briefing"}
          </button>
        )}
      </div>
      <ErrorNote message={askError} />
      {latest && (
        <p className="text-sm text-slate-600">
          {writing
            ? `Asked by ${latest.requested_by} ${when(latest.requested_at)}. The worker is writing it; this takes about a minute.`
            : `Last asked by ${latest.requested_by} ${when(latest.requested_at)}: ${latest.result}`}
        </p>
      )}

      <Card>
        {data.briefings.length === 0 ? (
          <p className="text-sm text-slate-500">No briefings since the warehouse was last reset.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {data.briefings.map((b) => (
              <li key={b.briefing_number} className="flex flex-wrap items-baseline gap-3 py-2 text-sm">
                <Link href={`/briefings/${b.briefing_number}`} className="font-mono underline">
                  {b.briefing_number}
                </Link>
                <span className="text-slate-500">{when(b.written_at)}</span>
                <span className="min-w-0 flex-1 truncate">{b.headline}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
