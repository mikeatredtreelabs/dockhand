"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { AnswerText } from "@/components/AnswerText";
import { Badge } from "@/components/Badge";
import { Card, ErrorNote } from "@/components/Card";
import { ApiError, post } from "@/lib/api";
import { money, when, words } from "@/lib/format";
import type { ApprovalDetail, ApprovalRow, ReplyReview } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// One held action: what the agent asked to do, why it was held, what it looked up first,
// and the buttons to approve or reject it. After a decision the page checks every few
// seconds until the worker has carried it out.
export default function ApprovalPage() {
  const { number } = useParams<{ number: string }>();
  const { data, error, reload } = usePolling<ApprovalDetail>(
    `/api/console/approvals/${number}`,
    3000,
  );
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function decide(decision: "approved" | "rejected") {
    setBusy(true);
    setProblem(null);
    try {
      await post<ApprovalRow>(`/api/console/approvals/${number}/decision`, { decision, note });
      await reload();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Could not record the decision.");
    }
    setBusy(false);
  }

  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;
  const a = data.approval;

  return (
    <div className="space-y-4">
      <Link href="/approvals" className="text-sm text-slate-600 underline">
        ← All approvals
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="font-mono text-lg font-semibold">{a.approval_number}</h1>
        <span className="font-medium">{words(a.tool)}</span>
        {a.value_cents !== null && <span>{money(a.value_cents)}</span>}
        <Badge value={a.progress} />
      </div>
      <p className="text-sm text-slate-600">
        The {a.agent} agent asked on {when(a.requested_at)}, working{" "}
        <Link href={`/exceptions/${a.subject}`} className="font-mono underline">
          {a.subject}
        </Link>{" "}
        for {a.brand_id}.
        {a.run_id && (
          <>
            {" "}
            <Link href={`/runs/${a.run_id}`} className="underline">
              See every step of its run
            </Link>
            .
          </>
        )}
      </p>

      {data.warnings.length > 0 && (
        <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          <p className="font-medium">Check before deciding: personal data</p>
          <ul className="mt-1 list-disc pl-5">
            {data.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {a.tool === "send_reply" && (
        <ReplyChecks problems={data.number_problems} review={data.review} />
      )}

      <div className="grid gap-4 md:grid-cols-2">
        <Card title="What the agent asked to do">
          <pre className="overflow-x-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-xs">
            {JSON.stringify(data.tool_input, null, 2)}
          </pre>
        </Card>
        <Card title="Why it needs a person">
          <p className="text-sm">{a.reason}</p>
          <p className="mt-2 text-xs text-slate-500">Rule: {data.rule}</p>
        </Card>
      </div>

      {a.progress === "pending" &&
        (a.can_decide ? (
          <Card title="Your decision">
            <textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={500}
              placeholder="Note (optional): why"
              className="mb-3 w-full rounded-md border border-slate-300 p-2 text-sm"
              rows={2}
            />
            <div className="flex gap-3">
              <button
                disabled={busy}
                onClick={() => decide("approved")}
                className="flex-1 rounded-md bg-emerald-700 px-4 py-3 text-sm font-medium text-white disabled:opacity-50"
              >
                Approve
              </button>
              <button
                disabled={busy}
                onClick={() => decide("rejected")}
                className="flex-1 rounded-md bg-rose-700 px-4 py-3 text-sm font-medium text-white disabled:opacity-50"
              >
                Reject
              </button>
            </div>
            <ErrorNote message={problem} />
          </Card>
        ) : (
          <p className="rounded-md bg-slate-100 p-3 text-sm text-slate-700">
            Your role cannot decide this request.
          </p>
        ))}

      {a.decision && (
        <Card title="Decision">
          <p className="text-sm">
            <Badge value={a.decision} /> by {a.decided_by} on {when(a.decided_at)}
            {a.note && <> · “{a.note}”</>}
          </p>
          {a.outcome && (
            <pre className="mt-3 overflow-x-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-xs">
              {a.outcome}
            </pre>
          )}
          {a.progress === "carrying_out" && (
            <p className="mt-3 text-sm text-sky-800">
              The worker is carrying this out and the agent is finishing its run…
            </p>
          )}
        </Card>
      )}

      {data.answer_after && (
        <Card title="The agent's answer after your decision">
          <AnswerText text={data.answer_after} />
        </Card>
      )}

      <Card title="What the agent looked up first">
        {data.evidence.length === 0 && <p className="text-sm text-slate-500">Nothing.</p>}
        <ul className="space-y-3">
          {data.evidence.map((ev, i) => (
            <li key={i}>
              <p className="text-sm font-medium">
                {ev.tool}{" "}
                <span className="font-mono text-xs font-normal text-slate-500">
                  {JSON.stringify(ev.input)}
                </span>
              </p>
              <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs">
                {ev.output}
              </pre>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

// The two checks on a drafted reply (decision 0039). Both only advise: the person decides.
function ReplyChecks({ problems, review }: { problems: string[]; review: ReplyReview | null }) {
  const flagged = problems.length > 0 || review?.verdict === "check";
  return (
    <Card title="Checks on this reply">
      <p className="text-xs text-slate-500">
        Advice only: you decide. Numbers are checked by code against what the agent looked
        up; a second AI model reads the draft for anything else.
      </p>
      <p className={`mt-2 text-sm font-medium ${flagged ? "text-amber-800" : "text-emerald-800"}`}>
        {flagged ? "Worth a closer look" : "No problems found"}
      </p>
      <ul className="mt-1 list-disc pl-5 text-sm">
        {problems.map((p) => (
          <li key={`n-${p}`}>{p}</li>
        ))}
        {review?.problems.map((p) => (
          <li key={`r-${p}`}>{p}</li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-slate-500">
        {review === null && "The reply checker did not run on this draft."}
        {review?.verdict === "no_verdict" && "The reply checker could not finish."}
        {review && (
          <>
            {" "}
            <Link href={`/runs/${review.run_id}`} className="underline">
              See the checker&apos;s run
            </Link>
            .
          </>
        )}
      </p>
    </Card>
  );
}
