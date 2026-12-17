"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Card, ErrorNote } from "@/components/Card";
import { api } from "@/lib/api";
import { when, words } from "@/lib/format";
import type { Instructions, RunEvent, RunTrace } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// One run's audit trail: every step the harness recorded, in order (component 8), with the
// model and the exact instructions version it ran on.
export default function RunTracePage() {
  const { id } = useParams<{ id: string }>();
  const { data, error } = usePolling<RunTrace>(`/api/console/runs/${id}`);
  const [instructions, setInstructions] = useState<Instructions | null>(null);
  const [instructionsError, setInstructionsError] = useState<string | null>(null);

  async function showInstructions(version: string) {
    try {
      setInstructions(await api<Instructions>(`/api/console/instructions/${version}`));
    } catch (e) {
      setInstructionsError(e instanceof Error ? e.message : "Could not load them.");
    }
  }

  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;
  const cost = data.parts.reduce((sum, p) => sum + p.cost_usd, 0);

  return (
    <div className="space-y-4">
      <Link href="/runs" className="text-sm text-slate-600 underline">
        ← All runs
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="font-mono text-lg font-semibold">{data.run_id}</h1>
        <span>{words(data.agent)}</span>
        {data.subject && <SubjectLink subject={data.subject} />}
        {data.brand_id && <span className="text-slate-500">{data.brand_id}</span>}
      </div>

      <Card title="What it ran on">
        <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[max-content_1fr]">
          <dt className="text-slate-500">Model</dt>
          <dd>{data.model}</dd>
          <dt className="text-slate-500">Instructions version</dt>
          <dd className="font-mono text-xs">
            {data.instructions_version}{" "}
            {data.instructions_version && !instructions && (
              <button
                onClick={() => showInstructions(data.instructions_version!)}
                className="ml-2 font-sans text-sm underline"
              >
                Show the text
              </button>
            )}
          </dd>
          <dt className="text-slate-500">Policy version</dt>
          <dd className="font-mono text-xs">{data.policy_version}</dd>
          <dt className="text-slate-500">Total cost</dt>
          <dd>
            ${cost.toFixed(4)} over {data.parts.length} part{data.parts.length === 1 ? "" : "s"}
          </dd>
        </dl>
        <ErrorNote message={instructionsError} />
        {instructions && (
          <pre className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-xs">
            {instructions.instructions}
          </pre>
        )}
      </Card>

      <Card title={`Every step (${data.events.length})`}>
        <ol className="space-y-2">
          {data.events.map((e) => (
            <EventRow key={e.seq} event={e} />
          ))}
        </ol>
      </Card>
    </div>
  );
}

function SubjectLink({ subject }: { subject: string }) {
  if (subject.startsWith("EXC-"))
    return (
      <Link href={`/exceptions/${subject}`} className="font-mono text-sm underline">
        {subject}
      </Link>
    );
  return <span className="font-mono text-sm text-slate-600">{subject}</span>;
}

const KIND_STYLE: Record<string, string> = {
  run_started: "border-slate-400",
  model_call: "border-sky-400",
  tool_requested: "border-indigo-400",
  permission_decision: "border-amber-400",
  tool_result: "border-emerald-400",
  approval_requested: "border-amber-500",
  run_paused: "border-amber-500",
  run_resumed: "border-sky-500",
  run_ended: "border-slate-700",
};

// One line saying what happened, with the full recorded data a click away. Everything is
// shown as text, never as HTML: tool results can hold words a brand or the model wrote.
function EventRow({ event }: { event: RunEvent }) {
  const [open, setOpen] = useState(false);
  const d = event.data;
  return (
    <li className={`border-l-4 pl-3 ${KIND_STYLE[event.kind] ?? "border-slate-200"}`}>
      <button onClick={() => setOpen(!open)} className="w-full text-left text-sm">
        <span className="mr-2 font-mono text-xs text-slate-400">#{event.seq}</span>
        <span className="font-medium">{words(event.kind)}</span>
        <span className="ml-2 text-slate-600">{summary(event.kind, d)}</span>
        <span className="ml-2 text-xs text-slate-400">{when(event.at)}</span>
      </button>
      {open && (
        <pre className="mt-1 max-h-80 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs">
          {JSON.stringify(d, null, 2)}
        </pre>
      )}
    </li>
  );
}

function summary(kind: string, d: Record<string, unknown>): string {
  const s = (v: unknown) => (v === null || v === undefined ? "" : String(v));
  switch (kind) {
    case "model_call":
      return `turn ${s(d.turn)} · ${s(d.input_tokens)} in / ${s(d.output_tokens)} out · $${Number(
        d.cost_usd ?? 0,
      ).toFixed(4)}`;
    case "tool_requested":
      return `${s(d.tool)} ${JSON.stringify(d.input ?? {})}`;
    case "permission_decision":
      return `${s(d.tool)} → ${s(d.outcome)} (${s(d.rule)})`;
    case "tool_result":
      return `${s(d.tool)}${d.is_error ? " · error" : ""}${d.ran === false ? " · not run" : ""} · ${s(
        d.duration_ms,
      )} ms`;
    case "tool_retry":
      return `${s(d.tool)} attempt ${s(d.attempt)} (${s(d.error_kind)})`;
    case "approval_requested":
      return `${s(d.approval_number)} · ${s(d.tool)}`;
    case "run_paused":
      return `waiting on ${s(d.approval_number)}`;
    case "run_resumed":
      return `part ${s(d.part)} · ${s(d.reason)}${d.decided_by ? ` by ${s(d.decided_by)}` : ""}`;
    case "run_ended":
      return `${s(d.status)} · ${words(s(d.stop_reason))} · ${s(d.turns)} turns · $${Number(
        d.cost_usd ?? 0,
      ).toFixed(4)}`;
    case "knowledge_retrieved":
      return Array.isArray(d.sources) ? `${d.sources.length} passages` : "";
    case "harness_note":
      return s(d.why);
    case "answer_checked":
      return d.passed
        ? "matches the records"
        : `does not match the records: ${Array.isArray(d.problems) ? d.problems.join("; ") : ""}`;
    default:
      return "";
  }
}
