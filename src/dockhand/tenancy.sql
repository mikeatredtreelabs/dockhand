-- The pieces every tenant wall shares (Phase 5, decisions 0019 and 0020).
--
-- Row-level security policies in the warehouse, run and approval tables all call
-- tenancy.web_can_see. It lives in its own schema, which no reset ever drops: dropping the
-- warehouse schema with its function would silently drop every policy that uses it,
-- including those on Dockhand's own tables. This file only creates what is missing, so it
-- runs before every reset (tenancy.py).

DO $$
BEGIN
    -- The web app's data desk: reads behind the walls, read only (decision 0019)
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_web') THEN
        CREATE ROLE dockhand_web LOGIN PASSWORD 'dockhand_web';  -- local development only
    END IF;
    -- The web app's decision desk: records a person's approve or reject, nothing else
    -- (decision 0020)
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_approver') THEN
        CREATE ROLE dockhand_approver LOGIN PASSWORD 'dockhand_approver';  -- local only
    END IF;
    -- The brand portal's question desk: adds a brand user's question for that brand,
    -- nothing else (decision 0022)
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_portal') THEN
        CREATE ROLE dockhand_portal LOGIN PASSWORD 'dockhand_portal';  -- local only
    END IF;
    -- Tenant admin's desk: changes the users (and, in step 4b, the settings) of the
    -- signed-in admin's own 3PL, nothing else (decision 0023)
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_admin') THEN
        CREATE ROLE dockhand_admin LOGIN PASSWORD 'dockhand_admin';  -- local only
    END IF;
    -- The public request desk: adds a "request a demo" form, nothing else; it can't read
    -- anyone's request (decision 0024)
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_public') THEN
        CREATE ROLE dockhand_public LOGIN PASSWORD 'dockhand_public';  -- local only
    END IF;
END
$$;

CREATE SCHEMA IF NOT EXISTS tenancy;

-- Can the signed-in web user see a row of this 3PL and brand? The web app sets
-- dockhand.threepl_id, and dockhand.brand_id (a brand, or '*' for the 3PL's staff), for each
-- request's transaction, from the session. A missing value matches nothing.
CREATE OR REPLACE FUNCTION tenancy.web_can_see(row_threepl TEXT, row_brand TEXT)
RETURNS BOOLEAN
LANGUAGE sql STABLE AS $$
    SELECT row_threepl = current_setting('dockhand.threepl_id', true)
       AND (current_setting('dockhand.brand_id', true) = '*'
            OR row_brand = current_setting('dockhand.brand_id', true))
$$;

-- Is this brand one of this 3PL's (or no brand at all)? Used by the users table's policies
-- (accounts/schema.sql). A policy that named warehouse.brands itself would be dropped with
-- the warehouse schema on every warehouse reset; a function's body is only looked up when
-- it runs, so this one survives. It runs as the caller, inside the caller's walls.
CREATE OR REPLACE FUNCTION tenancy.brand_belongs(row_brand TEXT, row_threepl TEXT)
RETURNS BOOLEAN
LANGUAGE plpgsql STABLE AS $$
BEGIN
    RETURN row_brand IS NULL
        OR EXISTS (SELECT FROM warehouse.brands b
                   WHERE b.id = row_brand AND b.threepl_id = row_threepl);
END
$$;

GRANT USAGE ON SCHEMA tenancy TO dockhand_web, dockhand_approver, dockhand_portal, dockhand_admin;
