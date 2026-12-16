"use client";

import { type FormEvent, useState } from "react";
import { Card, ErrorNote } from "@/components/Card";
import { ApiError, post } from "@/lib/api";
import { when } from "@/lib/format";
import type { AccessToken, Connection, MadeToken, OwnTokens } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// Your own access tokens for Dockhand's MCP server (decision 0031), on the console's and
// the portal's Tokens pages. A token lets an AI assistant such as Claude Code ask Dockhand
// questions as you: same role, same 3PL, same brand, read only. Making one asks for your
// password again; the token is shown once, and Dockhand keeps only its fingerprint. Below
// them, the assistants you connected by signing in and clicking Allow (OAuth).
export function TokensPanel() {
  const own = usePolling<OwnTokens>("/api/tokens", 30000);
  const [made, setMade] = useState<MadeToken | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function revoke(token: AccessToken) {
    if (!confirm(`Revoke "${token.label}"? Anything using it stops working at once.`)) return;
    setError(null);
    try {
      await post(`/api/tokens/${token.token_number}/revoke`);
      await own.reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
    }
  }

  async function disconnect(connection: Connection) {
    if (!confirm(`Disconnect ${connection.client_name}? It stops reading Dockhand at once.`)) return;
    setError(null);
    try {
      await post(`/api/connections/${connection.grant_number}/revoke`);
      await own.reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
    }
  }

  if (own.error) return <ErrorNote message={own.error} />;
  if (!own.data) return <p className="text-sm text-slate-500">Loading…</p>;
  const data = own.data;

  return (
    <div className="space-y-4">
      <ErrorNote message={error} />
      {made && <OneTimeToken made={made} mcpUrl={data.mcp_url} onDone={() => setMade(null)} />}

      <Card title="Your tokens">
        <p className="mb-3 text-sm text-slate-600">
          A token lets an AI assistant, such as Claude Code, look things up in Dockhand as you.
          It can only read, and only what you can see. Each token makes at most{" "}
          {limitText(data.call_limits)}. Revoke a token you no longer use.
        </p>
        <TokenTable tokens={data.tokens} onRevoke={revoke} />
      </Card>

      <Card title="Connected apps">
        <p className="mb-3 text-sm text-slate-600">
          Apps you connected by signing in and clicking Allow, for example Claude with this
          address: <span className="font-mono">{data.mcp_url}</span>. They read as you, within
          the same limits. Disconnect one you no longer use.
        </p>
        <ConnectionTable connections={data.connections} onRevoke={disconnect} />
      </Card>

      <MakeToken
        defaultDays={data.default_days}
        maxDays={data.max_days}
        onMade={async (result) => {
          setMade(result);
          await own.reload();
        }}
      />
    </div>
  );
}

function limitText(limits: [number, number][]): string {
  const unit = (seconds: number) =>
    seconds === 60 ? "a minute" : seconds === 86400 ? "a day" : `per ${seconds} seconds`;
  return limits.map(([seconds, most]) => `${most} calls ${unit(seconds)}`).join(" and ");
}

export function tokenState(token: AccessToken): string {
  if (token.revoked_at) return `Revoked ${when(token.revoked_at)}`;
  if (new Date(token.expires_at) <= new Date()) return `Expired ${when(token.expires_at)}`;
  return `Working until ${when(token.expires_at)}`;
}

export function isWorking(token: AccessToken): boolean {
  return !token.revoked_at && new Date(token.expires_at) > new Date();
}

