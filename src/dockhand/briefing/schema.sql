-- Saved operations briefings (decision 0018): each finished briefing, kept for the
-- operations console (Phase 5) to show.
--
-- It lives in the dockhand schema, which the run ledger's reset creates
-- (python -m dockhand.runs --reset, which puts this table back too). Running this file
-- deletes every saved briefing and nothing else.

DROP TABLE IF EXISTS dockhand.briefings;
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
