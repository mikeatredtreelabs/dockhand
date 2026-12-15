-- The simulated warehouse system's tables.
--
-- They live in their own PostgreSQL schema, "warehouse", because this data belongs to the
-- 3PL's warehouse system, not to Dockhand. Dockhand's agents will only read it through
-- tools, just as they would read a real customer's system. Dockhand's own tables (runs,
-- audit trail) will live in a separate schema later.
--
-- Every row carries threepl_id, and every brand-owned row carries brand_id, so tenant and
-- brand isolation (Phase 5) can be added with row-level security without reshaping the data.
--
-- Money is stored in whole cents (INTEGER) to avoid rounding errors.

DROP SCHEMA IF EXISTS warehouse CASCADE;
CREATE SCHEMA warehouse;
SET search_path TO warehouse, public;

-- The 3PL: the warehouse company. One tenant in Dockhand terms.
CREATE TABLE threepls (
    id   TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

-- A brand that stores goods with the 3PL. A sub-tenant in Dockhand terms.
CREATE TABLE brands (
    -- Lowercase letters, digits and dashes only, so an id can never be '*', which the web's
    -- tenant wall uses to mean "every brand of the 3PL" (row-level security, below)
    id                     TEXT PRIMARY KEY CHECK (id ~ '^[a-z0-9-]+$'),
    threepl_id             TEXT NOT NULL REFERENCES threepls (id),
    name                   TEXT NOT NULL,
    -- Shortages at or below this percentage of the ASN quantity are accepted without
    -- telling the brand. 0 means every shortage is reported.
    shortage_tolerance_pct NUMERIC(5, 2) NOT NULL,
    -- The brand's handling rules in plain English. The receiving agent reads these in
    -- Phase 1 (get_brand_rules); Phase 2 moves longer rules into the knowledge base.
    handling_rules         TEXT NOT NULL
);

-- One item a brand sells, identified by its SKU (stock-keeping unit).
CREATE TABLE products (
    sku             TEXT PRIMARY KEY,
    threepl_id      TEXT NOT NULL REFERENCES threepls (id),
    brand_id        TEXT NOT NULL REFERENCES brands (id),
    description     TEXT NOT NULL,
    unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents > 0),
    case_qty        INTEGER NOT NULL CHECK (case_qty > 0), -- units per case
    home_location   TEXT NOT NULL                          -- shelf where it is stored
);

-- How many units of each product are on the shelf, and where.
CREATE TABLE inventory (
    sku        TEXT NOT NULL REFERENCES products (sku),
    location   TEXT NOT NULL,
    threepl_id TEXT NOT NULL REFERENCES threepls (id),
    brand_id   TEXT NOT NULL REFERENCES brands (id),
    on_hand    INTEGER NOT NULL CHECK (on_hand >= 0),
    PRIMARY KEY (sku, location)
);

-- Sequences give each document a readable number such as ASN-000001.
CREATE SEQUENCE asn_number_seq;
CREATE SEQUENCE receipt_number_seq;
CREATE SEQUENCE order_number_seq;
CREATE SEQUENCE exception_number_seq;
CREATE SEQUENCE count_number_seq;
CREATE SEQUENCE adjustment_number_seq;
CREATE SEQUENCE recount_number_seq;
CREATE SEQUENCE message_number_seq;
CREATE SEQUENCE damage_number_seq;
CREATE SEQUENCE claim_number_seq;
CREATE SEQUENCE invoice_number_seq;
CREATE SEQUENCE credit_number_seq;

-- Advance ship notice: the supplier's "here is what we are sending" before the truck arrives.
CREATE TABLE asns (
    asn_number  TEXT PRIMARY KEY
                DEFAULT 'ASN-' || lpad(nextval('asn_number_seq')::TEXT, 6, '0'),
    threepl_id  TEXT NOT NULL REFERENCES threepls (id),
    brand_id    TEXT NOT NULL REFERENCES brands (id),
    supplier    TEXT NOT NULL,
    carrier     TEXT,               -- the trucking company bringing it (damage claims)
    created_at  TIMESTAMPTZ NOT NULL,
    expected_at TIMESTAMPTZ NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('in_transit', 'received'))
);

