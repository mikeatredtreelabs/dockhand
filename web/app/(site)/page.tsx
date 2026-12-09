import Link from "next/link";
import { DemoCallToAction, Point, Screenshot, Section } from "@/components/Site";

// The public home page (Phase 5 step 6). Signed-in people go to the console from the menu's
// "Sign in" link; the console's own front page is /exceptions.
const AGENTS = [
  ["Receiving", "Receipts that don't match the advance ship notice"],
  ["Inventory", "Cycle counts that don't match the system"],
  ["Fulfillment", "Short picks and orders at risk of missing their ship date"],
  ["Damage and claims", "Damaged goods at the dock or reported by customers"],
  ["Billing", "Invoice disputes, checked line by line against the contract"],
  ["Brand support", "Brands' questions about stock, orders and invoices"],
  ["Supervisor", "Reads each new message and routes it to the right specialist"],
  ["Operations briefing", "A daily summary of open exceptions, risks and agent performance"],
];

export default function Home() {
  return (
    <>
      <section className="border-b border-slate-200 bg-slate-50">
        <div className="mx-auto grid max-w-6xl items-center gap-10 px-4 py-14 lg:grid-cols-2">
          <div>
            <p className="text-sm font-medium text-slate-500">For third-party logistics providers</p>
            <h1 className="mt-3 text-4xl font-semibold tracking-tight sm:text-5xl">
              AI agents for your warehouse exceptions. Your team approves what matters.
            </h1>
            <p className="mt-5 text-lg text-slate-600">
              Dockhand works alongside the warehouse system you already run. Its agents
              investigate short receipts, count mismatches, short picks, damage and billing
              disputes, propose a fix, act within the limits you set, and wait for a person
              above them. Every step is recorded.
            </p>
            <div className="mt-7 flex flex-wrap gap-3">
              <Link
                href="/request-demo"
                className="rounded-md bg-slate-900 px-4 py-2 font-medium text-white hover:bg-slate-700"
              >
                Request a demo
              </Link>
              <Link
                href="/demo"
                className="rounded-md border border-slate-300 bg-white px-4 py-2 font-medium hover:bg-slate-100"
              >
                Try the live demo
              </Link>
              <Link
                href="/how-it-works"
                className="rounded-md border border-slate-300 bg-white px-4 py-2 font-medium hover:bg-slate-100"
              >
                How it works
              </Link>
            </div>
          </div>
          <Screenshot
            src="/screenshots/exceptions.png"
            alt="The exceptions queue: each open exception with its type, brand, state and the agent's proposed resolution"
            caption="The exceptions queue in the operations console."
          />
        </div>
      </section>

      <Section
        title="Exceptions still run on email and spreadsheets"
        intro="Your warehouse system handles the routine. The exceptions fall to people: a truck arrives short, a shelf count is off, a picker can't find stock, a brand disputes a charge or asks where an order is."
      >
        <div className="grid gap-4 md:grid-cols-3">
          <Point title="Investigated, not just flagged">
            An agent looks up the advance ship notice, the receipt, the count history, the
            brand&apos;s rules and the contract, then writes down what it found and what it
            proposes.
          </Point>
          <Point title="Acts within your limits">
            Small corrections, recounts and damage records happen on their own, below a
            dollar limit you choose. Anything bigger waits for a person.
          </Point>
          <Point title="Approved from anywhere">
            Carrier claims, credits and every reply to a brand pause for approval. Approve or
            reject from a desktop or a phone, and the agent carries on.
          </Point>
        </div>
      </Section>

      <Section
        muted
        title="Eight agents, one set of rules"
        intro="Every agent runs on the same engine. They differ only in their instructions, the tools they may use, and what needs approval."
      >
        <dl className="grid gap-x-8 gap-y-4 sm:grid-cols-2">
          {AGENTS.map(([name, handles]) => (
            <div key={name} className="border-l-2 border-slate-300 pl-4">
              <dt className="font-semibold">{name}</dt>
              <dd className="text-sm text-slate-600">{handles}</dd>
            </div>
          ))}
        </dl>
      </Section>

      <Section title="A person decides the important things">
        <div className="grid items-center gap-10 lg:grid-cols-2">
          <Screenshot
            src="/screenshots/approval.png"
            alt="An approval page: the action an agent asked for, why it was held, and what it looked up"
            caption="An action held for approval, with the agent's reasoning and evidence."
          />
          <div className="space-y-4 text-slate-600">
            <p>
              When an agent wants to do something above its limit, the run pauses. The
              approval shows exactly what it asked for, why it was held, and everything it
              looked up on the way.
            </p>
            <p>
              Approve, and the recorded action runs exactly as shown, then the agent
              finishes its work. Reject, and the agent writes up a handoff for your team
              instead.
            </p>
            <Link href="/security" className="inline-block font-medium text-slate-900 underline">
              How Dockhand keeps agents in bounds
            </Link>
          </div>
        </div>
      </Section>

      <DemoCallToAction />
    </>
  );
}
