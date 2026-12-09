-- Dockhand's own records: each 3PL's AI budget, and one row per agent run.
--
-- They live in the "dockhand" schema because they belong to Dockhand, not to the 3PL's
-- warehouse system. threepl_id and brand_id are plain text for now; they will reference
-- Dockhand's tenant tables when those exist (Phase 5).
--
-- Running this file deletes every run record and budget, and the whole dockhand schema with
-- them. `python -m dockhand.runs --reset` puts the message tables back
-- (messages/schema.sql); set up the approval tables again after it
-- (python -m dockhand.approvals --reset).

-- The database user that records runs. It can read budgets and add run rows, and read them
-- back to add up the month's spending. It cannot change or delete a row, so agent_runs is
-- an append-only ledger. It cannot see warehouse or knowledge data at all.
-- The password is for local development only, like the others.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_recorder') THEN
        CREATE ROLE dockhand_recorder LOGIN PASSWORD 'dockhand_recorder';
    END IF;
END
$$;

DROP SCHEMA IF EXISTS dockhand CASCADE;
CREATE SCHEMA dockhand;

-- Each 3PL's limits: set by the business, enforced by the harness (component 5).
-- A 3PL with no row here cannot start runs. The caps (at most $25 a month, $1 and 10 turns
-- a run) hold for every connection, including tenant admin's (decision 0023).
CREATE TABLE dockhand.ai_budgets (
    threepl_id      TEXT PRIMARY KEY,
    monthly_usd     NUMERIC(10, 2) NOT NULL CHECK (monthly_usd BETWEEN 0 AND 25),
    run_max_turns   INTEGER NOT NULL CHECK (run_max_turns BETWEEN 1 AND 10),
    run_max_tokens  INTEGER NOT NULL CHECK (run_max_tokens > 0),
    run_max_usd     NUMERIC(10, 2) NOT NULL CHECK (run_max_usd > 0 AND run_max_usd <= 1),
    run_max_seconds INTEGER NOT NULL CHECK (run_max_seconds > 0),
    -- What a run gets to finish after a person decides on a held action (component 9,
    -- decision 0013). The first part of the run keeps the limits above.
    resume_max_turns   INTEGER NOT NULL DEFAULT 2 CHECK (resume_max_turns > 0),
    resume_max_tokens  INTEGER NOT NULL DEFAULT 30000 CHECK (resume_max_tokens > 0),
    resume_max_usd     NUMERIC(10, 2) NOT NULL DEFAULT 0.10 CHECK (resume_max_usd > 0),
    resume_max_seconds INTEGER NOT NULL DEFAULT 60 CHECK (resume_max_seconds > 0)
);

-- One row per part of an agent run, written when the part ends: when the run finishes,
-- pauses for a person, or (recorded on resuming) crashed. Most runs have one part.
-- Dollars are what the part would have cost with an API key (decision 0005).
CREATE TABLE dockhand.agent_runs (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id      TEXT,                 -- the run's id, shared with its events (component 8)
    part        INTEGER NOT NULL DEFAULT 1 CHECK (part > 0),
    threepl_id  TEXT NOT NULL,
    brand_id    TEXT,
    agent       TEXT NOT NULL,        -- e.g. "receiving"
    subject     TEXT NOT NULL,        -- what the run was about, e.g. "EXC-000002"
    model       TEXT NOT NULL,
    started_at  TIMESTAMPTZ NOT NULL,
    ended_at    TIMESTAMPTZ NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('completed', 'stopped', 'paused')),
    stop_reason TEXT NOT NULL,
    turns       INTEGER NOT NULL CHECK (turns >= 0),
    tokens      INTEGER NOT NULL CHECK (tokens >= 0),
    cost_usd    NUMERIC(12, 6) NOT NULL CHECK (cost_usd >= 0),
    UNIQUE (run_id, part)
);

-- The monthly budget check adds up one 3PL's runs since the start of the month
CREATE INDEX agent_runs_threepl_started ON dockhand.agent_runs (threepl_id, started_at);

-- The event stream (component 8): every step of every run, saved as it happens. Each event
-- carries the run's 3PL and brand, so row-level security can filter them like warehouse
-- data. Tool results are kept up to 4,000 characters (decision 0012).
CREATE TABLE dockhand.run_events (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id     TEXT NOT NULL,
    seq        INTEGER NOT NULL CHECK (seq > 0),  -- 1, 2, 3... in the order they happened
    threepl_id TEXT NOT NULL,
    brand_id   TEXT,
    kind       TEXT NOT NULL,
    at         TIMESTAMPTZ NOT NULL,
    data       JSONB NOT NULL,
    UNIQUE (run_id, seq)
);
CREATE INDEX run_events_threepl_at ON dockhand.run_events (threepl_id, at);

