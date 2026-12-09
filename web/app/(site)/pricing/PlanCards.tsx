"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { money } from "@/lib/format";
import type { PlanRow } from "@/lib/types";

// The three plans, read from the same table the Billing page charges from (GET /api/plans),
// so the website never shows a price the product doesn't use.
const FOR_WHOM: Record<string, string> = {
  starter: "A single warehouse getting started with agents.",
  growth: "Busy warehouses with exceptions every day.",
  scale: "High-volume operations serving many brands.",
};

export function PlanCards() {
  const [plans, setPlans] = useState<PlanRow[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    api<PlanRow[]>("/api/plans").then(setPlans, () => setFailed(true));
  }, []);

  if (failed) return <p className="text-sm text-slate-500">The prices could not be loaded.</p>;
  if (!plans) return <p className="text-sm text-slate-500">Loading prices…</p>;

  return (
    <div className="grid gap-4 md:grid-cols-3">
      {plans.map((plan) => (
        <div key={plan.id} className="flex flex-col rounded-lg border border-slate-200 bg-white p-6">
          <h3 className="text-lg font-semibold">{plan.name}</h3>
          <p className="mt-1 text-sm text-slate-500">{FOR_WHOM[plan.id]}</p>
          <p className="mt-5">
            <span className="text-3xl font-semibold">{money(plan.price_cents).replace(".00", "")}</span>
            <span className="text-sm text-slate-500"> per warehouse per month</span>
          </p>
          <ul className="mt-5 space-y-2 text-sm text-slate-600">
            <li>{plan.included_exceptions.toLocaleString("en-US")} exceptions a month per warehouse</li>
            <li>{money(plan.overage_cents)} for each exception beyond that</li>
            <li>All eight agents, the console and the brand portal</li>
          </ul>
        </div>
      ))}
    </div>
  );
}
