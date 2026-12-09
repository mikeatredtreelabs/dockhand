"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Badge } from "@/components/Badge";
import { Card, ErrorNote } from "@/components/Card";
import { when } from "@/lib/format";
import type { PortalOrder } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

// One order: what is in it, and where it is.
export default function OrderPage() {
  const { number } = useParams<{ number: string }>();
  const { data, error } = usePolling<PortalOrder>(`/api/portal/orders/${number}`, 30000);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  const steps: [string, string | null][] = [
    ["Placed", data.created_at],
    ["Ship by", data.ship_by],
    ["Shipped", data.shipped_at],
    ["Delivered", data.delivered_at],
  ];

  return (
    <div className="space-y-4">
      <Link href="/portal/orders" className="text-sm text-slate-600 underline">
        ← All orders
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="font-mono text-lg font-semibold">{data.order_number}</h1>
        <Badge value={data.delivered_at ? "delivered" : data.status} />
        <span className="text-slate-500">to {data.ship_to_city}</span>
      </div>
      {data.status === "held" && (
        <p className="rounded-md bg-amber-50 p-3 text-sm text-amber-900">
          This order is on hold: the warehouse could not find enough stock to pick it, and is
          working on it.
        </p>
      )}
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="Where it is">
          <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1 text-sm">
            {steps.map(([label, at]) => (
              <div key={label} className="contents">
                <dt className="text-slate-500">{label}</dt>
                <dd>{at ? when(at) : "–"}</dd>
              </div>
            ))}
            <dt className="text-slate-500">Carrier</dt>
            <dd>{data.carrier ?? "–"}</dd>
            <dt className="text-slate-500">Tracking</dt>
            <dd className="font-mono text-xs">{data.tracking_number ?? "–"}</dd>
          </dl>
        </Card>
        <Card title={`What's in it (${data.units} units)`}>
          <ul className="space-y-1 text-sm">
            {data.lines.map((l) => (
              <li key={l.sku} className="flex gap-3">
                <span className="font-mono text-xs text-slate-500">{l.sku}</span>
                <span className="flex-1">{l.description}</span>
                <span>× {l.qty}</span>
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </div>
  );
}
