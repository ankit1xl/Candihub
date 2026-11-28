-- E-mail pipeline (Gmail) and automatic CV ↔ job scoring.

-- ---------------------------------------------------------------- documents
ALTER TABLE candidate_documents ADD COLUMN source TEXT NOT NULL DEFAULT 'upload'
    CHECK (source IN ('upload', 'email'));
-- 'not_cv': an e-mail attachment that the AI check found is not a CV (no candidate is created).
ALTER TABLE candidate_documents DROP CONSTRAINT IF EXISTS candidate_documents_status_check;
ALTER TABLE candidate_documents ADD CONSTRAINT candidate_documents_status_check CHECK (status IN (
    'uploaded', 'queued', 'extracting_text', 'processing_ai', 'generating_embeddings', 'completed',
    'duplicate', 'failed', 'not_cv'));

-- ---------------------------------------------------------------- background jobs
ALTER TABLE processing_jobs DROP CONSTRAINT IF EXISTS processing_jobs_job_type_check;
ALTER TABLE processing_jobs ADD CONSTRAINT processing_jobs_job_type_check
    CHECK (job_type IN ('cv_process', 'jd_extract', 'jd_embed', 'cv_reembed', 'cv_score', 'job_score'));

-- ---------------------------------------------------------------- Gmail connection (single mailbox)
CREATE TABLE mail_connections (
    id                    SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    provider              TEXT NOT NULL DEFAULT 'gmail' CHECK (provider IN ('gmail')),
    client_id             TEXT,
    client_secret_enc     TEXT,           -- encrypted (Fernet)
    refresh_token_enc     TEXT,           -- encrypted (Fernet)
    access_token_enc      TEXT,           -- encrypted (Fernet), short-lived cache
    access_token_expires  TIMESTAMPTZ,
    email                 TEXT,
    enabled               BOOLEAN NOT NULL DEFAULT TRUE,
    status                TEXT NOT NULL DEFAULT 'not_connected'
                          CHECK (status IN ('not_connected', 'connected', 'error', 'reauth_required')),
    last_error            TEXT,
    import_since          TIMESTAMPTZ,    -- e-mails received before this are never imported
    watermark             TIMESTAMPTZ,    -- newest e-mail fully processed
    check_requested       BOOLEAN NOT NULL DEFAULT FALSE,
    last_checked_at       TIMESTAMPTZ,
    last_success_at       TIMESTAMPTZ,
    connected_at          TIMESTAMPTZ,
    connected_by          BIGINT REFERENCES users(id) ON DELETE SET NULL,
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE mail_messages (
    id               BIGSERIAL PRIMARY KEY,
    gmail_id         TEXT NOT NULL UNIQUE,
    thread_id        TEXT,
    from_address     TEXT,
    from_name        TEXT,
    subject          TEXT,
    received_at      TIMESTAMPTZ,
    status           TEXT NOT NULL CHECK (status IN ('processed', 'ignored', 'failed')),
    note             TEXT,
    attempts         INTEGER NOT NULL DEFAULT 1,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX mail_messages_received_idx ON mail_messages (received_at DESC);
CREATE INDEX mail_messages_failed_idx ON mail_messages (status) WHERE status = 'failed';

CREATE TABLE mail_attachments (
    id           BIGSERIAL PRIMARY KEY,
    message_id   BIGINT NOT NULL REFERENCES mail_messages(id) ON DELETE CASCADE,
    filename     TEXT NOT NULL,
    mime_type    TEXT,
    size         BIGINT NOT NULL DEFAULT 0,
    sha256       TEXT,
    cv_score     SMALLINT,
    cv_band      TEXT CHECK (cv_band IN ('likely', 'possible', 'unlikely')),
    reasons      JSONB NOT NULL DEFAULT '[]'::jsonb,
    decision     TEXT NOT NULL CHECK (decision IN ('imported', 'duplicate', 'ignored', 'rejected')),
    note         TEXT,
    document_id  BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX mail_attachments_message_idx ON mail_attachments (message_id);
CREATE INDEX mail_attachments_document_idx ON mail_attachments (document_id);
CREATE INDEX mail_attachments_decision_idx ON mail_attachments (decision, created_at DESC);

-- ---------------------------------------------------------------- automatic scores
-- One current score per (candidate, job), recalculated whenever the candidate's CV or the
-- job's confirmed requirements change. Each score is independent of every other candidate.
CREATE TABLE candidate_job_scores (
    id                 BIGSERIAL PRIMARY KEY,
    candidate_id       BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    job_id             BIGINT NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    document_id        BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    model_version      TEXT NOT NULL,
    final_score        DOUBLE PRECISION NOT NULL,
    score_upper_bound  DOUBLE PRECISION NOT NULL,
    evidence_coverage  DOUBLE PRECISION NOT NULL,
    mandatory_status   TEXT NOT NULL,
    band               TEXT NOT NULL,
    criterion_scores   JSONB NOT NULL,
    features           JSONB NOT NULL,
    spec_hash          TEXT NOT NULL,      -- the job requirements (job_descriptions.score_spec) scored against
    computed_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (candidate_id, job_id)
);
CREATE INDEX candidate_job_scores_job_idx ON candidate_job_scores (job_id, final_score DESC);

-- The confirmed requirements as scored (one copy per job, referenced by spec_hash).
ALTER TABLE job_descriptions ADD COLUMN score_spec JSONB;
ALTER TABLE job_descriptions ADD COLUMN score_spec_hash TEXT;

-- Score every existing candidate against every confirmed job.
INSERT INTO processing_jobs (job_type, job_description_id, priority, status)
SELECT 'job_score', id, 150, 'queued' FROM job_descriptions WHERE status = 'ready';
