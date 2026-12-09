"use client";

import { type FormEvent, useEffect, useState } from "react";
import { Card } from "@/components/Card";
import { ApiError, api } from "@/lib/api";
import type { AgentSettings, Dashboard } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// The four actions an admin can switch (accounts/agent_settings.py), in plain words
const ACTIONS: Record<string, { label: string; note: string }> = {
  request_recount: { label: "Request a recount", note: "Ask the floor to count a shelf again." },
  create_adjustment: {
    label: "Adjust stock",
    note: "Correct the system's count to what was counted, up to the approval limit.",
  },
  record_damage: {
    label: "Record damaged goods",
    note: "Move damaged units out of stock at the dock, up to the approval limit.",
  },
  escalate: {
    label: "Escalate to a person",
    note: "Hand a brand's refund or dispute to your team.",
  },
};

// The agents' settings: which actions run on their own, the approval limit, and the AI
// budget. The database refuses anything over the caps shown (decision 0023). New runs use
// the new numbers; a run already going keeps the ones it started with.
export function AgentSettingsCard({ onSaved }: { onSaved: () => void }) {
  const [settings, setSettings] = useState<AgentSettings | null | undefined>(undefined);
  const { data: board } = usePolling<Dashboard>("/api/console/dashboard", 60000);
  const [limit, setLimit] = useState("");
  const [monthly, setMonthly] = useState("");
  const [runUsd, setRunUsd] = useState("");
  const [runTurns, setRunTurns] = useState("");
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);

  function show(found: AgentSettings | null) {
    setSettings(found);
    if (!found) return;
    setLimit(found.approval_limit_cents === null ? "" : String(found.approval_limit_cents / 100));
    setMonthly(found.monthly_usd);
    setRunUsd(found.run_max_usd);
    setRunTurns(String(found.run_max_turns));
  }

  useEffect(() => {
    api<AgentSettings | null>("/api/admin/agent-settings")
      .then(show)
      .catch((e: Error) => setMessage({ text: e.message, ok: false }));
  }, []);

  async function save(body: object) {
    setMessage(null);
    try {
      show(
        await api<AgentSettings>("/api/admin/agent-settings", {
          method: "PATCH",
          body: JSON.stringify(body),
        }),
      );
      setMessage({ text: "Saved. New runs use these settings.", ok: true });
      onSaved();
    } catch (e) {
      setMessage({ text: e instanceof ApiError ? e.message : "Could not save.", ok: false });
    }
  }

  function saveNumbers(event: FormEvent) {
    event.preventDefault();
    // Allowed (decision 0023), but say what it means first
    const spent = board?.spent_this_month_usd ?? 0;
    const warning =
      `$${spent.toFixed(2)} is already spent this month. With a budget of ` +
      `$${Number(monthly).toFixed(2)}, new agent runs stop before calling the model until ` +
      "next month. Save anyway?";
    if (Number(monthly) < spent && !confirm(warning)) return;
    save({
      approval_limit_cents: Math.round(Number(limit) * 100),
      monthly_usd: monthly,
      run_max_usd: runUsd,
      run_max_turns: Number(runTurns),
    });
  }

  if (settings === undefined) {
    return (
      <Card title="Agent settings">
        <p className="text-sm text-slate-500">{message?.text ?? "Loading…"}</p>
      </Card>
    );
  }
  if (settings === null) {
    return (
      <Card title="Agent settings">
        <p className="text-sm text-slate-600">Agents are not set up for this 3PL yet.</p>
      </Card>
    );
  }

  const field = (
    label: string,
    cap: string,
    value: string,
    set: (v: string) => void,
    step: string,
  ) => (
    <label className="block text-sm">
      <span className="text-slate-700">{label}</span>
      <input
        type="number"
        min="0"
        step={step}
        required
        value={value}
        onChange={(e) => set(e.target.value)}
        className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
      />
      <span className="text-xs text-slate-500">{cap}</span>
    </label>
  );
  const maxLimit = (settings.max_approval_limit_cents / 100).toLocaleString("en-US");
  const spentNote = board
    ? ` Spent so far this month: $${board.spent_this_month_usd.toFixed(2)}.`
    : "";

  return (
    <Card title="Agent settings">
      <div className="space-y-5">
        {message && (
          <p className={`text-sm ${message.ok ? "text-emerald-700" : "text-rose-700"}`}>
            {message.text}
          </p>
        )}

        <div>
          <h3 className="text-sm font-medium">Actions agents take on their own</h3>
          <p className="text-xs text-slate-500">
            Off means a person approves every request for that action; it is not forbidden.
          </p>
          <ul className="mt-2 divide-y divide-slate-100">
            {Object.entries(ACTIONS).map(([tool, { label, note }]) => {
              const on = settings.actions[tool];
              return (
                <li key={tool} className="flex items-center justify-between gap-3 py-2 text-sm">
                  <span>
                    {label}
                    <span className="block text-xs text-slate-500">{note}</span>
                  </span>
                  <button
                    onClick={() => save({ actions: { [tool]: !on } })}
                    aria-pressed={on}
                    className={`shrink-0 rounded-full px-3 py-1 text-xs font-medium ${
                      on ? "bg-emerald-100 text-emerald-900" : "bg-slate-200 text-slate-700"
                    }`}
                  >
                    {on ? "On" : "Off: asks a person"}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>

        <form onSubmit={saveNumbers} className="space-y-3">
          <h3 className="text-sm font-medium">Limits</h3>
          <div className="grid gap-3 sm:grid-cols-2">
            {field(
              "Approval limit ($)",
              `Adjustments and damage records worth more wait for a person. At most $${maxLimit}.`,
              limit,
              setLimit,
              "0.01",
            )}
            {field(
              "Monthly AI budget ($)",
              `At most $${Number(settings.max_monthly_usd)}.${spentNote}`,
              monthly,
              setMonthly,
              "0.01",
            )}
            {field(
              "Most one run may cost ($)",
              `At most $${Number(settings.max_run_usd)}.`,
              runUsd,
              setRunUsd,
              "0.01",
            )}
            {field(
              "Most turns in one run",
              `At most ${settings.max_run_turns}.`,
              runTurns,
              setRunTurns,
              "1",
            )}
          </div>
          <button
            type="submit"
            className="rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white"
          >
            Save limits
          </button>
        </form>
      </div>
    </Card>
  );
}
