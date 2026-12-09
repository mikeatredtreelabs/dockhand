import type { Metadata } from "next";
import { PageHeading, Section } from "@/components/Site";
import { EnterButtons } from "./EnterButtons";

export const metadata: Metadata = { title: "Live demo · Dockhand" };

// The way into the public live demo (decision 0026): pick a role, look around, change
// nothing. The roles and what each sees:
const ROLES = [
  {
    role: "supervisor",
    title: "Warehouse supervisor",
    button: "Enter as a supervisor",
    at: "Red Clay Fulfillment",
    sees: "The exceptions queue, actions waiting for approval, every run's audit trail, the cost dashboard and daily briefings.",
  },
  {
    role: "brand",
    title: "Brand",
    button: "Enter as a brand",
    at: "Kettle Ridge Coffee",
    sees: "The brand portal: its own stock, orders and invoices, and questions answered by the brand support agent.",
  },
  {
    role: "admin",
    title: "3PL admin",
    button: "Enter as an admin",
    at: "Red Clay Fulfillment",
    sees: "Everything a supervisor sees, plus users and roles, the agents' limits and AI budget, and the pretend Billing page.",
  },
] as const;

export default function Demo() {
  return (
    <>
      <PageHeading
        title="The live demo"
        lead="Look around Dockhand as a supervisor, a brand or an admin of an invented 3PL. Everything you see is real agent work recorded on the simulated warehouse. It is read-only: approving, asking and changing settings are switched off."
      />
      <Section>
        <EnterButtons roles={ROLES} />
        <p className="mt-8 max-w-2xl text-sm text-slate-500">
          Why read-only? Live agents call an AI model, which costs money for every visitor. The
          demo shows runs recorded in advance instead. To see the agents work your own
          exceptions, request a demo.
        </p>
      </Section>
    </>
  );
}
