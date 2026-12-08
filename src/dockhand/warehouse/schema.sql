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
    id                     TEXT PRIMARY KEY,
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

-- Advance ship notice: the supplier's "here is what we are sending" before the truck arrives.
CREATE TABLE asns (
    asn_number  TEXT PRIMARY KEY
                DEFAULT 'ASN-' || lpad(nextval('asn_number_seq')::TEXT, 6, '0'),
    threepl_id  TEXT NOT NULL REFERENCES threepls (id),
    brand_id    TEXT NOT NULL REFERENCES brands (id),
    supplier    TEXT NOT NULL,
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
    shipped_at   TIMESTAMPTZ
);

CREATE TABLE order_lines (
    order_number TEXT NOT NULL REFERENCES orders (order_number),
    sku          TEXT NOT NULL REFERENCES products (sku),
    qty          INTEGER NOT NULL CHECK (qty > 0),
    PRIMARY KEY (order_number, sku)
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
                                     'short_pick')),
    status           TEXT NOT NULL CHECK (status IN ('open', 'resolved')),
    asn_number       TEXT REFERENCES asns (asn_number),
    receipt_number   TEXT REFERENCES receipts (receipt_number),
    count_number     TEXT REFERENCES cycle_counts (count_number),
    order_number     TEXT REFERENCES orders (order_number),
    -- One entry per short line. Receiving: sku, expected_qty, received_qty, short_qty,
    -- short_value_cents. Cycle count: sku, location, expected_qty, counted_qty, short_qty,
    -- short_value_cents. Short pick: sku, location, ordered_qty, found_qty, short_qty,
    -- short_value_cents, picker_note.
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
    received_at    TIMESTAMPTZ NOT NULL,
    CHECK (sender = 'floor_staff' OR brand_id IS NOT NULL)
);

-- The simulator's clock. One row. Simulated time moves one hour per step, so a restarted
-- simulator carries on from where it stopped.
CREATE TABLE simulator_clock (
    id       INTEGER PRIMARY KEY CHECK (id = 1),
    sim_time TIMESTAMPTZ NOT NULL,
    steps    INTEGER NOT NULL
);

-- The database user Dockhand's agent tools log in as (least privilege).
--
-- It can read only the tables and columns the agents' tools need, and nothing else: not
-- the customer's name on an order, not the simulator's clock, and no writes anywhere. The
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
GRANT SELECT ON brands, products, asns, asn_lines, receipts, receipt_lines, exceptions,
    inventory, cycle_counts, order_lines
    TO dockhand_agent;
-- Orders column by column: every column except ship_to_name. Solving a short pick does not
-- need the customer's name, so the agent's user cannot read it, whatever it is told.
GRANT SELECT (order_number, threepl_id, brand_id, ship_to_city, created_at, ship_by, status,
              shipped_at)
    ON orders TO dockhand_agent;
-- The agent can see what it and others did: adjustments made and recounts requested
GRANT SELECT ON adjustments, recount_requests TO dockhand_agent;
-- The supervisor reads messages (component 10)
GRANT SELECT ON messages TO dockhand_agent;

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
