// The shapes the FastAPI backend returns (src/dockhand/api/), written out by hand so each
// page knows exactly what it gets.

export type Me = {
  user_number: string;
  email: string;
  name: string;
  threepl_id: string;
  brand_id: string | null;
  role: string;
  permissions: string[];
};

export type WorkState = "not_yet_worked" | "worked_by_agent" | "waiting_for_person";

export type ExceptionRow = {
  exception_number: string;
  brand_id: string;
  type: string;
  status: string;
  created_at: string;
  value_cents: number;
  state: WorkState;
  agent: string | null;
  run_status: string | null;
  stop_reason: string | null;
  run_id: string | null;
  pending_approval: string | null;
  summary: string | null;
};

export type RunPart = {
  run_id: string;
  part: number;
  agent: string;
  status: string;
  stop_reason: string;
  turns: number;
  cost_usd: number;
  ended_at: string;
};

export type Progress = "pending" | "carrying_out" | "done";

export type ApprovalRow = {
  approval_number: string;
  brand_id: string | null;
  agent: string;
  subject: string;
  run_id: string | null;
  tool: string;
  value_cents: number | null;
  reason: string;
  requested_at: string;
  decision: "approved" | "rejected" | null;
  decided_by: string | null;
  decided_at: string | null;
  note: string | null;
  outcome: string | null;
  progress: Progress;
  can_decide: boolean;
};

export type ExceptionDetail = {
  exception: ExceptionRow;
  details: Record<string, unknown>[];
  runs: RunPart[];
  approvals: ApprovalRow[];
  answer: string | null;
  findings: Record<string, unknown> | null;
};

export type Evidence = { tool: string; input: Record<string, unknown>; output: string };

export type ApprovalDetail = {
  approval: ApprovalRow;
  tool_input: Record<string, unknown>;
  rule: string;
  evidence: Evidence[];
  answer_after: string | null;
};