CREATE TABLE asn_lines (
    asn_number   TEXT NOT NULL REFERENCES asns (asn_number),
    sku          TEXT NOT NULL REFERENCES products (sku),
    expected_qty INTEGER NOT NULL CHECK (expected_qty > 0),
    PRIMARY KEY (asn_number, sku)
);

-- What the warehouse actually counted when the truck was unloaded. One receipt per ASN.
CREATE TABLE receipts (
    receipt_number TEXT PRIMARY KEY
                   DEFAULT 'RCV-' || lpad(nextval('receipt_number_seq')::TEXT, 6, '0'),
    threepl_id     TEXT NOT NULL REFERENCES threepls (id),
    brand_id       TEXT NOT NULL REFERENCES brands (id),
    asn_number     TEXT NOT NULL UNIQUE REFERENCES asns (asn_number),
    received_at    TIMESTAMPTZ NOT NULL
);

CREATE TABLE receipt_lines (
    receipt_number TEXT NOT NULL REFERENCES receipts (receipt_number),
    sku            TEXT NOT NULL REFERENCES products (sku),
    received_qty   INTEGER NOT NULL CHECK (received_qty >= 0),
    -- Of the units received, how many arrived damaged. They are counted in received_qty
    -- and go to the system's home-shelf quantity like the rest; the dock sets them aside
    -- and a damage report says what happened (damage_reports).
    damaged_qty    INTEGER NOT NULL DEFAULT 0
                   CHECK (damaged_qty >= 0 AND damaged_qty <= received_qty),
    PRIMARY KEY (receipt_number, sku)
);

-- A customer order the warehouse must ship.
CREATE TABLE orders (
    order_number TEXT PRIMARY KEY
                 DEFAULT 'ORD-' || lpad(nextval('order_number_seq')::TEXT, 6, '0'),
    threepl_id   TEXT NOT NULL REFERENCES threepls (id),
    brand_id     TEXT NOT NULL REFERENCES brands (id),
    ship_to_name TEXT NOT NULL,
    ship_to_city TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL,
    ship_by      TIMESTAMPTZ NOT NULL,
    -- held: a picker could not find enough, and the order waits for a person
    status       TEXT NOT NULL CHECK (status IN ('open', 'held', 'shipped')),
    shipped_at   TIMESTAMPTZ,
    carrier         TEXT,  -- set when shipped: the parcel carrier
    tracking_number TEXT,  -- and its tracking number
    delivered_at    TIMESTAMPTZ  -- set when the carrier reports it delivered
);

CREATE TABLE order_lines (
    order_number TEXT NOT NULL REFERENCES orders (order_number),
    sku          TEXT NOT NULL REFERENCES products (sku),
    qty          INTEGER NOT NULL CHECK (qty > 0),
    PRIMARY KEY (order_number, sku)
);

-- Damaged goods, found at the dock when a truck is unloaded, or reported by a customer
-- after delivery. One report per damaged SKU. The photos are the dock worker's or the
-- customer's written description of each photo (the demo has no real images).
CREATE TABLE damage_reports (
    damage_number  TEXT PRIMARY KEY
                   DEFAULT 'DMG-' || lpad(nextval('damage_number_seq')::TEXT, 6, '0'),
    threepl_id     TEXT NOT NULL REFERENCES threepls (id),
    brand_id       TEXT NOT NULL REFERENCES brands (id),
    source         TEXT NOT NULL CHECK (source IN ('receiving', 'delivery')),
    asn_number     TEXT REFERENCES asns (asn_number),
    receipt_number TEXT REFERENCES receipts (receipt_number),
    order_number   TEXT REFERENCES orders (order_number),
    carrier        TEXT NOT NULL,  -- who carried the goods when they were damaged, if anyone
    sku            TEXT NOT NULL REFERENCES products (sku),
    damaged_qty    INTEGER NOT NULL CHECK (damaged_qty > 0),
    reported_at    TIMESTAMPTZ NOT NULL,
    CHECK ((source = 'receiving') = (receipt_number IS NOT NULL)),
    CHECK ((source = 'delivery') = (order_number IS NOT NULL))
);

