"use client";

import Link from "next/link";
import { useState } from "react";
import { Badge } from "@/components/Badge";
import { ErrorNote } from "@/components/Card";
import { when } from "@/lib/format";
import type { PortalOrderSummary } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

const FILTERS = ["", "open", "held", "shipped"] as const;

// The brand's newest orders. Times are the simulated warehouse's.
export default function OrdersPage() {
  const [status, setStatus] = useState<(typeof FILTERS)[number]>("");
  const { data, error } = usePolling<PortalOrderSummary[]>(
    `/api/portal/orders${status ? `?status=${status}` : ""}`,
    30000,
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-2 text-lg font-semibold">Orders</h1>
        {FILTERS.map((f) => (
          <button
            key={f || "all"}
            onClick={() => setStatus(f)}
            className={`rounded-full px-3 py-1 text-xs ${
              status === f ? "bg-teal-800 text-white" : "bg-slate-200 text-slate-700"
            }`}
          >
            {f || "all"}
          </button>
        ))}
      </div>
      <ErrorNote message={error} />
      {!data ? (
        <p className="text-sm text-slate-500">Loading…</p>
      ) : data.length === 0 ? (
        <p className="text-sm text-slate-500">No orders.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500">
              <tr>
                <th className="px-3 py-2">Order</th>
                <th>Status</th>
                <th>Ship to</th>
                <th className="text-right">Units</th>
                <th className="px-3">Placed</th>
                <th>Ship by</th>
              </tr>
            </thead>
            <tbody>
              {data.map((o) => (
                <tr key={o.order_number} className="border-t border-slate-100">
                  <td className="px-3 py-2 font-mono text-xs">
                    <Link href={`/portal/orders/${o.order_number}`} className="underline">
                      {o.order_number}
                    </Link>
                  </td>
                  <td>
                    <Badge value={o.delivered_at ? "delivered" : o.status} />
                  </td>
                  <td>{o.ship_to_city}</td>
                  <td className="text-right">{o.units}</td>
                  <td className="px-3 text-slate-500">{when(o.created_at)}</td>
                  <td className="text-slate-500">{when(o.ship_by)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
