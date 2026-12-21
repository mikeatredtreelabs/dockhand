import type { Metadata } from "next";
import { PageHeading, Point, Section } from "@/components/Site";
import { FactoryBoard } from "./FactoryBoard";

export const metadata: Metadata = { title: "Software factory · Dockhand" };

const DOC = "https://github.com/mikeatredtreelabs/dockhand/blob/main/docs/software-factory.md";

export default function Factory() {
  return (
    <>
      <PageHeading
        title="The software factory"
        lead="Dockhand is partly built by AI agents. A spec goes in as a GitHub issue; agents split it, write the code and review it; automatic checks guard every change; and a person merges. This page shows that pipeline working, live."
      />

      <Section>
        <FactoryBoard />
      </Section>

      <Section muted title="How a change moves through it">
        <div className="grid gap-4 md:grid-cols-3">
          <Point title="1. Write and split the spec">
            The owner writes the change as a spec issue. A large one gets the{" "}
            <code>decompose</code> label, and the decomposer agent splits it into small specs.
          </Point>
          <Point title="2. Build">
            The owner labels a spec <code>ready-to-build</code>. The build agent reads the
            project&apos;s rules, writes the code and tests, and opens a pull request.
          </Point>
          <Point title="3. Check, review, merge">
            CI runs the tests, the eval gate runs the affected Dockhand agents against their
            test scenarios, and an AI review comments. Only the owner merges.
          </Point>
        </div>
        <p className="mt-6 text-sm text-slate-500">
          Changes made in a Claude Code session go through the same checks, so they appear on
          the board too. Everything here is read from the public repository;{" "}
          <a href={DOC} className="underline">
            the full design is on GitHub
          </a>
          .
        </p>
      </Section>
    </>
  );
}
