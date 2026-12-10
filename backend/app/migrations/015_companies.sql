-- Companies: every hiring record now belongs to exactly one company, and the database itself keeps companies apart.
--
-- * companies: the tenants. Existing data becomes the company "1XL Infra".
-- * Every table that holds a company's hiring data gets company_id (NOT NULL). Its default is the company of the
--   current transaction (app_company_id(), set by the app per request / per background job), so an insert without a
--   company context fails instead of landing in the wrong place.
-- * Row-level security (ENABLE + FORCE) on those tables: a transaction sees and writes only rows of its own company.
--   Without a context it sees nothing (fail closed). Background code that must look across companies (claiming the
--   next queued job, platform counts) runs with app.scope = 'system' for exactly that statement.
-- * Composite foreign keys (company_id, x_id) -> parent (company_id, id): a row can only ever point at a parent of the
--   same company, whatever the application does.
-- * Roles: viewer is renamed employee; developer is new (runs one company, including its settings). The super admin
--   has no company and never sees company records, only counts.

-- ---------------------------------------------------------------- context helpers
CREATE OR REPLACE FUNCTION app_company_id() RETURNS BIGINT
    LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT nullif(current_setting('app.company_id', true), '')::bigint $$;

CREATE OR REPLACE FUNCTION app_scope() RETURNS TEXT
    LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT coalesce(nullif(current_setting('app.scope', true), ''), 'none') $$;

-- ---------------------------------------------------------------- companies
CREATE TABLE companies (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 2 AND 120),
    slug        TEXT NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    is_active   BOOLEAN NOT NULL DEFAULT true,
    created_by  BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX companies_name_lower_uq ON companies (lower(btrim(name)));

INSERT INTO companies (name, slug) VALUES ('1XL Infra', '1xl-infra');

-- ---------------------------------------------------------------- accounts
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;
UPDATE users SET role = 'employee' WHERE role = 'viewer';
ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (role IN ('super_admin', 'developer', 'recruiter', 'employee'));

ALTER TABLE users ADD COLUMN company_id BIGINT REFERENCES companies(id) ON DELETE CASCADE;
UPDATE users SET company_id = (SELECT id FROM companies WHERE slug = '1xl-infra') WHERE role <> 'super_admin';
-- The super admin belongs to no company; everyone else belongs to exactly one. (An account that lost its company,
-- such as a former super admin, can only exist deactivated.)
ALTER TABLE users ADD CONSTRAINT users_company_check CHECK (
    (role = 'super_admin' AND company_id IS NULL)
    OR (role <> 'super_admin' AND (company_id IS NOT NULL OR NOT is_active))
);
CREATE INDEX users_company_idx ON users (company_id);

-- ---------------------------------------------------------------- company_id on every company table
DO $$
DECLARE
    t TEXT;
    first_company BIGINT := (SELECT id FROM companies WHERE slug = '1xl-infra');
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'candidates', 'candidate_documents', 'candidate_experiences', 'candidate_skills', 'candidate_projects',
        'candidate_education', 'candidate_certifications', 'candidate_evidence', 'candidate_embeddings',
        'candidate_ai_summaries', 'identity_matches', 'job_descriptions', 'job_requirements', 'job_embeddings',
        'match_runs', 'match_results', 'shortlists', 'shortlist_candidates', 'processing_jobs',
        'candidate_job_scores', 'mail_connections', 'mail_messages', 'mail_attachments', 'mail_fetches',
        'mail_rejections'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ADD COLUMN company_id BIGINT', t);
        EXECUTE format('UPDATE %I SET company_id = %s', t, first_company);
        EXECUTE format('ALTER TABLE %I ALTER COLUMN company_id SET NOT NULL', t);
        EXECUTE format('ALTER TABLE %I ALTER COLUMN company_id SET DEFAULT app_company_id()', t);
        EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY (company_id) REFERENCES companies(id) '
                       'ON DELETE CASCADE', t, t || '_company_fk');
        EXECUTE format('CREATE INDEX %I ON %I (company_id)', t || '_company_idx', t);
    END LOOP;
END $$;

-- The search index: candidates and jobs belong to their company; account entries carry the account's company (NULL for
-- the super admin) and are also listed to the super admin (platform_visible).
ALTER TABLE search_documents ADD COLUMN company_id BIGINT REFERENCES companies(id) ON DELETE CASCADE;
ALTER TABLE search_documents ADD COLUMN platform_visible BOOLEAN NOT NULL DEFAULT false;
DELETE FROM search_documents;  -- rebuilt on the next start with the new columns (search-backfill)
DELETE FROM app_settings WHERE key = 'search_index_versions';
CREATE INDEX search_documents_company_idx ON search_documents (company_id);