export function TokenTable({
  tokens,
  onRevoke,
  showOwner = false,
}: {
  tokens: AccessToken[];
  onRevoke: (token: AccessToken) => void;
  showOwner?: boolean;
}) {
  if (!tokens.length) return <p className="text-sm text-slate-500">No tokens yet.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr>
            {showOwner && <th className="py-2 pr-3">Person</th>}
            <th className="py-2 pr-3">Label</th>
            <th className="py-2 pr-3">Made</th>
            <th className="py-2 pr-3">Last used</th>
            <th className="py-2 pr-3">State</th>
            <th className="py-2" />
          </tr>
        </thead>
        <tbody>
          {tokens.map((token) => (
            <tr
              key={token.token_number}
              className={`border-t border-slate-100 align-top ${isWorking(token) ? "" : "text-slate-400"}`}
            >
              {showOwner && (
                <td className="py-2 pr-3">
                  <span className="font-medium">{token.name}</span>
                  <span className="block text-xs text-slate-500">{token.email}</span>
                </td>
              )}
              <td className="py-2 pr-3">
                {token.label}
                <span className="block text-xs text-slate-500">{token.token_number}</span>
              </td>
              <td className="py-2 pr-3 text-xs">{when(token.created_at)}</td>
              <td className="py-2 pr-3 text-xs">{when(token.last_used_at) || "Never"}</td>
              <td className="py-2 pr-3 text-xs">{tokenState(token)}</td>
              <td className="py-2 text-right">
                {isWorking(token) && (
                  <button
                    onClick={() => onRevoke(token)}
                    className="rounded-md border border-slate-300 px-2 py-1 text-xs hover:bg-slate-100"
                  >
                    Revoke
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function MakeToken({
  defaultDays,
  maxDays,
  onMade,
}: {
  defaultDays: number;
  maxDays: number;
  onMade: (made: MadeToken) => Promise<void>;
}) {
  const [label, setLabel] = useState("");
  const [days, setDays] = useState(defaultDays);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const input = "mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm";

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      const made = await post<MadeToken>("/api/tokens", { label, days, password });
      setLabel("");
      setPassword("");
      await onMade(made);
    } catch (e) {
      setPassword("");
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
    }
  }

  return (
    <Card title="Make a token">
      <ErrorNote message={error} />
      <form onSubmit={submit} className="mt-2 grid gap-3 sm:grid-cols-[2fr_1fr_2fr_auto] sm:items-end">
        <label className="block text-sm">
          <span className="text-slate-700">Label (what will use it)</span>
          <input
            required
            maxLength={100}
            placeholder="Claude Code on my laptop"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            className={input}
          />
        </label>
        <label className="block text-sm">
          <span className="text-slate-700">Lasts (days)</span>
          <input
            type="number"
            required
            min={1}
            max={maxDays}
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className={input}
          />
        </label>
        <label className="block text-sm">
          <span className="text-slate-700">Your password, to confirm</span>
          <input
            type="password"
            required
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={input}
          />
        </label>
        <button type="submit" className="rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white">
          Make token
        </button>
      </form>
    </Card>
  );
}

// The token is shown here once. Dockhand keeps only its fingerprint, so it cannot be shown
// again; make another if it is lost, and revoke the lost one.
function OneTimeToken({ made, mcpUrl, onDone }: { made: MadeToken; mcpUrl: string; onDone: () => void }) {
  const command = `claude mcp add --transport http dockhand ${mcpUrl} --header "Authorization: Bearer ${made.secret}"`;
  const copy = (text: string) => navigator.clipboard?.writeText(text);
  const button = "rounded-md border border-slate-300 bg-white px-2 py-1 text-xs";
  return (
    <section className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm">
      <p className="font-medium">Your new token: {made.token.label}</p>
      <p className="mt-1 text-slate-700">
        Copy it now. It is shown only this once. Keep it like a password: anyone who has it can
        read what you can until it expires on {when(made.token.expires_at)} or you revoke it.
      </p>
      <p className="mt-2 flex flex-wrap items-center gap-2">
        <code className="break-all rounded bg-white px-2 py-1 font-mono">{made.secret}</code>
        <button onClick={() => copy(made.secret)} className={button}>
          Copy token
        </button>
      </p>
      <p className="mt-3 text-slate-700">To connect Claude Code, run this in a terminal:</p>
      <p className="mt-1 flex flex-wrap items-center gap-2">
        <code className="break-all rounded bg-white px-2 py-1 font-mono text-xs">{command}</code>
        <button onClick={() => copy(command)} className={button}>
          Copy command
        </button>
      </p>
      <button onClick={onDone} className="mt-3 rounded-md bg-slate-900 px-2 py-1 text-xs text-white">
        Done, I have copied it
      </button>
    </section>
  );
}

export function connectionState(connection: Connection): string {
  if (connection.revoked_at) return `Disconnected ${when(connection.revoked_at)}`;
  return "Connected";
}

export function ConnectionTable({
  connections,
  onRevoke,
  showOwner = false,
}: {
  connections: Connection[];
  onRevoke: (connection: Connection) => void;
  showOwner?: boolean;
}) {
  if (!connections.length) return <p className="text-sm text-slate-500">No connected apps.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr>
            {showOwner && <th className="py-2 pr-3">Person</th>}
            <th className="py-2 pr-3">App</th>
            <th className="py-2 pr-3">Connected</th>
            <th className="py-2 pr-3">Last used</th>
            <th className="py-2 pr-3">State</th>
            <th className="py-2" />
          </tr>
        </thead>
        <tbody>
          {connections.map((c) => (
            <tr
              key={c.grant_number}
              className={`border-t border-slate-100 align-top ${c.revoked_at ? "text-slate-400" : ""}`}
            >
              {showOwner && (
                <td className="py-2 pr-3">
                  <span className="font-medium">{c.name}</span>
                  <span className="block text-xs text-slate-500">{c.email}</span>
                </td>
              )}
              <td className="py-2 pr-3">
                {c.client_name}
                <span className="block text-xs text-slate-500">{c.grant_number}</span>
              </td>
              <td className="py-2 pr-3 text-xs">{when(c.decided_at)}</td>
              <td className="py-2 pr-3 text-xs">{when(c.last_used_at) || "Never"}</td>
              <td className="py-2 pr-3 text-xs">{connectionState(c)}</td>
              <td className="py-2 text-right">
                {!c.revoked_at && (
                  <button
                    onClick={() => onRevoke(c)}
                    className="rounded-md border border-slate-300 px-2 py-1 text-xs hover:bg-slate-100"
                  >
                    Disconnect
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
