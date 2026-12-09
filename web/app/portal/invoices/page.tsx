"use client";

import Link from "next/link";
import { ErrorNote } from "@/components/Card";
import { money, when } from "@/lib/format";
import type { PortalInvoiceSummary } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// The brand's weekly invoices, newest first, with any credits given on them.
export default function InvoicesPage() {
  const { data, error } = usePolling<PortalInvoiceSummary[]>("/api/portal/invoices", 60000);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Invoices</h1>
      {data.length === 0 ? (
        <p className="text-sm text-slate-500">No invoices yet. The warehouse bills every Monday.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500">
              <tr>
                <th className="px-3 py-2">Invoice</th>
                <th>Week</th>
                <th className="text-right">Billed</th>
                <th className="text-right">Credited</th>
                <th className="px-3 text-right">Owed</th>
              </tr>
            </thead>
            <tbody>
              {data.map((i) => (
                <tr key={i.invoice_number} className="border-t border-slate-100">
                  <td className="px-3 py-2 font-mono text-xs">
                    <Link href={`/portal/invoices/${i.invoice_number}`} className="underline">
                      {i.invoice_number}
                    </Link>
                  </td>
                  <td className="text-slate-600">
                    {when(i.period_start)} – {when(i.period_end)}
                  </td>
                  <td className="text-right">{money(i.total_cents)}</td>
                  <td className="text-right">{i.credited_cents ? money(i.credited_cents) : "–"}</td>
                  <td className="px-3 text-right font-medium">
                    {money(i.total_cents - i.credited_cents)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
