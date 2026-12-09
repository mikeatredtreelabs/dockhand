"use client";

import { ErrorNote } from "@/components/Card";
import type { ProductStock } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// The brand's products: how many units the warehouse holds, and on which shelves.
export default function StockPage() {
  const { data, error } = usePolling<ProductStock[]>("/api/portal/stock", 30000);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Stock</h1>
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500">
            <tr>
              <th className="px-3 py-2">SKU</th>
              <th>Product</th>
              <th className="text-right">On hand</th>
              <th className="px-3">Shelves</th>
            </tr>
          </thead>
          <tbody>
            {data.map((p) => (
              <tr key={p.sku} className="border-t border-slate-100">
                <td className="px-3 py-2 font-mono text-xs">{p.sku}</td>
                <td>{p.description}</td>
                <td className="text-right font-medium">{p.on_hand.toLocaleString("en-US")}</td>
                <td className="px-3 text-xs text-slate-600">
                  {p.shelves.map((s) => `${s.location}: ${s.on_hand}`).join(" · ") || "None"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
