"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { AnswerText } from "@/components/AnswerText";
import { Card, ErrorNote } from "@/components/Card";
import { when } from "@/lib/format";
import type { Briefing } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// One briefing, with the figures it was written from: the counts are code's, the words the
// model's (decision 0018), so a reader can check one against the other.
export default function BriefingPage() {
  const { number } = useParams<{ number: string }>();
  const { data, error } = usePolling<Briefing>(`/api/console/briefings/${number}`, 60000);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  return (
    <div className="space-y-4">
      <Link href="/briefings" className="text-sm text-slate-600 underline">
        ← All briefings
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="font-mono text-lg font-semibold">{data.briefing_number}</h1>
        <span className="text-slate-500">{when(data.written_at)}</span>
        <Link href={`/runs/${data.run_id}`} className="text-sm underline">
          How it was written ({data.run_id})
        </Link>
      </div>
      <Card title="Briefing">
        <AnswerText text={data.body} />
      </Card>
      <Card title="The figures it was written from (counted by code)">
        <pre className="max-h-[32rem] overflow-auto rounded bg-slate-50 p-3 text-xs">
          {JSON.stringify(data.figures, null, 2)}
        </pre>
      </Card>
    </div>
  );
}
