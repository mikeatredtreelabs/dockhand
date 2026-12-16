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
    -- A temporary password from tenant admin must be replaced at the next sign-in; until
    -- then the API refuses everything but changing it (decision 0023)
    must_change_password BOOLEAN NOT NULL DEFAULT false,
    -- Counts password changes. A session works only under the version it was opened with,
    -- so a new password ends every older session. A counter, not a time: a server clock
    -- can step backwards, and a time comparison would then end brand-new sessions.
    password_version INTEGER NOT NULL DEFAULT 1,
    CHECK ((role = 'brand_user') = (brand_id IS NOT NULL))
);

-- A signed-in browser. The browser holds a random token in a cookie; only its SHA-256
-- fingerprint is stored here, so someone who reads this table cannot use the sessions.
CREATE TABLE accounts.sessions (
    token_hash   TEXT PRIMARY KEY,
    user_number  TEXT NOT NULL REFERENCES accounts.users (user_number),
    password_version INTEGER NOT NULL,  -- the user's password version at sign-in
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
-- Changing a password: the hash, the must-change flag, and the password version
GRANT UPDATE (password_hash, must_change_password, password_version) ON accounts.users
    TO dockhand_auth;

-- Tenant admin (Phase 5 step 4, decision 0023).
--
-- Every change an admin makes, kept for good: who, what, from what, to what, when. Added in
-- the same transaction as the change; never changed or deleted. A password is never
-- written here, only that a new temporary one was issued.
CREATE SEQUENCE accounts.admin_change_number_seq;
CREATE TABLE accounts.admin_changes (
    change_number TEXT PRIMARY KEY
                  DEFAULT 'ADM-' || lpad(nextval('accounts.admin_change_number_seq')::TEXT, 6,
                                         '0'),
    threepl_id    TEXT NOT NULL,
    changed_by    TEXT NOT NULL CHECK (changed_by <> ''),  -- name (USR-...) from the login
    subject       TEXT NOT NULL,  -- what was changed: a user number, or a setting's name
    field         TEXT NOT NULL,  -- for example "role", "login", "added"
    old_value     TEXT,
    new_value     TEXT,
    changed_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX admin_changes_by_threepl ON accounts.admin_changes (threepl_id, changed_at);

-- The admin desk, dockhand_admin, works on the signed-in admin's 3PL only. The API sets
-- dockhand.threepl_id and dockhand.user_number for each request's transaction, from the
-- session. Row-level security then lets the desk see and add only that 3PL's users, and
-- change only other people: no admin can change, disable or demote their own login, so a
-- 3PL always keeps at least one admin. It can never read a password hash, and can set only
-- a new one (a temporary password, which must then be changed).
ALTER TABLE accounts.users ENABLE ROW LEVEL SECURITY;
CREATE POLICY login_desk ON accounts.users TO dockhand_auth USING (true) WITH CHECK (true);
CREATE POLICY admin_reads_own ON accounts.users FOR SELECT TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true));
CREATE POLICY admin_adds_own ON accounts.users FOR INSERT TO dockhand_admin
    WITH CHECK (
        threepl_id = current_setting('dockhand.threepl_id', true)
        AND must_change_password
        AND tenancy.brand_belongs(brand_id, threepl_id)
    );
CREATE POLICY admin_changes_others ON accounts.users FOR UPDATE TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true)
           AND user_number <> current_setting('dockhand.user_number', true))
    WITH CHECK (
        threepl_id = current_setting('dockhand.threepl_id', true)
        AND tenancy.brand_belongs(brand_id, threepl_id)
    );

ALTER TABLE accounts.admin_changes ENABLE ROW LEVEL SECURITY;
CREATE POLICY admin_own_changes ON accounts.admin_changes TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true))
    WITH CHECK (threepl_id = current_setting('dockhand.threepl_id', true));

GRANT USAGE ON SCHEMA accounts TO dockhand_admin;
GRANT SELECT (user_number, email, name, threepl_id, brand_id, role, created_at, disabled_at,
              must_change_password, password_version) ON accounts.users TO dockhand_admin;
GRANT INSERT (email, name, password_hash, threepl_id, brand_id, role, must_change_password)
    ON accounts.users TO dockhand_admin;
GRANT UPDATE (role, brand_id, disabled_at, password_hash, must_change_password,
              password_version) ON accounts.users TO dockhand_admin;
GRANT USAGE ON SEQUENCE accounts.user_number_seq TO dockhand_admin;
GRANT SELECT, INSERT ON accounts.admin_changes TO dockhand_admin;
GRANT USAGE ON SEQUENCE accounts.admin_change_number_seq TO dockhand_admin;

