-- The MCP server's accounts tables (Phase 6, decisions 0030 and 0031): personal access
-- tokens, the log of MCP tool calls, and OAuth.
--
-- Kept apart from schema.sql so these tables alone can be added to a database that already
-- has users, such as the hosted demo's (python -m dockhand.hosting mcp-tables). Runs right
-- after schema.sql on a reset. Running it deletes every token, OAuth connection and logged
-- call, never a user.

DROP TABLE IF EXISTS accounts.oauth_tokens, accounts.oauth_grants, accounts.oauth_clients,
    accounts.mcp_calls, accounts.access_tokens CASCADE;
DROP SEQUENCE IF EXISTS accounts.access_token_number_seq, accounts.oauth_grant_number_seq;
DROP FUNCTION IF EXISTS accounts.keep_revocation() CASCADE;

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

-- Revoking is for good, whoever does it: once a token (or an OAuth connection, below) is
-- revoked, the time and who did it can never change, so it can never work again. A new
-- revocation is always stamped with the database's own time.
CREATE FUNCTION accounts.keep_revocation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL THEN
        IF NEW.revoked_at IS DISTINCT FROM OLD.revoked_at
           OR NEW.revoked_by IS DISTINCT FROM OLD.revoked_by THEN
            RAISE EXCEPTION 'already revoked (%)', TG_TABLE_NAME;
        END IF;
    ELSIF NEW.revoked_at IS NOT NULL THEN
        NEW.revoked_at := now();
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER keep_revocation BEFORE UPDATE ON accounts.access_tokens
    FOR EACH ROW EXECUTE FUNCTION accounts.keep_revocation();

