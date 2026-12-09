import type { Metadata } from "next";
import { DemoCallToAction, PageHeading, Point, Screenshot, Section } from "@/components/Site";

export const metadata: Metadata = { title: "For brands · Dockhand" };

export default function ForBrands() {
  return (
    <>
      <PageHeading
        title="A portal for the brands you serve"
        lead="Each of your brands gets its own login to see its stock, orders and invoices, and to ask questions. Brands never pay Dockhand; the portal comes with your subscription."
      />

      <Section title="What a brand sees">
        <div className="grid gap-4 md:grid-cols-3">
          <Point title="Stock">
            Every product with what is on hand, on which shelves.
          </Point>
          <Point title="Orders">
            Each order&apos;s lines and status, with the carrier, tracking number and
            delivery date once it ships.
          </Point>
          <Point title="Invoices">
            Each weekly invoice line by line, with any credits and what is owed.
          </Point>
        </div>
      </Section>

      <Section
        muted
        title="Questions answered, with a person in the loop"
        intro="A brand types a question. The supervisor agent routes it; the brand support agent looks up the answer and drafts a reply. A member of your team approves every reply before the brand sees it. Refunds and disputes go straight to a person."
      >
        <div className="grid items-start gap-8 lg:grid-cols-2">
          <Screenshot
            src="/screenshots/portal-questions.png"
            alt="The brand portal's questions page: each question with its status and the approved reply"
            caption="A brand's questions, from received to answered."
          />
          <Screenshot
            src="/screenshots/portal-orders.png"
            alt="The brand portal's orders page: each order with status, carrier and tracking"
            caption="A brand's orders."
          />
        </div>
      </Section>

      <Section title="Each brand sees only its own">
        <p className="max-w-2xl text-slate-600">
          A brand&apos;s login is walled to that brand by the database itself, not by the page
          or the agent&apos;s instructions. Another brand&apos;s order, even with its number
          typed in, answers as if it doesn&apos;t exist. Questions are limited per brand, so
          one brand cannot run up your AI budget.
        </p>
      </Section>

      <DemoCallToAction />
    </>
  );
}
