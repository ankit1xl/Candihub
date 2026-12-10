-- featureos:scheduled-reports-module@1.0.10
-- Scheduled reports: a developer (for its own company) or the super admin (for the whole platform or chosen
-- companies) sets up a report of COUNTS that is e-mailed on a schedule as an e-mail, a PDF and/or an Excel workbook,
-- with a signed link to a public page that shows the send as it was sent (app/reports/*, app/api/reports.py).
--
-- * scheduled_reports: one row per report definition. company_id NULL = the super admin's platform report (it may
--   cover several companies); otherwise the developer's own company. `definition` holds the builder's form
--   (app/reports/model.py ReportDefinition); the columns beside it are what the sweep and the list need to query.
-- * scheduled_report_runs: one row per send of a report (scheduled, "Send now" or a test): the period, the subject,
--   the frozen report model (`snapshot`, counts only, never candidate data) and the files that went out. Kept when the
--   report is deleted (report_id SET NULL, report_name kept), so Sent history and old links keep working.
-- * scheduled_report_deliveries: one row per e-mail sent (one per recipient per run), with its own result and the
--   moment its stop link was used. Signed links name the run and a keyed hash of the address, never the address.
--
-- Row-level security like every company table, plus platform rows (company_id NULL) for the super admin's scope.
-- Grants to candihub_app are made by the migration runner after every run. Rollback: migrations/down/020_*.sql.

CREATE TABLE scheduled_reports (
    id               BIGSERIAL PRIMARY KEY,
    company_id       BIGINT DEFAULT app_company_id() REFERENCES companies(id) ON DELETE CASCADE,
    owner_id         BIGINT REFERENCES users(id) ON DELETE SET NULL,
    owner_name       TEXT NOT NULL CHECK (length(owner_name) BETWEEN 1 AND 200),   -- the name the owner had, kept
    name             TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),
    enabled          BOOLEAN NOT NULL DEFAULT true,
    cadence          TEXT NOT NULL CHECK (cadence IN ('daily', 'weekly', 'monthly')),
    time_zone        TEXT NOT NULL CHECK (length(time_zone) BETWEEN 1 AND 64),
    definition       JSONB NOT NULL,
    definition_version SMALLINT NOT NULL DEFAULT 1,
    next_run_at      TIMESTAMPTZ,                      -- NULL while off or stopped
    last_run_at      TIMESTAMPTZ,
    last_run_id      BIGINT,
    last_status      TEXT CHECK (last_status IN ('sent', 'partly_sent', 'failed', 'skipped')),
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    -- Why the report stopped by itself (the owner's account is gone or switched off, every chosen company is gone).
    stopped_reason   TEXT,
    stopped_at       TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A name is unique per scope (each company, and the platform), trimmed and case-insensitive.
CREATE UNIQUE INDEX scheduled_reports_name_uq ON scheduled_reports (coalesce(company_id, 0), lower(btrim(name)));
CREATE INDEX scheduled_reports_due_idx ON scheduled_reports (next_run_at) WHERE enabled AND next_run_at IS NOT NULL;
CREATE INDEX scheduled_reports_company_idx ON scheduled_reports (company_id, created_at DESC);

CREATE TABLE scheduled_report_runs (
    id               BIGSERIAL PRIMARY KEY,
    company_id       BIGINT DEFAULT app_company_id() REFERENCES companies(id) ON DELETE CASCADE,
    report_id        BIGINT REFERENCES scheduled_reports(id) ON DELETE SET NULL,
    report_name      TEXT NOT NULL,
    owner_name       TEXT,
    kind             TEXT NOT NULL CHECK (kind IN ('scheduled', 'send_now', 'test')),
    status           TEXT NOT NULL DEFAULT 'building'
                     CHECK (status IN ('building', 'sending', 'sent', 'partly_sent', 'failed', 'skipped')),
    reason           TEXT,                                 -- why it was skipped or failed, in words
    due_at           TIMESTAMPTZ,                          -- the scheduled slot (kind 'scheduled' only)
    period_start     TIMESTAMPTZ,
    period_end       TIMESTAMPTZ,
    time_zone        TEXT,
    subject          TEXT,
    covers           TEXT,                                 -- "Covers: … · Products: …" as printed
    snapshot         JSONB,                                -- the report model as sent (counts only)
    attached         BOOLEAN NOT NULL DEFAULT true,        -- files attached (false: too large, link only)
    pdf_name         TEXT,
    pdf_size         INTEGER,
    pdf_data         BYTEA,
    xlsx_name        TEXT,
    xlsx_size        INTEGER,
    xlsx_data        BYTEA,
    files_purged_at  TIMESTAMPTZ,                          -- files and snapshot dropped after the link window
    attempts         INTEGER NOT NULL DEFAULT 0,
    next_attempt_at  TIMESTAMPTZ,
    created_by       BIGINT REFERENCES users(id) ON DELETE SET NULL,   -- who pressed Send now / Send a test
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ
);

-- A scheduled slot is sent once, however many sweeps see it.
CREATE UNIQUE INDEX scheduled_report_runs_slot_uq ON scheduled_report_runs (report_id, due_at)
    WHERE kind = 'scheduled' AND report_id IS NOT NULL;
CREATE INDEX scheduled_report_runs_report_idx ON scheduled_report_runs (report_id, created_at DESC);
CREATE INDEX scheduled_report_runs_company_idx ON scheduled_report_runs (company_id, created_at DESC);
CREATE INDEX scheduled_report_runs_retry_idx ON scheduled_report_runs (next_attempt_at)
    WHERE status IN ('building', 'sending', 'partly_sent') AND next_attempt_at IS NOT NULL;

CREATE TABLE scheduled_report_deliveries (
    id               BIGSERIAL PRIMARY KEY,
    company_id       BIGINT DEFAULT app_company_id() REFERENCES companies(id) ON DELETE CASCADE,
    run_id           BIGINT NOT NULL REFERENCES scheduled_report_runs(id) ON DELETE CASCADE,
    address          TEXT NOT NULL CHECK (length(address) BETWEEN 3 AND 320),   -- lower-case
    recipient_key    TEXT NOT NULL CHECK (length(recipient_key) BETWEEN 8 AND 64),  -- keyed hash, used in links
    user_id          BIGINT REFERENCES users(id) ON DELETE SET NULL,            -- when the address is an account
    status           TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed', 'skipped')),
    error            TEXT,
    server_name      TEXT,                                -- the mail server that delivered it
    attempts         INTEGER NOT NULL DEFAULT 0,
    sent_at          TIMESTAMPTZ,
    stopped_at       TIMESTAMPTZ,                         -- this recipient used the stop link
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, address)
);

CREATE INDEX scheduled_report_deliveries_key_idx ON scheduled_report_deliveries (run_id, recipient_key);
CREATE INDEX scheduled_report_deliveries_company_idx ON scheduled_report_deliveries (company_id, created_at DESC);

-- ---------------------------------------------------------------- row-level security
DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['scheduled_reports', 'scheduled_report_runs', 'scheduled_report_deliveries'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY company_isolation ON %I '
                       'USING (company_id = app_company_id() OR app_scope() = ''system'' '
                       'OR (company_id IS NULL AND app_scope() = ''platform'')) '
                       'WITH CHECK (company_id = app_company_id() OR app_scope() = ''system'' '
                       'OR (company_id IS NULL AND app_scope() = ''platform''))', t);
    END LOOP;
END $$;

-- ---------------------------------------------------------------- login history reads (part 188)
-- The Login history sheet and the By person login counts read sign-ins per company and per person over a date range.
CREATE INDEX audit_logs_login_company_idx ON audit_logs (company_id, created_at)
    WHERE action IN ('auth.login', 'auth.login_failed');
CREATE INDEX audit_logs_login_user_idx ON audit_logs (user_id, created_at)
    WHERE action IN ('auth.login', 'auth.login_failed') AND user_id IS NOT NULL;