CREATE TABLE damage_photos (
    damage_number TEXT NOT NULL REFERENCES damage_reports (damage_number),
    photo_no      INTEGER NOT NULL CHECK (photo_no > 0),
    taken_by      TEXT NOT NULL CHECK (taken_by IN ('dock', 'customer')),
    caption       TEXT NOT NULL,  -- what the photo shows, in the photographer's words
    taken_at      TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (damage_number, photo_no)
);

-- Billing (the billing agent). Each brand's contract prices, in cents, and its two terms
-- that differ between brands (see catalog.RATE_CARDS).
CREATE TABLE rate_cards (
    brand_id                      TEXT PRIMARY KEY REFERENCES brands (id),
    threepl_id                    TEXT NOT NULL REFERENCES threepls (id),
    receiving_per_unit_cents      INTEGER NOT NULL CHECK (receiving_per_unit_cents >= 0),
    storage_per_pallet_week_cents INTEGER NOT NULL CHECK (storage_per_pallet_week_cents >= 0),
    pick_per_order_cents          INTEGER NOT NULL CHECK (pick_per_order_cents >= 0),
    pick_per_extra_unit_cents     INTEGER NOT NULL CHECK (pick_per_extra_unit_cents >= 0),
    bill_damaged_receiving        BOOLEAN NOT NULL,  -- false: damaged units are not charged
    free_pallets                  INTEGER NOT NULL CHECK (free_pallets >= 0)
);

-- The pallets each brand had in storage when its week closed; the storage charge's basis.
CREATE TABLE storage_snapshots (
    threepl_id TEXT NOT NULL REFERENCES threepls (id),
    brand_id   TEXT NOT NULL REFERENCES brands (id),
    taken_at   TIMESTAMPTZ NOT NULL,
    pallets    INTEGER NOT NULL CHECK (pallets >= 0),
    PRIMARY KEY (brand_id, taken_at)
);

-- One invoice per brand per week: activity from period_start up to (not including)
-- period_end. Made by the simulator, which sometimes plants a mistake in one line.
CREATE TABLE invoices (
    invoice_number TEXT PRIMARY KEY
                   DEFAULT 'INV-' || lpad(nextval('invoice_number_seq')::TEXT, 6, '0'),
    threepl_id     TEXT NOT NULL REFERENCES threepls (id),
    brand_id       TEXT NOT NULL REFERENCES brands (id),
    period_start   TIMESTAMPTZ NOT NULL,
    period_end     TIMESTAMPTZ NOT NULL CHECK (period_end > period_start),
    issued_at      TIMESTAMPTZ NOT NULL
);