-- OAuth (decision 0031): Dockhand is its own authorization server, so an assistant such as
-- Claude connects by sending the person to Dockhand to sign in and click Allow, instead of
-- the person copying a token. The MCP library supplies the standard addresses (/register,
-- /authorize, /token, /revoke); these tables are where Dockhand keeps what they hand out
-- (mcp/oauth.py and accounts/oauth.py). Everything here goes through the login desk;
-- admins see and revoke their 3PL's connections through the admin desk.
--
-- An app that registered itself (dynamic client registration). Anyone can register, so a
-- registration proves nothing about who the app is; the Allow page shows its name and the
-- address it will send the person back to, and registrations are capped per hour.
CREATE TABLE accounts.oauth_clients (
    client_id     TEXT PRIMARY KEY CHECK (length(client_id) BETWEEN 1 AND 100),
    client_name   TEXT NOT NULL CHECK (length(client_name) BETWEEN 1 AND 100),
    redirect_uris TEXT[] NOT NULL CHECK (cardinality(redirect_uris) BETWEEN 1 AND 5),
    registered_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX oauth_clients_by_time ON accounts.oauth_clients (registered_at);

-- A connection: one app allowed to read Dockhand as one person. It starts as a request when
-- the app sends the person to /authorize, and becomes a connection when they click Allow.
-- Like a personal access token it stops when revoked, when the person's login is turned
-- off, or when their password changes (password_version). Its CON- number stands in for a
-- token number in the call log and the call limits, so the limits hold across the hourly
-- access tokens.
CREATE SEQUENCE accounts.oauth_grant_number_seq;
CREATE TABLE accounts.oauth_grants (
    grant_number     TEXT PRIMARY KEY
                     DEFAULT 'CON-' || lpad(nextval('accounts.oauth_grant_number_seq')::TEXT, 6,
                                            '0'),
    request_hash     TEXT NOT NULL UNIQUE,  -- fingerprint of the key in the Allow page's address
    client_id        TEXT NOT NULL REFERENCES accounts.oauth_clients (client_id),
    redirect_uri     TEXT NOT NULL CHECK (length(redirect_uri) <= 500),
    redirect_uri_explicit BOOLEAN NOT NULL,
    code_challenge   TEXT NOT NULL CHECK (length(code_challenge) BETWEEN 43 AND 128),  -- PKCE
    state            TEXT CHECK (length(state) <= 500),
    scopes           TEXT[] NOT NULL,
    resource         TEXT NOT NULL,  -- the MCP server's address; tokens work only there
    requested_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_number      TEXT REFERENCES accounts.users (user_number),
    password_version INTEGER,
    decision         TEXT CHECK (decision IN ('allowed', 'denied')),
    decided_at       TIMESTAMPTZ,
    last_used_at     TIMESTAMPTZ,
    revoked_at       TIMESTAMPTZ,
    revoked_by       TEXT,
    CHECK (decision IS DISTINCT FROM 'allowed'
           OR (user_number IS NOT NULL AND password_version IS NOT NULL))
);
CREATE INDEX oauth_grants_by_user ON accounts.oauth_grants (user_number);
CREATE INDEX oauth_grants_by_time ON accounts.oauth_grants (requested_at);

-- What a connection hands out, each stored only as its fingerprint: a code (works once,
-- for 5 minutes, swapped for the first keys), access tokens (1 hour) and refresh tokens
-- (30 days, each works once and is replaced when used).
CREATE TABLE accounts.oauth_tokens (
    token_hash   TEXT PRIMARY KEY,
    grant_number TEXT NOT NULL REFERENCES accounts.oauth_grants (grant_number),
    kind         TEXT NOT NULL CHECK (kind IN ('code', 'access', 'refresh')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at   TIMESTAMPTZ NOT NULL,
    used_at      TIMESTAMPTZ,  -- a code or refresh token, once swapped
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '30 days')
);
CREATE INDEX oauth_tokens_by_grant ON accounts.oauth_tokens (grant_number);

-- Once a person has decided, the decision, who made it and when can never change.
CREATE FUNCTION accounts.keep_decision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.decision IS NOT NULL AND (NEW.decision IS DISTINCT FROM OLD.decision
            OR NEW.user_number IS DISTINCT FROM OLD.user_number
            OR NEW.password_version IS DISTINCT FROM OLD.password_version
            OR NEW.decided_at IS DISTINCT FROM OLD.decided_at) THEN
        RAISE EXCEPTION 'connection % is already decided', OLD.grant_number;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER keep_decision BEFORE UPDATE ON accounts.oauth_grants
    FOR EACH ROW EXECUTE FUNCTION accounts.keep_decision();
CREATE TRIGGER keep_revocation BEFORE UPDATE ON accounts.oauth_grants
    FOR EACH ROW EXECUTE FUNCTION accounts.keep_revocation();

ALTER TABLE accounts.oauth_clients ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounts.oauth_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounts.oauth_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY login_desk ON accounts.oauth_clients TO dockhand_auth USING (true)
    WITH CHECK (true);
CREATE POLICY login_desk ON accounts.oauth_grants TO dockhand_auth USING (true)
    WITH CHECK (true);
CREATE POLICY login_desk ON accounts.oauth_tokens TO dockhand_auth USING (true)
    WITH CHECK (true);

GRANT SELECT, INSERT ON accounts.oauth_clients TO dockhand_auth;
GRANT SELECT ON accounts.oauth_grants TO dockhand_auth;
GRANT INSERT (request_hash, client_id, redirect_uri, redirect_uri_explicit, code_challenge,
              state, scopes, resource) ON accounts.oauth_grants TO dockhand_auth;
GRANT UPDATE (user_number, password_version, decision, decided_at, last_used_at, revoked_at,
              revoked_by) ON accounts.oauth_grants TO dockhand_auth;
GRANT USAGE ON SEQUENCE accounts.oauth_grant_number_seq TO dockhand_auth;
GRANT SELECT, INSERT ON accounts.oauth_tokens TO dockhand_auth;
GRANT UPDATE (used_at) ON accounts.oauth_tokens TO dockhand_auth;

-- Admins see and revoke the connections of their own 3PL's people, with the app's name,
-- never a token or a request key.
CREATE POLICY admin_reads_own ON accounts.oauth_grants FOR SELECT TO dockhand_admin
    USING (EXISTS (SELECT 1 FROM accounts.users u
                   WHERE u.user_number = oauth_grants.user_number
                     AND u.threepl_id = current_setting('dockhand.threepl_id', true)));
CREATE POLICY admin_revokes_own ON accounts.oauth_grants FOR UPDATE TO dockhand_admin
    USING (EXISTS (SELECT 1 FROM accounts.users u
                   WHERE u.user_number = oauth_grants.user_number
                     AND u.threepl_id = current_setting('dockhand.threepl_id', true)));
CREATE POLICY admin_reads_names ON accounts.oauth_clients FOR SELECT TO dockhand_admin
    USING (EXISTS (SELECT 1 FROM accounts.oauth_grants g
                   WHERE g.client_id = oauth_clients.client_id));
GRANT SELECT (grant_number, client_id, user_number, scopes, decision, decided_at,
              last_used_at, revoked_at, revoked_by) ON accounts.oauth_grants TO dockhand_admin;
GRANT UPDATE (revoked_at, revoked_by) ON accounts.oauth_grants TO dockhand_admin;
GRANT SELECT (client_id, client_name) ON accounts.oauth_clients TO dockhand_admin;
