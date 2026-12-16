"use client";

import { TokensPanel } from "@/components/TokensPanel";

// The portal's Tokens page (decision 0031): a brand user's own access tokens, so their AI
// assistant can look up their brand's stock, orders and invoices, and nothing else.
export default function PortalTokensPage() {
  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Tokens</h1>
      <TokensPanel />
    </div>
  );
}
