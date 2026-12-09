"use client";

import { type FormEvent, useState } from "react";
import { ErrorNote } from "@/components/Card";
import { post } from "@/lib/api";
import { when } from "@/lib/format";
import type { PortalQuestion, PortalQuestions, QuestionStatus } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

const MAX_CHARS = 1000;

// What each status means to the brand (api/portal.py works them out)
const STATUS: Record<QuestionStatus, { label: string; note: string; color: string }> = {
  waiting: {
    label: "Received",
    note: "An agent will look at it shortly.",
    color: "bg-slate-200 text-slate-700",
  },
  being_answered: {
    label: "Being answered",
    note: "An answer is drafted and is being checked by the warehouse team before it is sent.",
    color: "bg-sky-100 text-sky-900",
  },
  with_team: {
    label: "With the team",
    note: "Passed to the warehouse team, who will follow up with you.",
    color: "bg-amber-100 text-amber-900",
  },
  answered: { label: "Answered", note: "", color: "bg-emerald-100 text-emerald-900" },
};

// Ask the 3PL a question and see the answers. An AI agent drafts each answer, and a person
// at the warehouse approves it before it appears here (decisions 0015 and 0022).
export default function QuestionsPage() {
  const { data, error, reload } = usePolling<PortalQuestions>("/api/portal/questions", 5000);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);

  async function ask(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setSendError(null);
    try {
      await post<PortalQuestion>("/api/portal/questions", { body: text });
      setText("");
      await reload();
    } catch (e) {
      setSendError(e instanceof Error ? e.message : "Could not send your question.");
    } finally {
      setSending(false);
    }
  }

  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;
  const tooLong = text.length > MAX_CHARS;

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Questions</h1>

      <form onSubmit={ask} className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
        <label htmlFor="question" className="text-sm font-medium text-slate-700">
          Ask about an order, your stock or an invoice
        </label>
        <textarea
          id="question"
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={3}
          disabled={!data.can_ask || sending}
          className="w-full rounded-md border border-slate-300 p-2 text-sm disabled:bg-slate-50"
          placeholder="For example: where is order ORD-000123?"
        />
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={!data.can_ask || sending || !text.trim() || tooLong}
            className="rounded-md bg-teal-800 px-3 py-1.5 text-sm text-white disabled:opacity-50"
          >
            {sending ? "Sending…" : "Send"}
          </button>
          <span className={`text-xs ${tooLong ? "text-rose-700" : "text-slate-500"}`}>
            {text.length}/{MAX_CHARS}
          </span>
          <span className="ml-auto text-xs text-slate-500">
            {data.waiting} of {data.max_waiting} waiting · {data.asked_today} of{" "}
            {data.max_per_day} today
          </span>
        </div>
        {data.why_not && <p className="text-sm text-amber-800">{data.why_not}</p>}
        <ErrorNote message={sendError} />
        <p className="text-xs text-slate-500">
          An AI agent drafts each answer and a person at the warehouse checks it before it is
          sent, so answers can take a while.
        </p>
      </form>

      {data.questions.length === 0 ? (
        <p className="text-sm text-slate-500">No questions yet.</p>
      ) : (
        <ul className="space-y-3">
          {data.questions.map((q) => (
            <QuestionCard key={q.message_number} question={q} />
          ))}
        </ul>
      )}
    </div>
  );
}

// The brand's question and the warehouse's reply, as plain text (never HTML)
function QuestionCard({ question: q }: { question: PortalQuestion }) {
  const status = STATUS[q.status];
  return (
    <li className="rounded-lg border border-slate-200 bg-white p-4 text-sm">
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <span className="font-mono">{q.message_number}</span>
        <span>{q.source === "portal" ? `Asked by ${q.asked_by ?? "you"}` : "By email"}</span>
        <span>{when(q.asked_at)}</span>
        <span className={`ml-auto rounded-full px-2 py-0.5 font-medium ${status.color}`}>
          {status.label}
        </span>
      </div>
      <p className="whitespace-pre-wrap text-slate-800">{q.body}</p>
      {q.reply ? (
        <div className="mt-3 rounded-md bg-emerald-50 p-3">
          <p className="mb-1 text-xs text-emerald-900">
            Reply from the warehouse{q.replied_at ? `, ${when(q.replied_at)}` : ""}
          </p>
          <p className="whitespace-pre-wrap text-slate-800">{q.reply}</p>
        </div>
      ) : (
        <p className="mt-2 text-xs text-slate-500">{status.note}</p>
      )}
    </li>
  );
}