-- ---------------------------------------------------------------- uniqueness is per company
-- The same CV uploaded by two companies is two documents; only a repeat within one company is a duplicate.
DROP INDEX candidate_documents_sha_uq;
CREATE UNIQUE INDEX candidate_documents_sha_uq ON candidate_documents (company_id, sha256)
    WHERE duplicate_of_document_id IS NULL;
-- An inbox moved to another company starts a fresh history there.
ALTER TABLE mail_messages DROP CONSTRAINT mail_messages_mailbox_gmail_uq;
ALTER TABLE mail_messages ADD CONSTRAINT mail_messages_mailbox_gmail_uq UNIQUE (company_id, mailbox, gmail_id);

-- ---------------------------------------------------------------- same-company references only
ALTER TABLE candidates ADD CONSTRAINT candidates_company_id_uq UNIQUE (company_id, id);
ALTER TABLE candidate_documents ADD CONSTRAINT candidate_documents_company_id_uq UNIQUE (company_id, id);
ALTER TABLE job_descriptions ADD CONSTRAINT job_descriptions_company_id_uq UNIQUE (company_id, id);
ALTER TABLE job_requirements ADD CONSTRAINT job_requirements_company_id_uq UNIQUE (company_id, id);
ALTER TABLE match_runs ADD CONSTRAINT match_runs_company_id_uq UNIQUE (company_id, id);
ALTER TABLE shortlists ADD CONSTRAINT shortlists_company_id_uq UNIQUE (company_id, id);
ALTER TABLE mail_connections ADD CONSTRAINT mail_connections_company_id_uq UNIQUE (company_id, id);
ALTER TABLE mail_messages ADD CONSTRAINT mail_messages_company_id_uq UNIQUE (company_id, id);

DO $$
DECLARE
    fk RECORD;
