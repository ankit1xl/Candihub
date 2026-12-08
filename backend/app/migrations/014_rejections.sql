-- Rejection e-mails: a CV that arrives by e-mail and scores in the bands a recruiter chose (for example Weak match)
-- gets a polite "not selected" e-mail a set number of days later, sent from the inbox that received the CV to the
-- address it came from. The settings and the template live in app_settings under 'rejections'.

-- Sending needs Google's gmail.send permission, granted when an inbox is connected or reconnected.
ALTER TABLE mail_connections ADD COLUMN can_send BOOLEAN NOT NULL DEFAULT false;

-- One row per application e-mail, written when a recruiter steps in (hold it, choose the role) and when the decision
-- is made on the due day (sent, skipped, failed). E-mails without a row are decided from the current rules.
CREATE TABLE mail_rejections (
    id                 BIGSERIAL PRIMARY KEY,
    message_id         BIGINT NOT NULL UNIQUE REFERENCES mail_messages(id) ON DELETE CASCADE,
    -- Deleting the candidate (by hand or by the retention policy) removes what was sent to them as well.
    candidate_id       BIGINT REFERENCES candidates(id) ON DELETE CASCADE,
    status             TEXT NOT NULL DEFAULT 'scheduled'
                       CHECK (status IN ('scheduled', 'held', 'sending', 'sent', 'skipped', 'failed')),
    chosen_job_id      BIGINT REFERENCES job_descriptions(id) ON DELETE SET NULL,  -- the role a recruiter picked
    chosen_by          BIGINT REFERENCES users(id) ON DELETE SET NULL,
    held_by            BIGINT REFERENCES users(id) ON DELETE SET NULL,             -- "Don't send"
    held_at            TIMESTAMPTZ,
    reason             TEXT,                                                       -- why it was skipped or failed
    attempts           INTEGER NOT NULL DEFAULT 0,
    next_attempt_at    TIMESTAMPTZ,
    last_error         TEXT,
    -- What was sent (or was about to be).
    job_id             BIGINT REFERENCES job_descriptions(id) ON DELETE SET NULL,
    role_title         TEXT,
    band               TEXT,
    score              REAL,
    to_address         TEXT,
    to_name            TEXT,
    from_address       TEXT,
    subject            TEXT,
    message_id_header  TEXT,     -- the Message-ID it is sent with: a retry first checks Gmail's Sent folder for it
    gmail_id           TEXT,
    sent_at            TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Never two rejections for the same role to the same address.
CREATE UNIQUE INDEX mail_rejections_once_uq ON mail_rejections (lower(to_address), job_id)
    WHERE status IN ('sending', 'sent') AND job_id IS NOT NULL;
CREATE INDEX mail_rejections_status_idx ON mail_rejections (status, updated_at DESC);
CREATE INDEX mail_rejections_candidate_idx ON mail_rejections (candidate_id);
