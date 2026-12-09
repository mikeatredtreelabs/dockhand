-- Dockhand's accounts: who can sign in, to which 3PL and brand, with which role, and their
-- sessions (Phase 5, decision 0019).
--
-- They live in their own schema, "accounts", so resetting the warehouse or the run ledger
-- never deletes anyone's login. threepl_id and brand_id are plain text, not foreign keys:
-- a warehouse reset drops and recreates the warehouse tables, which would drop the keys.
-- The code that adds a user checks that its 3PL and brand exist.
--
-- Running this file deletes every user and session.

-- The login desk: the only database user that can read password hashes. It checks a
-- password, opens and closes sessions, and records sign-in attempts. It cannot read any
-- warehouse data. The web app's data queries use dockhand_web instead, which cannot read
-- this schema at all. The password is for local development only.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dockhand_auth') THEN
        CREATE ROLE dockhand_auth LOGIN PASSWORD 'dockhand_auth';
    END IF;
END
$$;

DROP SCHEMA IF EXISTS accounts CASCADE;
CREATE SCHEMA accounts;

CREATE SEQUENCE accounts.user_number_seq;

-- One person who can sign in. 3PL staff have no brand; a brand user always has one.
CREATE TABLE accounts.users (
    user_number   TEXT PRIMARY KEY
                  DEFAULT 'USR-' || lpad(nextval('accounts.user_number_seq')::TEXT, 6, '0'),
    -- Stored lowercase, so Mike@x.com and mike@x.com are the same account
    email         TEXT NOT NULL UNIQUE CHECK (email = lower(email) AND email LIKE '%_@_%'),
    name          TEXT NOT NULL,
    -- argon2id hash, with its own random salt and settings (passwords.py). Never the password.
    password_hash TEXT NOT NULL,
    threepl_id    TEXT NOT NULL,
    brand_id      TEXT,
    role          TEXT NOT NULL CHECK (role IN ('admin', 'supervisor', 'account_manager',
                                                'viewer', 'brand_user')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    disabled_at   TIMESTAMPTZ,  -- set to stop someone signing in; their sessions end too
    CHECK ((role = 'brand_user') = (brand_id IS NOT NULL))
);

-- A signed-in browser. The browser holds a random token in a cookie; only its SHA-256
-- fingerprint is stored here, so someone who reads this table cannot use the sessions.
CREATE TABLE accounts.sessions (
    token_hash   TEXT PRIMARY KEY,
    user_number  TEXT NOT NULL REFERENCES accounts.users (user_number),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at   TIMESTAMPTZ NOT NULL,  -- signed out at this time, however active
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),  -- signed out after a long idle time
    ended_at     TIMESTAMPTZ  -- set when the person signs out
);

-- Every sign-in attempt, kept for the lockout and as a record. The email is whatever was
-- typed (lowercased), so attempts on emails that have no account count too, and the lockout
-- does not reveal which emails exist.
CREATE TABLE accounts.login_attempts (
    email        TEXT NOT NULL,
    succeeded    BOOLEAN NOT NULL,
    attempted_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX login_attempts_by_email ON accounts.login_attempts (email, attempted_at);

GRANT USAGE ON SCHEMA accounts TO dockhand_auth;
GRANT SELECT ON accounts.users TO dockhand_auth;
GRANT SELECT, INSERT ON accounts.sessions TO dockhand_auth;
-- Only the two columns that end or refresh a session; a session can never be moved to
-- another user or given a later expiry
GRANT UPDATE (last_seen_at, ended_at) ON accounts.sessions TO dockhand_auth;
GRANT SELECT, INSERT ON accounts.login_attempts TO dockhand_auth;
