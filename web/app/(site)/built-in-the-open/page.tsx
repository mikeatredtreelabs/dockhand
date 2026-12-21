import type { Metadata } from "next";
import Link from "next/link";
import { DemoCallToAction, PageHeading, Point, Section } from "@/components/Site";

export const metadata: Metadata = { title: "Built in the open Â· Dockhand" };

const REPO = "https://github.com/mikeatredtreelabs/dockhand";

// The ten parts of the hand-built agent engine ("harness"), each with its own doc
const COMPONENTS = [
  ["Agent loop", "Calls the model, runs the tools it asks for, repeats until done"],
  ["Model client", "One way to call the model, with retries and timeouts"],
  ["Tool system", "Each warehouse function as a tool with a checked input schema"],
  ["Context manager", "Builds the instructions and pulls in only the relevant procedures"],
  ["Stop conditions and budgets", "Turn, token, dollar and time limits"],
  ["Error handling", "Survives a slow or failing warehouse system"],
  ["Hooks and permissions", "The permission tiers, checked before every tool call"],
  ["Event stream", "Every step recorded, for the audit trail and dashboards"],
  ["State and persistence", "Pauses for approval and resumes, even hours later"],
  ["Sub-agents", "The supervisor hands work to a specialist"],
];

export default function BuiltInTheOpen() {
  return (
    <>
      <PageHeading
        title="Built in the open"
        lead="Dockhand is built in public by Mike Sagneri at Red Tree Labs. The code, the design documents and every decision are on GitHub."
      />

      <Section
        title="An agent engine built by hand"
        intro="Dockhand doesn't use an agent framework for its core. Its engine is built from ten parts, each small enough to read and explain, so every rule that keeps agents in bounds is visible in the code."
      >
        <ol className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
          {COMPONENTS.map(([name, does], i) => (
            <li key={name} className="flex gap-3">
              <span className="w-6 shrink-0 text-right font-semibold text-slate-400">{i + 1}</span>
              <span>
                <span className="font-semibold">{name}.</span>{" "}
                <span className="text-slate-600">{does}</span>
              </span>
            </li>
          ))}
        </ol>
      </Section>

      <Section muted title="How we know it works">
        <div className="grid gap-4 md:grid-cols-3">
          <Point title="Evaluations for every agent">
            59 test scenarios across the eight agents, each a warehouse situation with an answer
            key. Plain code scores the agent&apos;s findings and what it actually did in the
            database. They are rerun after any change to instructions, knowledge or the engine.
          </Point>
          <Point title="Attacks in the test set">
            Scenarios plant instructions in receipts, counters&apos; notes, photo descriptions
            and brand emails, and point agents at another brand&apos;s records.
          </Point>
          <Point title="Hundreds of automated tests">
            Including tests that fail if any table the web app can read isn&apos;t walled by
            tenant, and that try every forbidden write for each database user.
          </Point>
        </div>
      </Section>

      <Section title="Partly built by agents">
        <p className="max-w-2xl text-slate-600">
          Small changes are written as spec issues and built by AI agents on GitHub, with tests,
          evaluations and an AI review on every pull request, and a person merging each one.{" "}
          <Link href="/factory" className="font-medium text-slate-900 underline">
            Watch the software factory at work
          </Link>
          .
        </p>
      </Section>

      <Section title="Read the source">
        <ul className="space-y-2 text-slate-600">
          <li>
            <a href={REPO} className="font-medium text-slate-900 underline">
              The repository
            </a>
            {" — "}Python engine and backend, Next.js console, portal and this website
          </li>
          <li>
            <a href={`${REPO}/tree/main/docs/harness`} className="font-medium text-slate-900 underline">
              One document per engine part
            </a>
            {" — "}what it does, how it works, the tradeoffs, with diagrams
          </li>
          <li>
            <a href={`${REPO}/tree/main/docs/decisions`} className="font-medium text-slate-900 underline">
              Decision records
            </a>
            {" — "}each significant choice, the options considered, and why
          </li>
        </ul>
      </Section>

      <DemoCallToAction />
    </>
  );
}
