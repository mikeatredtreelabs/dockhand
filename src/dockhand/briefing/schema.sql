-- Saved operations briefings (decision 0018): each finished briefing, kept for the
-- operations console (Phase 5) to show.
--
-- It lives in the dockhand schema, which the run ledger's reset creates
-- (python -m dockhand.runs --reset, which puts these tables back too). Running this file
-- deletes every saved briefing and briefing request, and nothing else.

-- One statement, because the tables point at each other (a key one way, the insert policy
-- the other)
DROP TABLE IF EXISTS dockhand.briefing_request_outcomes, dockhand.briefing_requests,
    dockhand.briefings;
DROP SEQUENCE IF EXISTS dockhand.briefing_request_number_seq;
DROP SEQUENCE IF EXISTS dockhand.briefing_number_seq;
CREATE SEQUENCE dockhand.briefing_number_seq;

-- One row per finished briefing, added by the recorder user and never changed. The text is
-- the model's; the figures are what code counted (the tools' results), saved next to it so
-- the console can always show the exact numbers the briefing was written from.
CREATE TABLE dockhand.briefings (
    briefing_number TEXT PRIMARY KEY
                    DEFAULT 'BRF-' || lpad(nextval('dockhand.briefing_number_seq')::TEXT, 6, '0'),
    threepl_id      TEXT NOT NULL,
    run_id          TEXT NOT NULL UNIQUE,  -- its trace: python -m dockhand.events trace RUN_ID
    body            TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 8000),
    figures         JSONB NOT NULL,        -- get_open_exceptions and get_metrics, as returned
    findings        JSONB,                 -- the model's structured findings
    written_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX briefings_threepl_written ON dockhand.briefings (threepl_id, written_at);

GRANT SELECT, INSERT ON dockhand.briefings TO dockhand_recorder;
GRANT USAGE ON SEQUENCE dockhand.briefing_number_seq TO dockhand_recorder;

-- Requests for a briefing from the operations console (Phase 5 step 2b, decision 0021).
-- Clicking "Write today's briefing" adds a request, as dockhand_approver; the worker writes
-- the briefing with the model and records the outcome, as the recorder. A 3PL has at most
-- one open request (no outcome yet), so repeated clicks cannot run up cost: the API holds
-- a lock while it checks, and the insert policy below refuses a second open request.
CREATE SEQUENCE dockhand.briefing_request_number_seq;

CREATE TABLE dockhand.briefing_requests (
    request_number TEXT PRIMARY KEY
                   DEFAULT 'BRQ-' || lpad(nextval('dockhand.briefing_request_number_seq')::TEXT,
                                          6, '0'),
    threepl_id     TEXT NOT NULL,
    requested_by   TEXT NOT NULL CHECK (requested_by <> ''),  -- name (USR-...) from the login
    requested_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- What the worker did: the saved briefing, or why there is none. One per request.
CREATE TABLE dockhand.briefing_request_outcomes (
    request_number  TEXT PRIMARY KEY REFERENCES dockhand.briefing_requests (request_number),
    briefing_number TEXT REFERENCES dockhand.briefings (briefing_number),
    run_id          TEXT,
    result          TEXT NOT NULL,
    done_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

GRANT SELECT ON dockhand.briefing_requests TO dockhand_recorder;
GRANT SELECT, INSERT ON dockhand.briefing_request_outcomes TO dockhand_recorder;

-- Tenant walls (decision 0021). A briefing is about a whole 3PL, so it has no brand: only
-- the 3PL's own staff can see it, never a brand user. The recorder keeps every row.
ALTER TABLE dockhand.briefings ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.briefings TO dockhand_recorder
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.briefings FOR SELECT TO dockhand_web
    USING (tenancy.web_can_see(threepl_id, NULL));

ALTER TABLE dockhand.briefing_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.briefing_requests TO dockhand_recorder
    USING (true);
CREATE POLICY web_tenant_wall ON dockhand.briefing_requests FOR SELECT
    TO dockhand_web, dockhand_approver
    USING (tenancy.web_can_see(threepl_id, NULL));
-- A request only for the user's own 3PL, and only when it has no open request
CREATE POLICY request_own_tenant ON dockhand.briefing_requests FOR INSERT
    TO dockhand_approver
    WITH CHECK (
        tenancy.web_can_see(threepl_id, NULL)
        AND NOT EXISTS (
            SELECT FROM dockhand.briefing_requests open
            WHERE open.threepl_id = briefing_requests.threepl_id
              AND NOT EXISTS (SELECT FROM dockhand.briefing_request_outcomes o
                              WHERE o.request_number = open.request_number)
        )
    );

ALTER TABLE dockhand.briefing_request_outcomes ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.briefing_request_outcomes TO dockhand_recorder
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.briefing_request_outcomes FOR SELECT
    TO dockhand_web, dockhand_approver
    USING (EXISTS (SELECT FROM dockhand.briefing_requests r
                   WHERE r.request_number = briefing_request_outcomes.request_number));

GRANT SELECT ON dockhand.briefings, dockhand.briefing_requests,
    dockhand.briefing_request_outcomes TO dockhand_web;
GRANT SELECT ON dockhand.briefing_requests, dockhand.briefing_request_outcomes
    TO dockhand_approver;
GRANT INSERT (threepl_id, requested_by) ON dockhand.briefing_requests TO dockhand_approver;
GRANT USAGE ON SEQUENCE dockhand.briefing_request_number_seq TO dockhand_approver;
