-- Dockhand's records about messages: how each was routed (component 10), and what the brand
-- support agent did with a brand's question (decision 0017).
--
-- They live in the dockhand schema, which the run ledger's reset creates
-- (python -m dockhand.runs --reset). Running this file deletes every route, hand-off,
-- escalation and reply, and nothing else, so it can be run on a database whose run ledger
-- must be kept. Every table is keyed by the message number. The warehouse reset empties
-- them too, since message numbers start again at MSG-000001 (warehouse/db.py).

DROP TABLE IF EXISTS dockhand.brand_replies, dockhand.escalations, dockhand.message_handoffs,
    dockhand.message_routes;

-- How each message was routed, and the agent run it was handed to. One route per message
-- (its primary key), and one hand-off per route, so a message can never start two agents.
-- Both written by the recorder, append-only.
CREATE TABLE dockhand.message_routes (
    message_number   TEXT PRIMARY KEY,
    threepl_id       TEXT NOT NULL,
    brand_id         TEXT,
    run_id           TEXT,             -- the supervisor's run, if one decided
    outcome          TEXT NOT NULL CHECK (outcome IN ('assigned', 'person')),
    exception_number TEXT,             -- assigned: the open exception it is about
    agent            TEXT,             -- assigned: the agent
    brief            TEXT,             -- assigned: the supervisor's one-line brief
    reason           TEXT,             -- person: why
    routed_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- A specialist always works one exception. Brand support is the one agent that works
    -- the message itself (a brand's question about no open exception), so it has none.
    CHECK (CASE outcome
        WHEN 'person' THEN agent IS NULL AND exception_number IS NULL
        WHEN 'assigned' THEN agent IS NOT NULL
                         AND (exception_number IS NULL) = (agent = 'brand_support')
    END)
);
CREATE TABLE dockhand.message_handoffs (
    message_number TEXT PRIMARY KEY REFERENCES dockhand.message_routes (message_number),
    child_run_id   TEXT NOT NULL UNIQUE,  -- the agent's run
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A brand's message the brand support agent handed to a person (a dispute, a refund, a
-- complaint). One per message. Written by its escalate tool, as the acting user.
CREATE TABLE dockhand.escalations (
    message_number TEXT PRIMARY KEY,
    threepl_id     TEXT NOT NULL,
    brand_id       TEXT NOT NULL,
    reason         TEXT NOT NULL CHECK (length(reason) BETWEEN 1 AND 300),
    escalated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The outbox: replies to brands that a person approved. In the demo nothing is emailed; the
-- brand portal (Phase 5) shows these. One reply per message, always with the approval it
-- was sent under. Written by the send_reply tool, as the acting user, and only when a
-- person's approval runs it. The brand is the message's own, never one the model chose.
CREATE TABLE dockhand.brand_replies (
    message_number  TEXT PRIMARY KEY,
    threepl_id      TEXT NOT NULL,
    brand_id        TEXT NOT NULL,
    body            TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 1200),
    approval_number TEXT NOT NULL,
    sent_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

GRANT USAGE ON SCHEMA dockhand TO dockhand_recorder, dockhand_actor;
GRANT SELECT, INSERT ON dockhand.message_routes, dockhand.message_handoffs TO dockhand_recorder;
-- The recorder reads escalations and replies back, to list them; only the acting user adds
GRANT SELECT ON dockhand.escalations, dockhand.brand_replies TO dockhand_recorder;
GRANT SELECT, INSERT ON dockhand.escalations, dockhand.brand_replies TO dockhand_actor;
-- The briefing agent's tools (decision 0018) count messages not yet routed and those handed
-- to a person, column by column: never the supervisor's brief or reason, or the reason a
-- message was escalated.
GRANT SELECT (message_number, threepl_id, outcome, agent, routed_at)
    ON dockhand.message_routes TO dockhand_agent;
GRANT SELECT (message_number, threepl_id, escalated_at) ON dockhand.escalations TO dockhand_agent;

-- Tenant walls (Phase 5 step 3b, decision 0022). The brand portal shows a brand what
-- became of its questions: whether one was routed, to which agent, and the approved reply.
-- Never the supervisor's brief or reason, which are notes inside the 3PL: the web user is
-- granted the route column by column. A hand-off is visible when its route is.
ALTER TABLE dockhand.message_routes ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.message_routes TO dockhand_recorder, dockhand_agent
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.message_routes FOR SELECT TO dockhand_web
    USING (tenancy.web_can_see(threepl_id, brand_id));

ALTER TABLE dockhand.message_handoffs ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.message_handoffs TO dockhand_recorder
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.message_handoffs FOR SELECT TO dockhand_web
    USING (EXISTS (SELECT FROM dockhand.message_routes r
                   WHERE r.message_number = message_handoffs.message_number));

ALTER TABLE dockhand.brand_replies ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON dockhand.brand_replies TO dockhand_recorder, dockhand_actor
    USING (true) WITH CHECK (true);
CREATE POLICY web_tenant_wall ON dockhand.brand_replies FOR SELECT TO dockhand_web
    USING (tenancy.web_can_see(threepl_id, brand_id));

GRANT USAGE ON SCHEMA dockhand TO dockhand_web;
GRANT SELECT (message_number, threepl_id, brand_id, outcome, agent, routed_at)
    ON dockhand.message_routes TO dockhand_web;
GRANT SELECT (message_number, child_run_id) ON dockhand.message_handoffs TO dockhand_web;
GRANT SELECT ON dockhand.brand_replies TO dockhand_web;
