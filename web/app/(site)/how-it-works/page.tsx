import type { Metadata } from "next";
import { DemoCallToAction, PageHeading, Point, Screenshot, Section } from "@/components/Site";

export const metadata: Metadata = { title: "How it works · Dockhand" };

// The path of one exception, drawn as numbered steps
const STEPS = [
  ["An exception arrives", "From your warehouse system, or as a message from the floor or a brand."],
  ["The supervisor routes it", "Typed exceptions go straight to their specialist; messages are read and routed by the supervisor agent."],
  ["A specialist investigates", "It looks up the records, your procedures and the brand's rules, and writes down what it found."],
  ["It proposes and acts", "Within your limits it acts on its own. Above them, it asks and the run pauses."],
  ["A person decides", "Approve or reject from a desktop or phone, hours later if need be. The run picks up where it stopped."],
  ["Every step is recorded", "The audit trail keeps each model call, tool call, decision, cost, and the exact instructions used."],
];

const TIERS = [
  ["Read", "Always allowed, within one 3PL and one brand.", "Look up an order, the stock on a shelf, a brand's rules"],
  ["Act within limits", "Runs on its own below the limit you set, and is logged. Above it, a person approves.", "A small stock correction, a recount, a damage record"],
  ["Act with approval", "Always waits for an authorized person.", "A carrier claim, a credit, any reply to a brand"],
  ["Forbidden", "Never available to any agent. A tool nobody has assigned a tier is forbidden too.", "Deleting records, changing permissions, reaching another 3PL"],
];

export default function HowItWorks() {
  return (
    <>
      <PageHeading
        title="How Dockhand works"
        lead="Each exception becomes a run: an agent investigates, proposes, and acts within limits your team sets. The model only suggests actions. Dockhand's own code decides whether each one happens."
      />

      <Section title="The life of an exception">
        <ol className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {STEPS.map(([title, text], i) => (
            <li key={title} className="rounded-lg border border-slate-200 p-5">
              <span className="flex h-7 w-7 items-center justify-center rounded-full bg-slate-900 text-sm font-semibold text-white">
                {i + 1}
              </span>
              <h3 className="mt-3 font-semibold">{title}</h3>
              <p className="mt-1 text-sm leading-6 text-slate-600">{text}</p>
            </li>
          ))}
        </ol>
      </Section>

      <Section
        muted
        title="Four permission tiers"
        intro="Every tool an agent can use has a tier, written in a policy file with the reason for it. The check runs in code before the tool runs, whatever the model says."
      >
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="px-4 py-3 font-medium">Tier</th>
                <th className="px-4 py-3 font-medium">Rule</th>
                <th className="px-4 py-3 font-medium">Examples</th>
              </tr>
            </thead>
            <tbody>
              {TIERS.map(([tier, rule, examples]) => (
                <tr key={tier} className="border-b border-slate-100 last:border-0">
                  <td className="px-4 py-3 font-semibold whitespace-nowrap">{tier}</td>
                  <td className="px-4 py-3 text-slate-600">{rule}</td>
                  <td className="px-4 py-3 text-slate-600">{examples}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>

      <Section title="Your rules, your numbers">
        <div className="grid gap-4 md:grid-cols-3">
          <Point title="Approval limit">
            The dollar value below which corrections happen on their own. Each 3PL sets its
            own.
          </Point>
          <Point title="Which actions run on their own">
            Turn an action off and every request for it waits for a person.
          </Point>
          <Point title="AI budget">
            A monthly budget for your 3PL, plus a cost and turn limit on every run. When a
            limit is reached the run stops and hands off to a person with a summary.
          </Point>
        </div>
      </Section>

      <Section
        muted
        title="Every step on the record"
        intro="Open any run to see what the agent did, in order: what it asked the model, which tools it called, what came back, every permission decision, the cost, and the exact instructions it ran with."
      >
        <div className="grid gap-8 lg:grid-cols-2">
          <Screenshot
            src="/screenshots/run.png"
            alt="A run's audit trail: each model call, tool call and permission decision in order"
            caption="One run's audit trail."
          />
          <Screenshot
            src="/screenshots/dashboard.png"
            alt="The operations dashboard: AI cost by agent and day, runs, held actions and override rate"
            caption="The dashboard: cost by agent, how often people overrode an agent, exceptions by type."
          />
        </div>
      </Section>

      <DemoCallToAction />
    </>
  );
}