-- Personal access tokens for the MCP server (Phase 6, decision 0030).
--
-- A token lets a person's AI assistant (for example Claude Code) call Dockhand's MCP server
-- as that person: same role, same 3PL, same brand. Like a session, only the token's SHA-256
-- fingerprint is stored; the token itself is shown once, when it is made. A token stops
-- working when it expires, is revoked, its user is disabled, or the user's password changes
-- (password_version, as for sessions). Made and revoked by the person on the console's
-- Tokens page or the portal's (decision 0031), or from the command line
-- (python -m dockhand.accounts token ...), as the development user.
CREATE SEQUENCE accounts.access_token_number_seq;
CREATE TABLE accounts.access_tokens (
    token_number     TEXT PRIMARY KEY
                     DEFAULT 'TOK-' || lpad(nextval('accounts.access_token_number_seq')::TEXT, 6,
                                            '0'),
    token_hash       TEXT NOT NULL UNIQUE,
    user_number      TEXT NOT NULL REFERENCES accounts.users (user_number),
    label            TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 100),  -- "my laptop"
    password_version INTEGER NOT NULL,  -- the user's password version when it was made
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at       TIMESTAMPTZ NOT NULL,
    last_used_at     TIMESTAMPTZ,
    revoked_at       TIMESTAMPTZ,
    revoked_by       TEXT,  -- who revoked it: a user number, or "command line"
    CHECK (expires_at > created_at),
    -- The longest a token may last (tokens.py: MAX_LIFETIME), whoever makes it
    CHECK (expires_at <= created_at + interval '90 days')
);

-- Every MCP tool call, kept for good: who, which token, which tool, its inputs, and how it
-- ended. Never the token. Added by the login desk, which already records sign-in attempts.
CREATE TABLE accounts.mcp_calls (
    user_number  TEXT NOT NULL,
    token_number TEXT NOT NULL,
    threepl_id   TEXT NOT NULL,
    tool         TEXT NOT NULL,
    inputs       JSONB NOT NULL,
    -- limited: refused because the token used up its calls (tokens.py: call limits)
    outcome      TEXT NOT NULL CHECK (outcome IN ('ok', 'not_found', 'refused', 'error',
                                                  'limited')),
    called_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX mcp_calls_by_threepl ON accounts.mcp_calls (threepl_id, called_at);
CREATE INDEX mcp_calls_by_token ON accounts.mcp_calls (token_number, called_at);

GRANT SELECT ON accounts.access_tokens TO dockhand_auth;
-- Only the time it was last used; a token can never be moved, extended or un-revoked
GRANT UPDATE (last_used_at) ON accounts.access_tokens TO dockhand_auth;
GRANT INSERT ON accounts.mcp_calls TO dockhand_auth;
-- To count a token's recent calls for its limits: only which token and when, never the
-- person, the tool or its inputs
GRANT SELECT (token_number, outcome, called_at) ON accounts.mcp_calls TO dockhand_auth;

-- The Tokens pages (decision 0031).
--
-- Anyone signed in can make, see and revoke their own tokens. That runs as the login desk,
-- which already checks tokens and passwords; the API asks for the person's password before
-- it makes a token, and only ever passes the signed-in person's user number.
GRANT INSERT (token_hash, user_number, label, password_version, expires_at)
    ON accounts.access_tokens TO dockhand_auth;
GRANT USAGE ON SEQUENCE accounts.access_token_number_seq TO dockhand_auth;
GRANT UPDATE (revoked_at, revoked_by) ON accounts.access_tokens TO dockhand_auth;

-- A 3PL's admins see and revoke the tokens of their own 3PL's people, and read their 3PL's
-- MCP call log, through the admin desk. Row-level security holds the desk to the 3PL set
-- for the request; the desk can never read a token's fingerprint.
ALTER TABLE accounts.access_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY login_desk ON accounts.access_tokens TO dockhand_auth USING (true)
    WITH CHECK (true);
CREATE POLICY admin_reads_own ON accounts.access_tokens FOR SELECT TO dockhand_admin
    USING (EXISTS (SELECT 1 FROM accounts.users u
                   WHERE u.user_number = access_tokens.user_number
                     AND u.threepl_id = current_setting('dockhand.threepl_id', true)));
CREATE POLICY admin_revokes_own ON accounts.access_tokens FOR UPDATE TO dockhand_admin
    USING (EXISTS (SELECT 1 FROM accounts.users u
                   WHERE u.user_number = access_tokens.user_number
                     AND u.threepl_id = current_setting('dockhand.threepl_id', true)));
GRANT SELECT (token_number, user_number, label, created_at, expires_at, last_used_at,
              revoked_at, revoked_by) ON accounts.access_tokens TO dockhand_admin;
GRANT UPDATE (revoked_at, revoked_by) ON accounts.access_tokens TO dockhand_admin;

ALTER TABLE accounts.mcp_calls ENABLE ROW LEVEL SECURITY;
CREATE POLICY login_desk ON accounts.mcp_calls TO dockhand_auth USING (true) WITH CHECK (true);
CREATE POLICY admin_reads_own ON accounts.mcp_calls FOR SELECT TO dockhand_admin
    USING (threepl_id = current_setting('dockhand.threepl_id', true));
GRANT SELECT (user_number, token_number, threepl_id, tool, inputs, outcome, called_at)
    ON accounts.mcp_calls TO dockhand_admin;

-- Revoking is for good, whoever does it: once a token is revoked, the time and who did it
-- can never change, so a revoked token can never work again. A new revocation is always
-- stamped with the database's own time.
CREATE FUNCTION accounts.keep_revocation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL THEN
        IF NEW.revoked_at IS DISTINCT FROM OLD.revoked_at
           OR NEW.revoked_by IS DISTINCT FROM OLD.revoked_by THEN
            RAISE EXCEPTION 'token % is already revoked', OLD.token_number;
        END IF;
    ELSIF NEW.revoked_at IS NOT NULL THEN
        NEW.revoked_at := now();
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER keep_revocation BEFORE UPDATE ON accounts.access_tokens
    FOR EACH ROW EXECUTE FUNCTION accounts.keep_revocation();
