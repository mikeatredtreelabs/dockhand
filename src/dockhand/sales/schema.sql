-- Dockhand's own business with 3PLs (Phase 5 step 5, decision 0024): demo requests from the
-- public website, the price plans, and each 3PL's subscription. Billing is pretend: no
-- payment is ever taken. Nothing here belongs to a warehouse, so it has its own schema,
-- which only this file's reset drops (python -m dockhand.sales --reset).

DROP SCHEMA IF EXISTS sales CASCADE;
CREATE SCHEMA sales;

-- A "request a demo" form. Added by the public request desk, read only by the owner from
-- the command line (the development user). handled_at and threepl_id are set when the
-- owner sets up a 3PL from it.
CREATE SEQUENCE sales.demo_request_number_seq;
CREATE TABLE sales.demo_requests (
    request_number TEXT PRIMARY KEY
                   DEFAULT 'DRQ-' || lpad(nextval('sales.demo_request_number_seq')::TEXT, 6, '0'),
    name           TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    email          TEXT NOT NULL CHECK (length(email) BETWEEN 3 AND 254 AND email LIKE '%_@_%'),
    company        TEXT NOT NULL CHECK (length(company) BETWEEN 1 AND 100),
    warehouses     INTEGER NOT NULL CHECK (warehouses BETWEEN 1 AND 50),
    message        TEXT NOT NULL DEFAULT '' CHECK (length(message) <= 1000),
    requested_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    handled_at     TIMESTAMPTZ,
    threepl_id     TEXT
);
CREATE INDEX demo_requests_by_time ON sales.demo_requests (requested_at);

-- The price plans: per warehouse per month, tiered by exceptions handled in the month.
-- Invented prices.
CREATE TABLE sales.plans (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    price_cents         INTEGER NOT NULL CHECK (price_cents >= 0),  -- per warehouse
    included_exceptions INTEGER NOT NULL CHECK (included_exceptions > 0),  -- per warehouse
    overage_cents       INTEGER NOT NULL CHECK (overage_cents >= 0),  -- per extra exception
    position            INTEGER NOT NULL UNIQUE  -- order on the page
);
INSERT INTO sales.plans VALUES
    ('starter', 'Starter', 49900, 300, 150, 1),
    ('growth', 'Growth', 99900, 1000, 150, 2),
    ('scale', 'Scale', 199900, 3000, 150, 3);

-- Each 3PL's plan over time: one row per plan, from the first day of a month. The plan for
-- a month is the newest row starting on or before that month. A change made by an admin
-- starts on the first of next month, so past and current invoices never change.
CREATE TABLE sales.subscriptions (
    threepl_id     TEXT NOT NULL,
    effective_from DATE NOT NULL CHECK (extract(day FROM effective_from) = 1),
    plan_id        TEXT NOT NULL REFERENCES sales.plans (id),
    warehouses     INTEGER NOT NULL CHECK (warehouses BETWEEN 1 AND 50),
    PRIMARY KEY (threepl_id, effective_from)
);

-- The public request desk adds a request and can read only when requests arrived, which
-- its insert policy needs to count the last hour. It never reads a name, email, company
-- or message. At most 30 requests an hour reach the database, from everyone together: a
-- flood of fake requests can't grow without limit.
ALTER TABLE sales.demo_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY public_counts ON sales.demo_requests FOR SELECT TO dockhand_public
    USING (true);
CREATE POLICY public_adds ON sales.demo_requests FOR INSERT TO dockhand_public
    WITH CHECK (
        handled_at IS NULL AND threepl_id IS NULL
        AND (SELECT count(*) FROM sales.demo_requests r
             WHERE r.requested_at > now() - interval '1 hour') < 30
    );
GRANT USAGE ON SCHEMA sales TO dockhand_public;
GRANT SELECT (requested_at) ON sales.demo_requests TO dockhand_public;
GRANT INSERT (name, email, company, warehouses, message) ON sales.demo_requests
    TO dockhand_public;
GRANT USAGE ON SEQUENCE sales.demo_request_number_seq TO dockhand_public;
-- The public website's Pricing page shows the plans (the same prices for everyone).
GRANT SELECT ON sales.plans TO dockhand_public;

-- Tenant admin's desk shows its own 3PL's plan and invoices on the Billing page, and can
-- choose the plan for next month (decision 0024). It can't change the number of
-- warehouses (that is agreed with Dockhand), a past or current month, or another 3PL.
ALTER TABLE sales.subscriptions ENABLE ROW LEVEL SECURITY;
CREATE POLICY admin_reads_own ON sales.subscriptions FOR SELECT TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true));
CREATE POLICY admin_plans_ahead ON sales.subscriptions FOR INSERT TO dockhand_admin
    WITH CHECK (
        threepl_id = current_setting('dockhand.threepl_id', true)
        AND effective_from = (date_trunc('month', now()) + interval '1 month')::date
        AND warehouses = (SELECT s.warehouses FROM sales.subscriptions s
                          WHERE s.threepl_id = current_setting('dockhand.threepl_id', true)
                          ORDER BY s.effective_from DESC LIMIT 1)
    );
CREATE POLICY admin_changes_ahead ON sales.subscriptions FOR UPDATE TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true)
           AND effective_from > now()::date)
    WITH CHECK (threepl_id = current_setting('dockhand.threepl_id', true)
                AND effective_from > now()::date);
GRANT USAGE ON SCHEMA sales TO dockhand_admin;
GRANT SELECT ON sales.plans TO dockhand_admin;
GRANT SELECT, INSERT (threepl_id, effective_from, plan_id, warehouses), UPDATE (plan_id)
    ON sales.subscriptions TO dockhand_admin;
