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
  // Signed in with a temporary password: every page sends them to /change-password
  must_change_password: boolean;
  // The read-only public live demo (decision 0026)
  demo_mode: boolean;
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

export type Evidence = {
  tool: string;
  input: Record<string, unknown>;
  output: string;
  truncated: boolean;
};

export type ApprovalDetail = {
  approval: ApprovalRow;
  tool_input: Record<string, unknown>;
  rule: string;
  evidence: Evidence[];
  answer_after: string | null;
  // Personal data found in the text, in plain words (src/dockhand/privacy.py)
  warnings: string[];
  // For a drafted reply (decision 0039): numbers not in the agent's lookups (code), and
  // the reply checker's verdict (a second model), or null if it didn't run
  number_problems: string[];
  review: ReplyReview | null;
};

export type ReplyReview = {
  verdict: "ok" | "check" | "no_verdict";
  problems: string[];
  run_id: string;
};

// --- Step 2b: audit trail, dashboards, briefings (src/dockhand/api/insights.py) ---

export type RunSummary = {
  run_id: string;
  agent: string;
  subject: string;
  brand_id: string | null;
  model: string;
  parts: number;
  status: string;
  stop_reason: string;
  turns: number;
  cost_usd: number;
  started_at: string;
  ended_at: string;
};

export type RunEvent = {
  seq: number;
  kind: string;
  at: string;
  data: Record<string, unknown>;
};

export type RunTrace = {
  run_id: string;
  agent: string | null;
  subject: string | null;
  brand_id: string | null;
  model: string | null;
  instructions_version: string | null;
  policy_version: string | null;
  parts: RunSummary[];
  events: RunEvent[];
};

export type Instructions = {
  version: string;
  agent: string;
  instructions: string;
  first_used: string;
};

export type AgentLine = {
  agent: string;
  runs: number;
  stopped: number;
  tokens: number;
  cost_usd: number;
  actions_held: number;
  approved: number;
  rejected: number;
  override_rate_pct: number | null;
};

export type Dashboard = {
  month: string;
  months: string[];
  since: string;
  budget_usd: number | null;
  spent_this_month_usd: number;
  agents: AgentLine[];
  models: { model: string; calls: number; tokens: number; cost_usd: number }[];
  daily_cost: { day: string; cost_usd: number }[];
  exception_volume: { day: string; type: string; count: number }[];
  stopped_runs: {
    run_id: string;
    agent: string;
    subject: string;
    stop_reason: string;
    ended_at: string;
  }[];
};

export type BriefingRequest = {
  request_number: string;
  requested_by: string;
  requested_at: string;
  result: string | null;
  briefing_number: string | null;
};

export type Briefings = {
  briefings: { briefing_number: string; run_id: string; headline: string; written_at: string }[];
  latest_request: BriefingRequest | null;
  can_request: boolean;
};

export type Briefing = {
  briefing_number: string;
  run_id: string;
  body: string;
  figures: Record<string, unknown>;
  findings: Record<string, unknown> | null;
  written_at: string;
};

// --- Brand portal (src/dockhand/api/portal.py) ---

export type ProductStock = {
  sku: string;
  description: string;
  on_hand: number;
  shelves: { location: string; on_hand: number }[];
};

export type PortalOrderSummary = {
  order_number: string;
  ship_to_city: string;
  created_at: string;
  ship_by: string;
  status: "open" | "held" | "shipped";
  shipped_at: string | null;
  delivered_at: string | null;
  units: number;
};

export type PortalOrder = PortalOrderSummary & {
  carrier: string | null;
  tracking_number: string | null;
  lines: { sku: string; description: string; qty: number }[];
};

export type PortalInvoiceSummary = {
  invoice_number: string;
  period_start: string;
  period_end: string;
  issued_at: string;
  total_cents: number;
  credited_cents: number;
};

export type PortalInvoice = PortalInvoiceSummary & {
  lines: {
    line_no: number;
    charge_type: string;
    qty: number;
    rate_cents: number;
    amount_cents: number;
    credited_cents: number;
  }[];
  credits: { credit_number: string; line_no: number; amount_cents: number; created_at: string }[];
};

export type QuestionStatus = "waiting" | "being_answered" | "with_team" | "answered";

export type PortalQuestion = {
  message_number: string;
  body: string;
  source: "portal" | "simulator";
  asked_by: string | null;
  asked_at: string;
  status: QuestionStatus;
  reply: string | null;
  replied_at: string | null;
};