-- Each version of an agent's instructions, saved once, so a run from months ago can be
-- checked against exactly what the agent was told. The version is a fingerprint (a hash)
-- of the text, recorded in each run's run_started event.
CREATE TABLE dockhand.instruction_versions (
    version      TEXT PRIMARY KEY,
    agent        TEXT NOT NULL,
    instructions TEXT NOT NULL,
    first_used   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Saved run state (component 9): one row per step, so a run can pause for a person and
-- carry on later, or carry on after a crash. The newest row of a run is its state. The
-- state holds the full conversation, tool results included, so each row carries the
-- run's 3PL and brand like the events. Two resumes of the same run cannot both start: the
-- second one's first step repeats (run_id, part, step) and is refused.
CREATE TABLE dockhand.run_checkpoints (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id     TEXT NOT NULL,
    part       INTEGER NOT NULL CHECK (part > 0),
    step       INTEGER NOT NULL CHECK (step > 0),
    threepl_id TEXT NOT NULL,
    brand_id   TEXT,
    agent      TEXT NOT NULL,
    subject    TEXT NOT NULL,
    model      TEXT NOT NULL,
    status     TEXT NOT NULL CHECK (status IN ('running', 'paused', 'ended')),
    state      JSONB NOT NULL,
    saved_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, part, step)
);
CREATE INDEX run_checkpoints_threepl_saved ON dockhand.run_checkpoints (threepl_id, saved_at);

GRANT USAGE ON SCHEMA dockhand TO dockhand_recorder;
-- Events and instruction versions are append-only too: added and read, never changed
GRANT SELECT, INSERT ON dockhand.run_events, dockhand.instruction_versions TO dockhand_recorder;
-- Checkpoints too: a new step is a new row, never a change to an old one
GRANT SELECT, INSERT ON dockhand.run_checkpoints TO dockhand_recorder;
GRANT SELECT ON dockhand.ai_budgets TO dockhand_recorder;
GRANT SELECT, INSERT ON dockhand.agent_runs TO dockhand_recorder;

-- The briefing agent's tools (decision 0018) read the ledger and the budget, as the
-- read-only agent user, to count each agent's runs and the month's spending. Neither table
-- holds any text from a brand or the model. The agent user still cannot read events or
-- checkpoints, which hold whole conversations.
GRANT USAGE ON SCHEMA dockhand TO dockhand_agent;
GRANT SELECT ON dockhand.agent_runs, dockhand.ai_budgets TO dockhand_agent;

-- Tenant walls on the run records (Phase 5, decision 0020). The operations console reads
-- the ledger (which agent worked an exception, how it ended) and the events (what the
-- agent looked at, its final answer) as dockhand_web, behind the same wall as the
-- warehouse tables: only the signed-in user's 3PL, and for a brand user only their brand.
-- A run with no brand (the briefing, a floor staff note) is visible to the 3PL's staff
-- only. The recorder and the agent user keep every row (harness_scoped): the harness
-- scopes each run itself.
ALTER TABLE dockhand.agent_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.agent_runs TO dockhand_recorder, dockhand_agent
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.agent_runs FOR SELECT TO dockhand_web
    USING (tenancy.web_can_see(threepl_id, brand_id));

ALTER TABLE dockhand.run_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.run_events TO dockhand_recorder
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.run_events FOR SELECT TO dockhand_web
    USING (tenancy.web_can_see(threepl_id, brand_id));

GRANT USAGE ON SCHEMA dockhand TO dockhand_web, dockhand_approver;
GRANT SELECT ON dockhand.agent_runs, dockhand.run_events TO dockhand_web;

-- The dashboard shows the 3PL's monthly budget (decision 0021): behind the wall, staff only
ALTER TABLE dockhand.ai_budgets ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.ai_budgets TO dockhand_recorder, dockhand_agent
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.ai_budgets FOR SELECT TO dockhand_web
    USING (tenancy.web_can_see(threepl_id, NULL));
GRANT SELECT ON dockhand.ai_budgets TO dockhand_web;

-- The audit trail shows the exact instructions a run used. Instructions are the same for
-- every 3PL (they are the product's, in src/dockhand/agents/), so they hold no tenant's
-- data and need no wall.
GRANT SELECT ON dockhand.instruction_versions TO dockhand_web;

-- Tenant admin (Phase 5 step 4b, decision 0023): the admin desk reads and changes its own
-- 3PL's monthly budget and two run limits, nothing else in this schema. The caps above
-- still apply. The token, time and resume limits stay as set up.
CREATE POLICY admin_own_budget ON dockhand.ai_budgets TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true))
    WITH CHECK (threepl_id = current_setting('dockhand.threepl_id', true));
GRANT USAGE ON SCHEMA dockhand TO dockhand_admin;
GRANT SELECT (threepl_id, monthly_usd, run_max_turns, run_max_usd),
      UPDATE (monthly_usd, run_max_turns, run_max_usd) ON dockhand.ai_budgets TO dockhand_admin;

-- Pretend billing (Phase 5 step 5, decision 0024): the admin desk counts the exceptions its
-- own 3PL's agents handled each month, from three columns of the ledger. Nothing else.
CREATE POLICY admin_counts_own ON dockhand.agent_runs FOR SELECT TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true));
GRANT SELECT (threepl_id, subject, started_at) ON dockhand.agent_runs TO dockhand_admin;
