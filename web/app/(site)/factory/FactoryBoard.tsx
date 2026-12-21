"use client";

import { useEffect, useState } from "react";
import { usePolling } from "@/lib/usePolling";
import type { FactoryAgentRun, FactoryCard, FactorySnapshot, FactoryState } from "@/lib/types";

// The software factory at work (decision 0040), read from GitHub through GET /api/factory.
// The server rebuilds its picture at most once a minute; this page asks every 30 seconds.

function ago(iso: string | null, now: number): string {
  if (!iso) return "";
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h ${minutes % 60}m`;
  return `${Math.floor(hours / 24)} days`;
}

const STATE_STYLE: Record<FactoryState, string> = {
  running: "bg-sky-100 text-sky-900",
  passed: "bg-emerald-100 text-emerald-900",
  failed: "bg-rose-100 text-rose-900",
  cancelled: "bg-slate-200 text-slate-700",
};

const STATE_MARK: Record<FactoryState, string> = {
  running: "…",
  passed: "✓",
  failed: "✗",
  cancelled: "–",
};

function StateChip({ name, state, url }: { name: string; state: FactoryState; url?: string }) {
  const chip = (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${STATE_STYLE[state]}`}>
      <span aria-hidden>{STATE_MARK[state]}</span>
      {name}
      <span className="sr-only">: {state}</span>
    </span>
  );
  return url ? (
    <a href={url} target="_blank" rel="noreferrer" className="hover:opacity-80">
      {chip}
    </a>
  ) : (
    chip
  );
}