export type PortalQuestions = {
  questions: PortalQuestion[];
  waiting: number;
  asked_today: number;
  max_waiting: number;
  max_per_day: number;
  can_ask: boolean;
  why_not: string | null;
};

// Tenant admin (api/admin.py, decision 0023)

export type AdminUser = {
  user_number: string;
  email: string;
  name: string;
  brand_id: string | null;
  role: string;
  created_at: string;
  disabled: boolean;
  must_change_password: boolean;
  is_you: boolean;
};

export type AdminUsers = { users: AdminUser[]; brands: Record<string, string> };

export type WithPassword = { user: AdminUser; temporary_password: string };

export type AdminChange = {
  change_number: string;
  changed_by: string;
  subject: string;
  field: string;
  old_value: string | null;
  new_value: string | null;
  changed_at: string;
};

// Decimals arrive as strings (exact cents); the page shows them as typed
export type AgentSettings = {
  actions: Record<string, boolean>;
  approval_limit_cents: number | null;
  monthly_usd: string;
  run_max_usd: string;
  run_max_turns: number;
  max_approval_limit_cents: number;
  max_monthly_usd: string;
  max_run_usd: string;
  max_run_turns: number;
};

// Pretend billing (api/subscription.py, decision 0024)
export type PlanRow = {
  id: string;
  name: string;
  price_cents: number;
  included_exceptions: number;
  overage_cents: number;
};

export type InvoiceRow = {
  month: string;
  plan: string;
  warehouses: number;
  handled: number;
  included: number;
  base_cents: number;
  extra_exceptions: number;
  extra_cents: number;
  total_cents: number;
  so_far: boolean;
};

export type BillingInfo = {
  plans: PlanRow[];
  current_plan: string;
  warehouses: number;
  next_month: string;
  next_plan: string;
  invoices: InvoiceRow[];
};

// Access tokens for the MCP server (api/tokens.py, decision 0031)
export type AccessToken = {
  token_number: string;
  name: string;
  email: string;
  label: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
};

export type OwnTokens = {
  tokens: AccessToken[];
  connections: Connection[];
  mcp_url: string;
  default_days: number;
  max_days: number;
  max_active: number;
  call_limits: [number, number][]; // (window in seconds, most calls in it)
};

export type MadeToken = {
  token: AccessToken;
  secret: string; // the token itself, shown once
};

export type McpCall = {
  user_number: string;
  name: string;
  token_number: string;
  tool: string;
  inputs: Record<string, unknown>;
  outcome: string;
  called_at: string;
};

// An assistant connected with OAuth (decision 0031)
export type Connection = {
  grant_number: string;
  name: string;
  email: string;
  client_name: string;
  decided_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
};

// What the Allow page (/connect) shows about an app's request
export type ConnectRequest = {
  client_name: string;
  redirect_host: string;
  demo_mode: boolean;
  you: Me | null;
};

// The software factory page (decision 0040): GET /api/factory, read from GitHub
export type FactoryColumnKey = "idea" | "ready" | "building" | "checks" | "review" | "done";
export type FactoryState = "running" | "passed" | "failed" | "cancelled";

export type FactoryCard = {
  key: string;
  kind: "spec" | "pr";
  number: number;
  title: string;
  url: string;
  column: FactoryColumnKey;
  source: "spec" | "session";
  pr_number: number | null;
  pr_url: string | null;
  flags: string[];
  checks: { name: string; state: FactoryState; url: string }[];
  evals: { agent: string; passed: number; total: number; baseline: number; ok: boolean }[] | null;
  evals_note: string | null;
  review: string | null;
  review_url: string | null;
  progress: string | null;
  updated_at: string;
};

export type FactoryAgentRun = {
  target: string | null;
  state: FactoryState;
  step: string | null;
  started_at: string | null;
  finished_at: string | null;
  url: string;
};

export type FactorySnapshot = {
  repo: string;
  repo_url: string;
  fetched_at: string;
  stale: boolean;
  columns: { key: FactoryColumnKey; name: string; meaning: string }[];
  cards: FactoryCard[];
  agents: { key: string; name: string; does: string; running: FactoryAgentRun[]; last: FactoryAgentRun | null }[];
  totals: {
    days: number;
    merged: number;
    median_hours_to_merge: number | null;
    specs_built: number;
    builds_failed: number;
    ci_runs: number;
    ci_passed: number;
    eval_runs: number;
    eval_passed: number;
    reviews: number;
  };
  github_calls: number;
};
