-- Fetch older CVs: on request, check a number of older e-mails of one inbox (received before the date it started
-- importing) for CVs.
--
-- One row per request. The worker handles it in small batches between the regular 2-minute checks, under the same
-- per-inbox lock, and keeps the counts up to date, so a restart carries on where it stopped. E-mails already checked
-- (mail_messages, unique per inbox + Gmail id) are never checked again, so every request reaches further back.
CREATE TABLE mail_fetches (
    id               BIGSERIAL PRIMARY KEY,
    connection_id    BIGINT REFERENCES mail_connections(id) ON DELETE CASCADE,
    mailbox          TEXT NOT NULL,                       -- the inbox address when it was asked for
    requested_by     BIGINT REFERENCES users(id) ON DELETE SET NULL,
    requested        INTEGER NOT NULL CHECK (requested BETWEEN 1 AND 2000),
    received_before  TIMESTAMPTZ NOT NULL,                -- only e-mails received before this
    cursor_at        TIMESTAMPTZ,                         -- the oldest e-mail reached so far; the next batch lists below it
    status           TEXT NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'completed', 'cancelled', 'failed')),
    checked          INTEGER NOT NULL DEFAULT 0,          -- e-mails checked (counts towards requested)
    imported         INTEGER NOT NULL DEFAULT 0,          -- new CVs sent to processing
    duplicates       INTEGER NOT NULL DEFAULT 0,          -- CVs already on file
    no_cv            INTEGER NOT NULL DEFAULT 0,          -- e-mails without a CV attachment
    failed           INTEGER NOT NULL DEFAULT 0,          -- e-mails that could not be read
    exhausted        BOOLEAN NOT NULL DEFAULT false,      -- no older e-mails left in the inbox
    error            TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at       TIMESTAMPTZ,
    finished_at      TIMESTAMPTZ,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One fetch at a time per inbox.
CREATE UNIQUE INDEX mail_fetches_active_uq ON mail_fetches (connection_id) WHERE status IN ('queued', 'running');
CREATE INDEX mail_fetches_recent_idx ON mail_fetches (created_at DESC);
-- Finding the e-mails of an inbox by date (older e-mails already checked, the oldest one reached).
CREATE INDEX mail_messages_mailbox_received_idx ON mail_messages (mailbox, received_at);
