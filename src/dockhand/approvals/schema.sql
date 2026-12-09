-- Each 3PL's action settings, and the approval queue (component 7, decisions 0010 and 0011).
--
-- These are Dockhand's own records, in the "dockhand" schema next to the run ledger, so run
-- this after runs/schema.sql (which creates the schema and the recorder user). Running this
-- file deletes every setting, approval request and decision.

DROP TABLE IF EXISTS dockhand.approval_outcomes, dockhand.approval_decisions,
    dockhand.approval_requests, dockhand.action_limits, dockhand.action_settings;
DROP SEQUENCE IF EXISTS dockhand.approval_number_seq;

-- Which actions each 3PL has switched on. A tool with no row is off: the policy's
-- "act within limits" tools then always go to a person.
CREATE TABLE dockhand.action_settings (
    threepl_id TEXT NOT NULL,
    tool       TEXT NOT NULL,
    enabled    BOOLEAN NOT NULL,
    PRIMARY KEY (threepl_id, tool)
);

-- Each 3PL's dollar limits, named in the policy file (for example auto_adjust_limit). The
-- policy says which limit applies to a tool; the 3PL sets the number.
CREATE TABLE dockhand.action_limits (
    threepl_id  TEXT NOT NULL,
    name        TEXT NOT NULL,
    limit_cents INTEGER NOT NULL CHECK (limit_cents >= 0),
    PRIMARY KEY (threepl_id, name)
);

CREATE SEQUENCE dockhand.approval_number_seq;

-- A tool call the permission hook held for a person: exactly what the agent asked for, and
-- why it was held. Approving it runs exactly this call.
CREATE TABLE dockhand.approval_requests (
    approval_number TEXT PRIMARY KEY
                    DEFAULT 'APR-' || lpad(nextval('dockhand.approval_number_seq')::TEXT, 6, '0'),
    threepl_id      TEXT NOT NULL,
    brand_id        TEXT,
    agent           TEXT NOT NULL,
    run_id          TEXT,           -- the run that asked (its events show why)
    subject         TEXT NOT NULL,  -- the exception, for example EXC-000012
    tool            TEXT NOT NULL,
    tool_input      JSONB NOT NULL,
    value_cents     INTEGER,        -- what the harness measured, if the rule has a limit
    rule            TEXT NOT NULL,  -- the policy rule that held it
    reason          TEXT NOT NULL,  -- why, in the harness's words
    requested_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A person's decision. One per request at most (the primary key), so a request cannot be
-- approved twice. A request with no decision is pending.
CREATE TABLE dockhand.approval_decisions (
    approval_number TEXT PRIMARY KEY REFERENCES dockhand.approval_requests (approval_number),
    decision        TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    decided_by      TEXT NOT NULL CHECK (decided_by <> ''),
    note            TEXT NOT NULL DEFAULT '',
    decided_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- What happened when an approved call ran: the tool's own result. Kept apart from the
-- decision, so the decision is recorded before anything runs, and nothing is ever edited.
CREATE TABLE dockhand.approval_outcomes (
    approval_number TEXT PRIMARY KEY REFERENCES dockhand.approval_decisions (approval_number),
    result          TEXT NOT NULL,
    ran_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The recorder user reads the settings, and adds and reads requests, decisions and
-- outcomes. It cannot change or delete any of them, so the approval history is append-only
-- like the run ledger. It still cannot see warehouse data.
GRANT SELECT ON dockhand.action_settings, dockhand.action_limits TO dockhand_recorder;
GRANT SELECT, INSERT ON dockhand.approval_requests, dockhand.approval_decisions,
    dockhand.approval_outcomes TO dockhand_recorder;
GRANT USAGE ON SEQUENCE dockhand.approval_number_seq TO dockhand_recorder;

-- The briefing agent's tools (decision 0018) count what waits for a person and what people
-- decided, column by column: never the call's input (a drafted reply holds brand-facing
-- text), the harness's reason, or the approver's name and note.
GRANT SELECT (approval_number, threepl_id, brand_id, agent, run_id, subject, tool,
              value_cents, requested_at)
    ON dockhand.approval_requests TO dockhand_agent;
GRANT SELECT (approval_number, decision, decided_at)
    ON dockhand.approval_decisions TO dockhand_agent;

-- Tenant walls on the approval queue (Phase 5, decision 0020).
--
-- The console reads requests, decisions and outcomes as dockhand_web, behind the same wall
-- as the warehouse. Decisions and outcomes have no 3PL column of their own: a row is
-- visible when its request is.
--
-- A person's decision is written by dockhand_approver, which can add a decision and do
-- nothing else: no outcomes (the worker runs the approved call and records what happened),
-- no changes, no deletes. Its policy accepts a decision only on a request it can see, so a
-- 3PL's staff can never decide another 3PL's request, whatever the app sends. Which role
-- may decide which tool is checked by the app (accounts/roles.py).
ALTER TABLE dockhand.approval_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.approval_requests TO dockhand_recorder, dockhand_agent
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.approval_requests FOR SELECT
    TO dockhand_web, dockhand_approver
    USING (tenancy.web_can_see(threepl_id, brand_id));

ALTER TABLE dockhand.approval_decisions ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.approval_decisions
    TO dockhand_recorder, dockhand_agent USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.approval_decisions FOR SELECT
    TO dockhand_web, dockhand_approver
    USING (EXISTS (SELECT FROM dockhand.approval_requests r
                   WHERE r.approval_number = approval_decisions.approval_number));
CREATE POLICY decide_own_tenant ON dockhand.approval_decisions FOR INSERT
    TO dockhand_approver
    WITH CHECK (EXISTS (SELECT FROM dockhand.approval_requests r
                        WHERE r.approval_number = approval_decisions.approval_number));

ALTER TABLE dockhand.approval_outcomes ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.approval_outcomes TO dockhand_recorder
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.approval_outcomes FOR SELECT TO dockhand_web
    USING (EXISTS (SELECT FROM dockhand.approval_requests r
                   WHERE r.approval_number = approval_outcomes.approval_number));

GRANT SELECT ON dockhand.approval_requests, dockhand.approval_decisions,
    dockhand.approval_outcomes TO dockhand_web;
GRANT SELECT ON dockhand.approval_requests, dockhand.approval_decisions
    TO dockhand_approver;
GRANT INSERT (approval_number, decision, decided_by, note)
    ON dockhand.approval_decisions TO dockhand_approver;
