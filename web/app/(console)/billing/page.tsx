"use client";

import { useState } from "react";
import { Card, ErrorNote } from "@/components/Card";
import { ApiError, post } from "@/lib/api";
import { money } from "@/lib/format";
import type { BillingInfo } from "@/lib/types";
import { usePolling } from "@/lib/usePolling";

function monthName(iso: string): string {
  // The month is a date with no time; read it as UTC so it never shifts a day
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-US", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

// Pretend billing (decision 0024): the 3PL's plan, this month's usage and monthly invoices.
// No payment is ever taken. An admin can choose next month's plan; it starts on the first
// of next month and is written to the change log.
export default function BillingPage() {
  const { data, error, reload } = usePolling<BillingInfo | null>("/api/admin/billing", 60000);
  const [message, setMessage] = useState<string | null>(null);

  async function choose(planId: string) {
    setMessage(null);
    try {
      await post("/api/admin/billing/plan", { plan_id: planId });
      await reload();
    } catch (e) {
      setMessage(e instanceof ApiError ? e.message : "Could not change the plan.");
    }
  }

  if (error) return <ErrorNote message={error} />;
  if (data === null) return <p className="text-sm text-slate-600">No subscription yet.</p>;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  const current = data.plans.find((p) => p.id === data.current_plan)!;
  const now = data.invoices[0];
  const used = now ? Math.min(100, Math.round((now.handled / now.included) * 100)) : 0;

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Billing</h1>
      <p className="rounded-md bg-sky-50 p-3 text-sm text-sky-900">
        Demo billing: these invoices are worked out for show. No payment is taken.
      </p>
      <ErrorNote message={message} />

      <Card title="This month">
        <p className="text-sm">
          <span className="font-medium">{current.name}</span> plan, {data.warehouses} warehouse
          {data.warehouses === 1 ? "" : "s"}: {money(current.price_cents * data.warehouses)} a
          month, including {(current.included_exceptions * data.warehouses).toLocaleString()}{" "}
          exceptions.
        </p>
        {now && (
          <div className="mt-3">
            <p className="text-sm text-slate-600">
              {now.handled.toLocaleString()} of {now.included.toLocaleString()} exceptions
              handled so far
              {now.extra_exceptions > 0 && `, ${now.extra_exceptions} over the plan`}.
            </p>
            <div className="mt-1 h-2 w-full rounded-full bg-slate-200">
              <div
                className={`h-2 rounded-full ${used >= 100 ? "bg-amber-500" : "bg-emerald-600"}`}
                style={{ width: `${used}%` }}
              />
            </div>
          </div>
        )}
      </Card>

      <Card title="Plans">
        <p className="mb-3 text-sm text-slate-600">
          Per warehouse per month. Each exception over the plan is{" "}
          {money(current.overage_cents)}. A change starts on {monthName(data.next_month)} 1.
        </p>
        <div className="grid gap-3 sm:grid-cols-3">
          {data.plans.map((plan) => {
            const isNext = plan.id === data.next_plan;
            return (
              <div
                key={plan.id}
                className={`rounded-md border p-3 text-sm ${
                  isNext ? "border-slate-900" : "border-slate-200"
                }`}
              >
                <p className="font-medium">{plan.name}</p>
                <p>{money(plan.price_cents)} a month</p>
                <p className="text-slate-600">
                  Up to {plan.included_exceptions.toLocaleString()} exceptions
                </p>
                <p className="mt-2 text-xs text-slate-500">
                  {plan.id === data.current_plan && "Current plan. "}
                  {isNext && plan.id !== data.current_plan && `From ${monthName(data.next_month)}.`}
                </p>
                {!isNext && (
                  <button
                    onClick={() => choose(plan.id)}
                    className="mt-2 rounded-md border border-slate-300 px-2 py-1 text-xs hover:bg-slate-100"
                  >
                    Choose from {monthName(data.next_month)}
                  </button>
                )}
              </div>
            );
          })}
        </div>
      </Card>

      <Card title="Invoices">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3">Month</th>
                <th className="py-2 pr-3">Plan</th>
                <th className="py-2 pr-3 text-right">Exceptions</th>
                <th className="py-2 pr-3 text-right">Plan price</th>
                <th className="py-2 pr-3 text-right">Over the plan</th>
                <th className="py-2 text-right">Total</th>
              </tr>
            </thead>
            <tbody>
              {data.invoices.map((i) => (
                <tr key={i.month} className="border-t border-slate-100">
                  <td className="py-2 pr-3">
                    {monthName(i.month)}
                    {i.so_far && <span className="block text-xs text-slate-500">so far</span>}
                  </td>
                  <td className="py-2 pr-3">
                    {i.plan} × {i.warehouses}
                  </td>
                  <td className="py-2 pr-3 text-right">
                    {i.handled.toLocaleString()} / {i.included.toLocaleString()}
                  </td>
                  <td className="py-2 pr-3 text-right">{money(i.base_cents)}</td>
                  <td className="py-2 pr-3 text-right">
                    {i.extra_exceptions > 0
                      ? `${i.extra_exceptions} × ${money(current.overage_cents)} = ${money(i.extra_cents)}`
                      : "—"}
                  </td>
                  <td className="py-2 text-right font-medium">{money(i.total_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