function Dot({ running }: { running: boolean }) {
  return (
    <span className="relative flex h-2.5 w-2.5">
      {running && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-75" />}
      <span className={`relative inline-flex h-2.5 w-2.5 rounded-full ${running ? "bg-sky-500" : "bg-slate-300"}`} />
    </span>
  );
}

function RunLine({ run, now }: { run: FactoryAgentRun; now: number }) {
  return (
    <a href={run.url} target="_blank" rel="noreferrer" className="block rounded-md bg-sky-50 p-2 text-sm hover:bg-sky-100">
      <span className="font-medium">{run.target ?? "main"}</span>
      <span className="text-slate-500"> · {ago(run.started_at, now)}</span>
      {run.step && <span className="mt-0.5 block text-slate-700">{run.step}</span>}
    </a>
  );
}

function Agents({ snapshot, now }: { snapshot: FactorySnapshot; now: number }) {
  return (
    <ol className="grid gap-3 md:grid-cols-5">
      {snapshot.agents.map((agent, i) => (
        <li key={agent.key} className="relative flex flex-col rounded-lg border border-slate-200 bg-white p-4">
          {i > 0 && (
            <span aria-hidden className="absolute -left-3 top-6 hidden text-slate-300 md:block">
              →
            </span>
          )}
          <div className="flex items-center gap-2">
            <Dot running={agent.running.length > 0} />
            <h3 className="font-semibold">{agent.name}</h3>
          </div>
          <p className="mt-1 text-xs text-slate-500">{agent.does}</p>
          <div className="mt-3 space-y-2">
            {agent.running.map((run) => (
              <RunLine key={run.url} run={run} now={now} />
            ))}
            {agent.running.length === 0 && (
              <p className="text-sm text-slate-500">
                Idle
                {agent.last && (
                  <>
                    {" · last "}
                    <a href={agent.last.url} target="_blank" rel="noreferrer" className="underline">
                      {agent.last.target ?? "run"}
                    </a>{" "}
                    <span className={agent.last.state === "failed" ? "text-rose-700" : ""}>
                      {agent.last.state}
                    </span>
                    {", "}
                    {ago(agent.last.finished_at, now)} ago
                  </>
                )}
              </p>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}

function BoardCard({ card, compact }: { card: FactoryCard; compact: boolean }) {
  // Finished work shows only what it is and that its checks passed
  if (compact) {
    return (
      <li className="rounded-md border border-slate-200 bg-white p-2 text-xs shadow-sm">
        <a href={card.pr_url ?? card.url} target="_blank" rel="noreferrer" className="font-medium hover:underline">
          #{card.pr_number ?? card.number} {card.title}
        </a>
        <span className="mt-1 block text-slate-500">
          {card.checks.map((check) => `${STATE_MARK[check.state]} ${check.name}`).join("  ")}
        </span>
      </li>
    );
  }
  return (
    <li className="rounded-md border border-slate-200 bg-white p-3 text-sm shadow-sm">
      <div className="flex items-start justify-between gap-2">
        <a href={card.url} target="_blank" rel="noreferrer" className="font-medium hover:underline">
          #{card.number} {card.title}
        </a>
      </div>
      <p className="mt-1 text-xs text-slate-500">
        {card.source === "spec" ? "From a spec issue" : "Built in a Claude Code session"}
        {card.kind === "spec" && card.pr_number && card.pr_url && (
          <>
            {" · "}
            <a href={card.pr_url} target="_blank" rel="noreferrer" className="underline">
              pull request #{card.pr_number}
            </a>
          </>
        )}
      </p>
      {card.flags.map((flag) => (
        <p key={flag} className="mt-2 rounded bg-amber-50 px-2 py-1 text-xs text-amber-900">
          {flag}
        </p>
      ))}
      {card.checks.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {card.checks.map((check) => (
            <StateChip key={check.name} name={check.name} state={check.state} url={check.url} />
          ))}
        </div>
      )}
      {card.evals && card.evals.length > 0 && (
        <ul className="mt-2 grid grid-cols-2 gap-x-2 text-xs text-slate-600">
          {card.evals.map((score) => (
            <li key={score.agent} className={score.ok ? "" : "font-semibold text-rose-700"}>
              {score.agent.replaceAll("_", " ")} {score.passed}/{score.total}
            </li>
          ))}
        </ul>
      )}
      {card.evals_note && <p className="mt-2 text-xs text-slate-500">{card.evals_note}</p>}
      {card.progress && <p className="mt-2 text-xs italic text-slate-600">“{card.progress}”</p>}
      {card.review && (
        <details className="mt-2 text-xs text-slate-600">
          <summary className="cursor-pointer text-slate-500">AI review</summary>
          <p className="mt-1">{card.review}</p>
          {card.review_url && (
            <a href={card.review_url} target="_blank" rel="noreferrer" className="underline">
              Read it on GitHub
            </a>
          )}
        </details>
      )}
    </li>
  );
}

function Board({ snapshot }: { snapshot: FactorySnapshot }) {
  return (
    <div className="overflow-x-auto pb-2">
      <div className="grid min-w-[1080px] grid-cols-6 items-start gap-3">
        {snapshot.columns.map((column) => {
          const cards = snapshot.cards.filter((card) => card.column === column.key);
          return (
            <section key={column.key} className="flex flex-col rounded-lg bg-slate-100 p-2">
              <header className="px-1 pb-2">
                <h3 className="flex items-center justify-between text-sm font-semibold">
                  {column.name}
                  <span className="rounded-full bg-white px-2 text-xs text-slate-500">{cards.length}</span>
                </h3>
                <p className="mt-0.5 text-xs text-slate-500">{column.meaning}</p>
              </header>
              <ul className="space-y-2">
                {cards.map((card) => (
                  <BoardCard key={card.key} card={card} compact={column.key === "done"} />
                ))}
              </ul>
              {cards.length === 0 && <p className="px-1 pb-1 text-xs text-slate-400">Nothing here right now.</p>}
            </section>
          );
        })}
      </div>
    </div>
  );
}

function Totals({ snapshot }: { snapshot: FactorySnapshot }) {
  const t = snapshot.totals;
  const tiles: [string, string][] = [
    ["Pull requests merged", `${t.merged}`],
    [
      "Median time to merge",
      t.median_hours_to_merge === null ? "–" : `${t.median_hours_to_merge} hours`,
    ],
    ["Specs built by the factory", `${t.specs_built}${t.builds_failed ? ` (${t.builds_failed} failed)` : ""}`],
    ["CI runs passed", `${t.ci_passed} of ${t.ci_runs}`],
    ["Eval gate runs passed", `${t.eval_passed} of ${t.eval_runs}`],
    ["AI reviews posted", `${t.reviews}`],
  ];
  return (
    <dl className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
      {tiles.map(([label, value]) => (
        <div key={label} className="rounded-lg border border-slate-200 bg-white p-4">
          <dt className="text-xs text-slate-500">{label}</dt>
          <dd className="mt-1 text-xl font-semibold">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function FactoryBoard() {
  const { data, error } = usePolling<FactorySnapshot>("/api/factory", 30000);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  if (!data) {
    return <p className="text-sm text-slate-500">{error ?? "Reading the factory from GitHub…"}</p>;
  }

  return (
    <div className="space-y-10">
      <p className="text-sm text-slate-500">
        Live from{" "}
        <a href={data.repo_url} target="_blank" rel="noreferrer" className="underline">
          {data.repo}
        </a>{" "}
        on GitHub · updated {ago(data.fetched_at, now)} ago
        {data.stale && (
          <span className="ml-2 rounded bg-amber-100 px-2 py-0.5 text-amber-900">
            GitHub didn&apos;t answer; showing the last picture
          </span>
        )}
      </p>

      <div>
        <h2 className="text-xl font-semibold tracking-tight">Agents at work</h2>
        <p className="mt-1 mb-4 text-sm text-slate-600">
          Each agent and check in the order work reaches it, and the step it&apos;s on right now.
        </p>
        <Agents snapshot={data} now={now} />
      </div>

      <div>
        <h2 className="text-xl font-semibold tracking-tight">The board</h2>
        <p className="mt-1 mb-4 text-sm text-slate-600">
          Every spec and pull request, placed by its labels and checks. Nothing merges until CI
          and the eval gate pass and the owner merges it.
        </p>
        <Board snapshot={data} />
      </div>

      <div>
        <h2 className="text-xl font-semibold tracking-tight">The last {data.totals.days} days</h2>
        <div className="mt-4">
          <Totals snapshot={data} />
        </div>
      </div>
    </div>
  );
}
