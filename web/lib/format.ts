// Small helpers that turn backend values into words and numbers people read.

export function money(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "";
  return (cents / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });
}

export function when(iso: string | null): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

const WORDS: Record<string, string> = {
  receiving_shortage: "Receiving shortage",
  cycle_count_discrepancy: "Cycle count",
  short_pick: "Short pick",
  damage: "Damage",
  billing_dispute: "Billing dispute",
  not_yet_worked: "Not yet worked",
  worked_by_agent: "Worked by agent",
  waiting_for_person: "Waiting for a person",
  pending: "Waiting for a decision",
  carrying_out: "Carrying out…",
  done: "Done",
  request_recount: "Request a recount",
  create_adjustment: "Adjust stock",
  record_damage: "Record damaged goods",
  open_carrier_claim: "File a carrier claim",
  draft_credit: "Credit the brand",
  send_reply: "Reply to the brand",
  escalate: "Escalate to a person",
  brand_support: "Brand support",
  receiving: "Receiving",
  storage: "Storage",
  orders: "Orders",
  extra_units: "Extra units",
  open: "Open",
  held: "On hold",
  shipped: "Shipped",
  delivered: "Delivered",
  run_started: "Run started",
  knowledge_retrieved: "Knowledge retrieved",
  model_call: "Model call",
  tool_requested: "Tool requested",
  permission_decision: "Permission decision",
  tool_result: "Tool result",
  tool_retry: "Tool retried",
  approval_requested: "Approval requested",
  harness_note: "Harness note",
  run_paused: "Run paused",
  run_resumed: "Run resumed",
  run_ended: "Run ended",
};

export function words(value: string | null | undefined): string {
  if (!value) return "";
  return WORDS[value] ?? value.replaceAll("_", " ");
}
