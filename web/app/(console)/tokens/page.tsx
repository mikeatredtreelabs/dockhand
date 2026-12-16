"use client";

import { useState } from "react";
import { Card, ErrorNote } from "@/components/Card";
import { ConnectionTable, TokenTable, TokensPanel } from "@/components/TokensPanel";
import { ApiError, post } from "@/lib/api";
import { when } from "@/lib/format";
import type { AccessToken, Connection, McpCall, Me } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// The console's Tokens page (decision 0031): your own access tokens for the MCP server and,
// for admins, every token of the 3PL's people and the log of their assistants' calls.
export default function TokensPage() {
  const { data: me } = usePolling<Me>("/api/me", 60000);
  const isAdmin = me?.permissions.includes("manage_tenant") ?? false;
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Tokens</h1>
      <TokensPanel />
      {isAdmin && <ThreeplTokens />}
      {isAdmin && <ThreeplConnections />}
      {isAdmin && <CallLog />}
    </div>
  );
}

function ThreeplTokens() {
  const tokens = usePolling<AccessToken[]>("/api/admin/tokens", 30000);
  const [error, setError] = useState<string | null>(null);

  async function revoke(token: AccessToken) {
    if (!confirm(`Revoke ${token.name}'s token "${token.label}"? It stops working at once.`)) return;
    setError(null);
    try {
      await post(`/api/admin/tokens/${token.token_number}/revoke`);
      await tokens.reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
    }
  }

  return (
    <Card title="Everyone's tokens (admins only)">
      <p className="mb-3 text-sm text-slate-600">
        Every token of your 3PL's people, brand users included. Revoking one is recorded in
        the change log on the Admin page.
      </p>
      <ErrorNote message={error ?? tokens.error} />
      {tokens.data && <TokenTable tokens={tokens.data} onRevoke={revoke} showOwner />}
    </Card>
  );
}

function ThreeplConnections() {
  const connections = usePolling<Connection[]>("/api/admin/connections", 30000);
  const [error, setError] = useState<string | null>(null);

  async function revoke(c: Connection) {
    if (!confirm(`Disconnect ${c.name}'s ${c.client_name}? It stops at once.`)) return;
    setError(null);
    try {
      await post(`/api/admin/connections/${c.grant_number}/revoke`);
      await connections.reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Something went wrong.");
    }
  }

  return (
    <Card title="Everyone's connected apps (admins only)">
      <ErrorNote message={error ?? connections.error} />
      {connections.data && (
        <ConnectionTable connections={connections.data} onRevoke={revoke} showOwner />
      )}
    </Card>
  );
}

const OUTCOMES: Record<string, string> = {
  ok: "Answered",
  not_found: "Not found",
  refused: "Refused",
  error: "Failed",
  limited: "Over the limit",
};

function CallLog() {
  const calls = usePolling<McpCall[]>("/api/admin/mcp-calls", 30000);
  return (
    <Card title="Assistant calls (latest 100)">
      <ErrorNote message={calls.error} />
      {!calls.data?.length ? (
        <p className="text-sm text-slate-500">No calls yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3">When</th>
                <th className="py-2 pr-3">Person</th>
                <th className="py-2 pr-3">Tool</th>
                <th className="py-2 pr-3">Asked for</th>
                <th className="py-2">Outcome</th>
              </tr>
            </thead>
            <tbody>
              {calls.data.map((c, i) => (
                <tr key={`${c.called_at}-${i}`} className="border-t border-slate-100 align-top">
                  <td className="py-2 pr-3 text-xs">{when(c.called_at)}</td>
                  <td className="py-2 pr-3">
                    {c.name}
                    <span className="block text-xs text-slate-500">{c.token_number}</span>
                  </td>
                  <td className="py-2 pr-3 font-mono text-xs">{c.tool}</td>
                  <td className="py-2 pr-3 font-mono text-xs">
                    {Object.entries(c.inputs)
                      .map(([k, v]) => `${k}: ${String(v)}`)
                      .join(", ") || "-"}
                  </td>
                  <td className="py-2 text-xs">{OUTCOMES[c.outcome] ?? c.outcome}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