BEGIN
    -- child table, constraint, column, parent table, on delete (CASCADE, or SET NULL of the column only)
    FOR fk IN SELECT * FROM (VALUES
        ('candidate_ai_summaries', 'candidate_ai_summaries_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_ai_summaries', 'candidate_ai_summaries_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('candidate_certifications', 'candidate_certifications_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_certifications', 'candidate_certifications_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('candidate_documents', 'candidate_documents_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_documents', 'candidate_documents_duplicate_of_document_id_fkey', 'duplicate_of_document_id', 'candidate_documents', 'n'),
        ('candidate_education', 'candidate_education_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_education', 'candidate_education_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('candidate_embeddings', 'candidate_embeddings_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_embeddings', 'candidate_embeddings_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('candidate_evidence', 'candidate_evidence_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_evidence', 'candidate_evidence_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('candidate_experiences', 'candidate_experiences_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_experiences', 'candidate_experiences_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('candidate_job_scores', 'candidate_job_scores_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_job_scores', 'candidate_job_scores_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('candidate_job_scores', 'candidate_job_scores_job_id_fkey', 'job_id', 'job_descriptions', 'c'),
        ('candidate_projects', 'candidate_projects_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidate_projects', 'candidate_projects_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('candidate_skills', 'candidate_skills_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('candidates', 'candidates_active_document_fk', 'active_document_id', 'candidate_documents', 'n'),
        ('identity_matches', 'identity_matches_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('identity_matches', 'identity_matches_possible_match_candidate_id_fkey', 'possible_match_candidate_id', 'candidates', 'c'),
        ('job_embeddings', 'job_embeddings_job_id_fkey', 'job_id', 'job_descriptions', 'c'),
        ('job_embeddings', 'job_embeddings_requirement_id_fkey', 'requirement_id', 'job_requirements', 'c'),
        ('job_requirements', 'job_requirements_job_id_fkey', 'job_id', 'job_descriptions', 'c'),
        ('mail_attachments', 'mail_attachments_document_id_fkey', 'document_id', 'candidate_documents', 'n'),
        ('mail_attachments', 'mail_attachments_message_id_fkey', 'message_id', 'mail_messages', 'c'),
        ('mail_fetches', 'mail_fetches_connection_id_fkey', 'connection_id', 'mail_connections', 'c'),
        ('mail_messages', 'mail_messages_connection_id_fkey', 'connection_id', 'mail_connections', 'n'),
        ('mail_rejections', 'mail_rejections_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('mail_rejections', 'mail_rejections_chosen_job_id_fkey', 'chosen_job_id', 'job_descriptions', 'n'),
        ('mail_rejections', 'mail_rejections_job_id_fkey', 'job_id', 'job_descriptions', 'n'),
        ('mail_rejections', 'mail_rejections_message_id_fkey', 'message_id', 'mail_messages', 'c'),
        ('match_results', 'match_results_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('match_results', 'match_results_run_id_fkey', 'run_id', 'match_runs', 'c'),
        ('match_runs', 'match_runs_job_id_fkey', 'job_id', 'job_descriptions', 'c'),
        ('processing_jobs', 'processing_jobs_document_id_fkey', 'document_id', 'candidate_documents', 'c'),
        ('processing_jobs', 'processing_jobs_job_description_id_fkey', 'job_description_id', 'job_descriptions', 'c'),
        ('shortlist_candidates', 'shortlist_candidates_candidate_id_fkey', 'candidate_id', 'candidates', 'c'),
        ('shortlist_candidates', 'shortlist_candidates_shortlist_id_fkey', 'shortlist_id', 'shortlists', 'c'),
        ('shortlists', 'shortlists_job_id_fkey', 'job_id', 'job_descriptions', 'c')
    ) AS v(child, conname, col, parent, action) LOOP
        EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', fk.child, fk.conname);
        EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY (company_id, %I) REFERENCES %I (company_id, id) %s',
                       fk.child, fk.conname, fk.col, fk.parent,
                       CASE fk.action WHEN 'c' THEN 'ON DELETE CASCADE'
                                      ELSE format('ON DELETE SET NULL (%I)', fk.col) END);
    END LOOP;
END $$;

-- ---------------------------------------------------------------- per-company settings
CREATE TABLE company_settings (
    company_id  BIGINT NOT NULL DEFAULT app_company_id() REFERENCES companies(id) ON DELETE CASCADE,
    key         TEXT NOT NULL,
    value       JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by  BIGINT REFERENCES users(id) ON DELETE SET NULL,
    PRIMARY KEY (company_id, key)
);
-- Rejection e-mails were set up for the one workspace there was: they now belong to 1XL Infra.
INSERT INTO company_settings (company_id, key, value, updated_at, updated_by)
SELECT (SELECT id FROM companies WHERE slug = '1xl-infra'), key, value, updated_at, updated_by
FROM app_settings WHERE key = 'rejections';
DELETE FROM app_settings WHERE key = 'rejections';

-- ---------------------------------------------------------------- audit log and exports
-- NULL = a platform event (the super admin's settings, companies, accounts, own sign-ins).
ALTER TABLE audit_logs ADD COLUMN company_id BIGINT REFERENCES companies(id) ON DELETE CASCADE;
UPDATE audit_logs SET company_id = (SELECT id FROM companies WHERE slug = '1xl-infra')
WHERE NOT (
    action LIKE 'settings.%'
    OR action IN ('gmail.credentials_updated', 'user.super_admin_transferred')
    OR (action LIKE 'auth.%' AND user_id IN (SELECT id FROM users WHERE role = 'super_admin'))
);
CREATE INDEX audit_logs_company_idx ON audit_logs (company_id, created_at DESC);

ALTER TABLE export_artefacts ADD COLUMN company_id BIGINT REFERENCES companies(id) ON DELETE CASCADE;
UPDATE export_artefacts e SET company_id = u.company_id FROM users u WHERE u.id = e.user_id;

-- ---------------------------------------------------------------- row-level security
DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'candidates', 'candidate_documents', 'candidate_experiences', 'candidate_skills', 'candidate_projects',
        'candidate_education', 'candidate_certifications', 'candidate_evidence', 'candidate_embeddings',
        'candidate_ai_summaries', 'identity_matches', 'job_descriptions', 'job_requirements', 'job_embeddings',
        'match_runs', 'match_results', 'shortlists', 'shortlist_candidates', 'processing_jobs',
        'candidate_job_scores', 'mail_connections', 'mail_messages', 'mail_attachments', 'mail_fetches',
        'mail_rejections', 'company_settings'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY company_isolation ON %I USING (company_id = app_company_id() OR app_scope() = ''system'') '
                       'WITH CHECK (company_id = app_company_id() OR app_scope() = ''system'')', t);
    END LOOP;
END $$;

ALTER TABLE search_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE search_documents FORCE ROW LEVEL SECURITY;
CREATE POLICY company_isolation ON search_documents
    USING (company_id = app_company_id() OR app_scope() = 'system' OR (platform_visible AND app_scope() = 'platform'))
    WITH CHECK (app_scope() = 'system' OR (company_id IS NOT NULL AND company_id = app_company_id()));

-- ---------------------------------------------------------------- the application's database role
-- Superusers and BYPASSRLS roles ignore row-level security. When the app signs in as one of those (as the development
-- database does), it switches every connection to this role, which is subject to it. Privileges are granted by the
-- migration runner after every run, so tables added later are covered too.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'candihub_app')
       AND (SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname = current_user) THEN
        CREATE ROLE candihub_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END $$;
