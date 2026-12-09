"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Card, ErrorNote } from "@/components/Card";
import { money, when, words } from "@/lib/format";
import type { PortalInvoice } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// One invoice: each charge, its quantity and rate, and any credit given on it.
export default function InvoicePage() {
  const { number } = useParams<{ number: string }>();
  const { data, error } = usePolling<PortalInvoice>(`/api/portal/invoices/${number}`, 60000);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  return (
    <div className="space-y-4">
      <Link href="/portal/invoices" className="text-sm text-slate-600 underline">
        ← All invoices
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="font-mono text-lg font-semibold">{data.invoice_number}</h1>
        <span className="text-slate-500">
          {when(data.period_start)} – {when(data.period_end)}, issued {when(data.issued_at)}
        </span>
      </div>
      <Card>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-1">Charge</th>
                <th className="text-right">Quantity</th>
                <th className="text-right">Rate</th>
                <th className="text-right">Amount</th>
                <th className="text-right">Credited</th>
              </tr>
            </thead>
            <tbody>
              {data.lines.map((l) => (
                <tr key={l.line_no} className="border-t border-slate-100">
                  <td className="py-1">{words(l.charge_type)}</td>
                  <td className="text-right">{l.qty.toLocaleString("en-US")}</td>
                  <td className="text-right">{money(l.rate_cents)}</td>
                  <td className="text-right">{money(l.amount_cents)}</td>
                  <td className="text-right">{l.credited_cents ? money(l.credited_cents) : "–"}</td>
                </tr>
              ))}
              <tr className="border-t border-slate-300 font-medium">
                <td className="py-1" colSpan={3}>
                  Total
                </td>
                <td className="text-right">{money(data.total_cents)}</td>
                <td className="text-right">
                  {data.credited_cents ? money(data.credited_cents) : "–"}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-sm">
          Owed: <span className="font-semibold">{money(data.total_cents - data.credited_cents)}</span>
        </p>
      </Card>
    </div>
  );
}