-- One line per charge type. billed_orders lists the orders billed on the orders line (an
-- order listed twice was billed twice); empty for the other lines.
CREATE TABLE invoice_lines (
    invoice_number TEXT NOT NULL REFERENCES invoices (invoice_number),
    line_no        INTEGER NOT NULL CHECK (line_no > 0),
    charge_type    TEXT NOT NULL
                   CHECK (charge_type IN ('receiving', 'storage', 'orders', 'extra_units')),
    qty            INTEGER NOT NULL CHECK (qty >= 0),
    rate_cents     INTEGER NOT NULL CHECK (rate_cents >= 0),
    amount_cents   INTEGER NOT NULL CHECK (amount_cents = qty * rate_cents),
    billed_orders  TEXT[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (invoice_number, line_no),
    UNIQUE (invoice_number, charge_type)
);

-- A cycle count: someone counts one shelf and compares it with what the system expects.
-- Every count is kept, matching or not, so the history shows earlier misses at a shelf,
-- recounts, and stock found on the wrong shelf (expected 0 there, counted more).
CREATE TABLE cycle_counts (
    count_number TEXT PRIMARY KEY
                 DEFAULT 'CNT-' || lpad(nextval('count_number_seq')::TEXT, 6, '0'),
    threepl_id   TEXT NOT NULL REFERENCES threepls (id),
    brand_id     TEXT NOT NULL REFERENCES brands (id),
    sku          TEXT NOT NULL REFERENCES products (sku),
    location     TEXT NOT NULL,
    expected_qty INTEGER NOT NULL CHECK (expected_qty >= 0),  -- what the system said
    counted_qty  INTEGER NOT NULL CHECK (counted_qty >= 0),   -- what was on the shelf
    note         TEXT NOT NULL DEFAULT '',                    -- the counter's own words
    counted_at   TIMESTAMPTZ NOT NULL
);

-- A problem the warehouse system flags for someone to resolve. Dockhand's agents pick
-- these up: receiving shortages (since Phase 0), cycle count discrepancies and short
-- picks (Phase 2).
CREATE TABLE exceptions (
    exception_number TEXT PRIMARY KEY
                     DEFAULT 'EXC-' || lpad(nextval('exception_number_seq')::TEXT, 6, '0'),
    threepl_id       TEXT NOT NULL REFERENCES threepls (id),
    brand_id         TEXT NOT NULL REFERENCES brands (id),
    type             TEXT NOT NULL
                     CHECK (type IN ('receiving_shortage', 'cycle_count_discrepancy',
                                     'short_pick', 'damage', 'billing_dispute')),
    status           TEXT NOT NULL CHECK (status IN ('open', 'resolved')),
    asn_number       TEXT REFERENCES asns (asn_number),
    receipt_number   TEXT REFERENCES receipts (receipt_number),
    count_number     TEXT REFERENCES cycle_counts (count_number),
    order_number     TEXT REFERENCES orders (order_number),
    damage_number    TEXT REFERENCES damage_reports (damage_number),
    invoice_number   TEXT REFERENCES invoices (invoice_number),
    -- One entry per short line. Receiving: sku, expected_qty, received_qty, short_qty,
    -- short_value_cents. Cycle count: sku, location, expected_qty, counted_qty, short_qty,
    -- short_value_cents. Short pick: sku, location, ordered_qty, found_qty, short_qty,
    -- short_value_cents, picker_note. Damage: sku, damaged_qty, damaged_value_cents, source.
    -- Billing dispute: invoice_number, line_no, charge_type, billed_cents, complaint (the
    -- brand's words).
    details          JSONB NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL
);

-- A correction of the system's quantity on one shelf, made by an agent's create_adjustment
-- tool (component 7), on its own under the 3PL's limit or after a person approved it.
-- Each confirmed count is applied once at most (count_number is unique).
CREATE TABLE adjustments (
    adjustment_number TEXT PRIMARY KEY
                      DEFAULT 'ADJ-' || lpad(nextval('adjustment_number_seq')::TEXT, 6, '0'),
    threepl_id        TEXT NOT NULL REFERENCES threepls (id),
    brand_id          TEXT NOT NULL REFERENCES brands (id),
    sku               TEXT NOT NULL REFERENCES products (sku),
    location          TEXT NOT NULL,
    change_qty        INTEGER NOT NULL CHECK (change_qty <> 0),  -- negative: units removed
    on_hand_before    INTEGER NOT NULL,
    on_hand_after     INTEGER NOT NULL CHECK (on_hand_after >= 0),
    reason_code       TEXT NOT NULL CHECK (reason_code IN ('cycle_count', 'recount_confirmed')),
    count_number      TEXT NOT NULL UNIQUE REFERENCES cycle_counts (count_number),
    exception_number  TEXT NOT NULL REFERENCES exceptions (exception_number),
    approval_number   TEXT,  -- the person's approval it ran under; NULL: within the limit
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A request to count a shelf again, made by an agent's request_recount tool. The simulator
-- carries out open requests on its next step and records the new count here.
CREATE TABLE recount_requests (
    request_number   TEXT PRIMARY KEY
                     DEFAULT 'RCT-' || lpad(nextval('recount_number_seq')::TEXT, 6, '0'),
    threepl_id       TEXT NOT NULL REFERENCES threepls (id),
    brand_id         TEXT NOT NULL REFERENCES brands (id),
    sku              TEXT NOT NULL REFERENCES products (sku),
    location         TEXT NOT NULL,
    exception_number TEXT REFERENCES exceptions (exception_number),
    status           TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    count_number     TEXT REFERENCES cycle_counts (count_number),  -- the recount, once done
    requested_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Damaged units taken out of sellable stock by an agent's record_damage tool, and held
-- in quarantine until a person decides what happens to them. One per damage report.
CREATE TABLE damaged_goods (
    damage_number    TEXT PRIMARY KEY REFERENCES damage_reports (damage_number),
    threepl_id       TEXT NOT NULL REFERENCES threepls (id),
    brand_id         TEXT NOT NULL REFERENCES brands (id),
    sku              TEXT NOT NULL REFERENCES products (sku),
    location         TEXT NOT NULL,  -- the shelf whose quantity was reduced
    qty              INTEGER NOT NULL CHECK (qty > 0),
    on_hand_before   INTEGER NOT NULL,
    on_hand_after    INTEGER NOT NULL CHECK (on_hand_after >= 0),
    value_cents      INTEGER NOT NULL CHECK (value_cents >= 0),
    exception_number TEXT NOT NULL REFERENCES exceptions (exception_number),
    approval_number  TEXT,  -- the person's approval it ran under; NULL: within the limit
    recorded_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A claim against a carrier for damaged goods, filed by an agent's open_carrier_claim tool
-- after a person approved it. One per damage report.
CREATE TABLE carrier_claims (
    claim_number     TEXT PRIMARY KEY
                     DEFAULT 'CLM-' || lpad(nextval('claim_number_seq')::TEXT, 6, '0'),
    damage_number    TEXT NOT NULL UNIQUE REFERENCES damage_reports (damage_number),
    threepl_id       TEXT NOT NULL REFERENCES threepls (id),
    brand_id         TEXT NOT NULL REFERENCES brands (id),
    carrier          TEXT NOT NULL,
    amount_cents     INTEGER NOT NULL CHECK (amount_cents > 0),
    notes            TEXT NOT NULL,
    exception_number TEXT NOT NULL REFERENCES exceptions (exception_number),
    approval_number  TEXT NOT NULL,  -- always approved by a person first
    filed_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A credit to a brand for an invoice line billed too high, made by an agent's draft_credit
-- tool after a person approved it. The amount is the line's billed amount minus what the
-- harness re-prices from the activity and the rate card. One per invoice line.
CREATE TABLE credits (
    credit_number    TEXT PRIMARY KEY
                     DEFAULT 'CRN-' || lpad(nextval('credit_number_seq')::TEXT, 6, '0'),
    threepl_id       TEXT NOT NULL REFERENCES threepls (id),
    brand_id         TEXT NOT NULL REFERENCES brands (id),
    invoice_number   TEXT NOT NULL,
    line_no          INTEGER NOT NULL,
    billed_cents     INTEGER NOT NULL,
    correct_cents    INTEGER NOT NULL CHECK (correct_cents >= 0),
    amount_cents     INTEGER NOT NULL CHECK (amount_cents > 0
                                             AND amount_cents = billed_cents - correct_cents),
    reason           TEXT NOT NULL,
    exception_number TEXT NOT NULL REFERENCES exceptions (exception_number),
    approval_number  TEXT NOT NULL,  -- always approved by a person first
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (invoice_number, line_no) REFERENCES invoice_lines (invoice_number, line_no),
    UNIQUE (invoice_number, line_no)
);

-- Free-text messages for the 3PL (component 10): notes from floor staff and emails from
-- brands. Nobody has sorted them; the supervisor agent reads each one and routes it to a
-- specialist working an open exception, or to a person. A brand's message always carries
-- its brand. A floor staff note may not: staff talk about shelves and orders, not brands.
-- How each message was routed is Dockhand's record (dockhand.message_routes).
CREATE TABLE messages (
    message_number TEXT PRIMARY KEY
                   DEFAULT 'MSG-' || lpad(nextval('message_number_seq')::TEXT, 6, '0'),
    threepl_id     TEXT NOT NULL REFERENCES threepls (id),
    brand_id       TEXT REFERENCES brands (id),
    sender         TEXT NOT NULL CHECK (sender IN ('floor_staff', 'brand')),
    body           TEXT NOT NULL,
    received_at    TIMESTAMPTZ NOT NULL,  -- simulated time
    -- Where it came from: the simulator's inbox (emails and floor notes), or a brand user's
    -- question in the brand portal (decision 0022), with who asked and when (real time,
    -- for the portal's daily limit)
    source         TEXT NOT NULL DEFAULT 'simulator' CHECK (source IN ('simulator', 'portal')),
    asked_by       TEXT,
    asked_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (sender = 'floor_staff' OR brand_id IS NOT NULL),
    CHECK (source = 'simulator' OR (sender = 'brand' AND asked_by IS NOT NULL))
);

-- The simulator's clock. One row. Simulated time moves one hour per step, so a restarted
-- simulator carries on from where it stopped. reset_at is the real time the warehouse was
-- last reset: numbers (EXC-000001...) start again then, so Dockhand's records from before
-- it are about a different warehouse, and the briefing leaves them out (decision 0018).
CREATE TABLE simulator_clock (
    id       INTEGER PRIMARY KEY CHECK (id = 1),
    sim_time TIMESTAMPTZ NOT NULL,
    steps    INTEGER NOT NULL,
    reset_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The database user Dockhand's agent tools log in as (least privilege).
--
-- It can read only the tables and columns the agents' tools need, and nothing else: not
-- the customer's name on an order, and no writes anywhere. The
-- connection is also opened read-only (db.py).
-- Roles belong to the whole PostgreSQL server, not to this schema, so the role is created
-- once and its permissions are granted again on every reset.
--
-- The password is for local development only, like the one in docker-compose.yml. A hosted
-- deployment creates this role with a password from its secrets store.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_agent') THEN
        CREATE ROLE dockhand_agent LOGIN PASSWORD 'dockhand_agent';
    END IF;
END
$$;

GRANT USAGE ON SCHEMA warehouse TO dockhand_agent;
-- The 3PL's name (its only other column is the id). The harness fills it into the agent's
-- instructions when a run starts; no tool reads it.
GRANT SELECT ON threepls TO dockhand_agent;
GRANT SELECT ON brands, products, asns, asn_lines, receipts, receipt_lines, exceptions,
    inventory, cycle_counts, order_lines
    TO dockhand_agent;
-- Orders column by column: every column except ship_to_name. Solving a short pick does not
-- need the customer's name, so the agent's user cannot read it, whatever it is told.
GRANT SELECT (order_number, threepl_id, brand_id, ship_to_city, created_at, ship_by, status,
              shipped_at, carrier, tracking_number, delivered_at)
    ON orders TO dockhand_agent;
-- The agent can see what it and others did: adjustments made and recounts requested
GRANT SELECT ON adjustments, recount_requests TO dockhand_agent;
-- The supervisor reads messages (component 10)
GRANT SELECT ON messages TO dockhand_agent;
-- The damage agent reads damage reports and photos, and what was recorded and claimed
GRANT SELECT ON damage_reports, damage_photos, damaged_goods, carrier_claims TO dockhand_agent;
-- The billing agent: contracts, storage counts, invoices and the credits made
GRANT SELECT ON rate_cards, storage_snapshots, invoices, invoice_lines, credits
    TO dockhand_agent;
-- The briefing agent: the simulated time, to say how old things are (decision 0018)
GRANT SELECT ON simulator_clock TO dockhand_agent;

-- The database user for tools that change the warehouse (component 7, decision 0010).
--
-- It can add adjustments and recount requests, and change one column, inventory.on_hand.
-- Nothing else: no deletes, no other columns, no orders, no customer names. It reads only
-- what those tools check before writing. The read-only agent user stays read-only; the
-- permission hook decides whether a tool may run, and this user limits what it can do if it
-- does.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_actor') THEN
        CREATE ROLE dockhand_actor LOGIN PASSWORD 'dockhand_actor';
    END IF;
END
$$;

GRANT USAGE ON SCHEMA warehouse TO dockhand_actor;
GRANT SELECT ON products, exceptions, cycle_counts, inventory, adjustments, recount_requests
    TO dockhand_actor;
GRANT INSERT ON adjustments, recount_requests TO dockhand_actor;
GRANT UPDATE (on_hand) ON inventory TO dockhand_actor;
GRANT USAGE ON SEQUENCE adjustment_number_seq, recount_number_seq TO dockhand_actor;
-- The damage agent's tools: take damaged units out of stock, and file a carrier claim
GRANT SELECT ON damage_reports, damaged_goods, carrier_claims TO dockhand_actor;
GRANT INSERT ON damaged_goods, carrier_claims TO dockhand_actor;
GRANT USAGE ON SEQUENCE claim_number_seq TO dockhand_actor;
-- The billing agent's draft_credit re-prices an invoice line from the week's activity, so
-- it reads what that needs (orders column by column, never the customer's name), and can
-- only add credits: never change an invoice or a credit.
GRANT SELECT ON receipts, receipt_lines, order_lines, rate_cards, storage_snapshots,
    invoices, invoice_lines, credits TO dockhand_actor;
GRANT SELECT (order_number, threepl_id, brand_id, status, shipped_at) ON orders
    TO dockhand_actor;
GRANT INSERT ON credits TO dockhand_actor;
GRANT USAGE ON SEQUENCE credit_number_seq TO dockhand_actor;
-- The brand support agent's escalate and send_reply check that the message they act on is
-- a brand's message, of the run's brand, before adding a row to Dockhand's own tables
-- (messages/schema.sql)
GRANT SELECT ON messages TO dockhand_actor;

-- Tenant walls for the web app (Phase 5, decision 0019).
--
-- The web app's data queries log in as dockhand_web. Before each request's queries, the app
-- sets two values for that transaction only, from the signed-in user's session (never from
-- the request): dockhand.threepl_id, and dockhand.brand_id, which is the user's brand or
-- '*' for the 3PL's own staff. Row-level security then hides every row that is not that
-- 3PL's, and for a brand user every row that is not that brand's, even if a query forgets
-- to filter. A missing value matches nothing, so a request that never set its scope sees no
-- rows at all.
--
-- The agents' users keep seeing every row (policy harness_scoped): the harness gives each
-- run its 3PL and brand, and every tool filters by them. Giving agent connections their own
-- wall is a later step. The development user owns the tables, so it is not affected.
-- The web user and the function the policies call are in tenancy.sql, created before
-- this file runs.

ALTER TABLE threepls ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON threepls TO dockhand_agent, dockhand_actor USING (true);
CREATE POLICY web_tenant_wall ON threepls FOR SELECT TO dockhand_web
    USING (id = current_setting('dockhand.threepl_id', true));

ALTER TABLE brands ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON brands TO dockhand_agent, dockhand_actor USING (true);
CREATE POLICY web_tenant_wall ON brands FOR SELECT TO dockhand_web
    USING (tenancy.web_can_see(threepl_id, id));

-- Every table with threepl_id and brand_id gets the same two policies. The list is written
-- out so that a new table is walled on purpose; a test checks that none is missed.
DO $$
DECLARE
    walled TEXT;
BEGIN
    FOREACH walled IN ARRAY ARRAY[
        'products', 'inventory', 'asns', 'receipts', 'orders', 'damage_reports',
        'rate_cards', 'storage_snapshots', 'invoices', 'cycle_counts', 'exceptions',
        'adjustments', 'recount_requests', 'damaged_goods', 'carrier_claims', 'credits',
        'messages'
    ]
    LOOP
        EXECUTE format('ALTER TABLE warehouse.%I ENABLE ROW LEVEL SECURITY', walled);
        EXECUTE format(
            'CREATE POLICY harness_scoped ON warehouse.%I TO dockhand_agent, dockhand_actor '
            'USING (true) WITH CHECK (true)', walled);
        EXECUTE format(
            'CREATE POLICY web_tenant_wall ON warehouse.%I FOR SELECT TO dockhand_web '
            'USING (tenancy.web_can_see(threepl_id, brand_id))', walled);
    END LOOP;
END
$$;

-- What the web app may read so far: read only, and only the tables step 1 shows. Each
-- later step grants what its pages need. Line tables (asn_lines, order_lines...) have no
-- 3PL column of their own and get their wall when a page needs them.
GRANT USAGE ON SCHEMA warehouse TO dockhand_web;
GRANT SELECT ON threepls, brands, products, inventory, exceptions TO dockhand_web;
-- The simulated time and when the warehouse was last reset: no tenant's data, so no wall.
-- The console counts only Dockhand records from after the reset (decision 0018).
GRANT SELECT ON simulator_clock TO dockhand_web;

-- The brand portal (Phase 5 step 3a, decision 0022): a brand's own orders and invoices.
--
-- Orders are granted column by column without the customer's name (ship_to_name), the same
-- rule the agents follow. Credits without the agent's reason or the approval: the portal
-- shows how much was credited on which line. The two line tables have no 3PL or brand
-- column, so their wall goes through the row they belong to: a line is visible when its
-- order or invoice is, and that row's own wall decides.
GRANT SELECT (order_number, threepl_id, brand_id, ship_to_city, created_at, ship_by, status,
              shipped_at, carrier, tracking_number, delivered_at) ON orders TO dockhand_web;
GRANT SELECT ON order_lines, invoices, invoice_lines TO dockhand_web;
GRANT SELECT (credit_number, threepl_id, brand_id, invoice_number, line_no, amount_cents,
              created_at) ON credits TO dockhand_web;

ALTER TABLE order_lines ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON order_lines TO dockhand_agent, dockhand_actor USING (true);
CREATE POLICY web_tenant_wall ON order_lines FOR SELECT TO dockhand_web
    USING (EXISTS (SELECT FROM orders o WHERE o.order_number = order_lines.order_number));

ALTER TABLE invoice_lines ENABLE ROW LEVEL SECURITY;
CREATE POLICY harness_scoped ON invoice_lines TO dockhand_agent, dockhand_actor USING (true);
CREATE POLICY web_tenant_wall ON invoice_lines FOR SELECT TO dockhand_web
    USING (EXISTS (SELECT FROM invoices i WHERE i.invoice_number = invoice_lines.invoice_number));

-- Questions from the brand portal (Phase 5 step 3b, decision 0022).
--
-- A brand user's question is a message like the brand emails the simulator writes, so the
-- supervisor and brand support work it the same way. The portal adds it as
-- dockhand_portal, which can add a message and nothing else: only for the signed-in brand
-- (never as staff, never for another brand), only as a portal question, 1 to 1,000
-- characters, and at most 10 per brand in a day. The API also allows at most 3 waiting for
-- an answer (api/portal.py); the daily limit here is the backstop on cost. asked_at is
-- not granted, so its default, the database's own time, cannot be faked.
GRANT USAGE ON SCHEMA warehouse TO dockhand_portal;
GRANT SELECT (id, sim_time) ON simulator_clock TO dockhand_portal;
GRANT SELECT (message_number, threepl_id, brand_id, source, asked_at) ON messages
    TO dockhand_portal;
GRANT INSERT (threepl_id, brand_id, sender, body, received_at, source, asked_by) ON messages
    TO dockhand_portal;
GRANT USAGE ON SEQUENCE message_number_seq TO dockhand_portal;

CREATE POLICY portal_reads_own ON messages FOR SELECT TO dockhand_portal
    USING (tenancy.web_can_see(threepl_id, brand_id));
CREATE POLICY ask_own_brand ON messages FOR INSERT TO dockhand_portal
    WITH CHECK (
        sender = 'brand' AND source = 'portal'
        AND brand_id = current_setting('dockhand.brand_id', true)
        AND tenancy.web_can_see(threepl_id, brand_id)
        AND length(body) BETWEEN 1 AND 1000
        AND (SELECT count(*) FROM messages asked
             WHERE asked.threepl_id = messages.threepl_id
               AND asked.brand_id = messages.brand_id
               AND asked.source = 'portal'
               AND asked.asked_at > now() - interval '1 day') < 10
    );

-- The portal shows a brand its own messages, emails and portal questions alike
GRANT SELECT ON messages TO dockhand_web;

-- Tenant admin (Phase 5 step 4, decision 0023): the admin desk lists its own 3PL's brands,
-- to give a brand user a brand. The users table's policies check the same thing.
GRANT USAGE ON SCHEMA warehouse TO dockhand_admin;
GRANT SELECT (id, threepl_id, name) ON brands TO dockhand_admin;
CREATE POLICY admin_reads_brands ON brands FOR SELECT TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true));
