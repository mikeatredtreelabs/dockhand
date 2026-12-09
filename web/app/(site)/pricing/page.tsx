import type { Metadata } from "next";
import { DemoCallToAction, PageHeading, Point, Section } from "@/components/Site";
import { PlanCards } from "./PlanCards";

export const metadata: Metadata = { title: "Pricing · Dockhand" };

export default function Pricing() {
  return (
    <>
      <PageHeading
        title="Pricing"
        lead="A subscription per warehouse, tiered by how many exceptions the agents work each month. Brands never pay Dockhand."
      />

      <Section>
        <PlanCards />
        <p className="mt-6 text-sm text-slate-500">
          Dockhand is a demonstration product: no payment is ever taken, and these prices show
          how the plans would work.
        </p>
      </Section>

      <Section muted title="How the bill works">
        <div className="grid gap-4 md:grid-cols-3">
          <Point title="What counts as an exception">
            Each exception an agent works in a calendar month counts once, however many runs
            it took. Answering brands' questions doesn't count.
          </Point>
          <Point title="Every feature on every plan">
            Plans differ only in how many exceptions they include. Approvals, the audit trail,
            dashboards, the knowledge base and the brand portal come with all of them.
          </Point>
          <Point title="Changing plans">
            An admin chooses next month&apos;s plan on the Billing page. It starts on the first
            of the month, so a bill never changes after the fact.
          </Point>
        </div>
      </Section>

      <DemoCallToAction />
    </>
  );
}
