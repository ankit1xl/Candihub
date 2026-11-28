-- Initial schema for the ATS.
-- {{EMBEDDING_DIM}} is substituted by the migration runner from EMBEDDING_DIMENSIONS.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------- users & settings
CREATE TABLE users (
    id              BIGSERIAL PRIMARY KEY,
    email           TEXT NOT NULL,
    full_name       TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('admin', 'recruiter', 'viewer')),
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at   TIMESTAMPTZ
);
CREATE UNIQUE INDEX users_email_lower_uq ON users (lower(email));

CREATE TABLE app_settings (
    key         TEXT PRIMARY KEY,
    value       JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by  BIGINT REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE audit_logs (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT REFERENCES users(id) ON DELETE SET NULL,
    action       TEXT NOT NULL,
    entity_type  TEXT,
    entity_id    TEXT,
    details      JSONB NOT NULL DEFAULT '{}'::jsonb,
    ip_address   TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX audit_logs_created_idx ON audit_logs (created_at DESC);
CREATE INDEX audit_logs_entity_idx ON audit_logs (entity_type, entity_id);

-- ---------------------------------------------------------------- skills
CREATE TABLE skills (
    id              BIGSERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    normalized_key  TEXT NOT NULL UNIQUE,   -- lower-case comparison key
    slug            TEXT NOT NULL,          -- alphanumeric lexeme used in full-text search
    category        TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX skills_name_trgm_idx ON skills USING gin (name gin_trgm_ops);

CREATE TABLE skill_aliases (
    alias_key  TEXT PRIMARY KEY,
    skill_id   BIGINT NOT NULL REFERENCES skills(id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------- candidates
CREATE TABLE candidates (
    id                        BIGSERIAL PRIMARY KEY,
    full_name                 TEXT,
    email                     TEXT,
    phone                     TEXT,
    phone_digits              TEXT,
    location                  TEXT,
    current_title             TEXT,
    summary                   TEXT,
    total_experience_months   INTEGER,
    experience_known          BOOLEAN NOT NULL DEFAULT FALSE,
    industries                JSONB NOT NULL DEFAULT '[]'::jsonb,
    active_document_id        BIGINT,
    status                    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    search_tsv                TSVECTOR,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_activity_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX candidates_email_idx ON candidates (lower(email));
CREATE INDEX candidates_phone_idx ON candidates (phone_digits);
CREATE INDEX candidates_tsv_idx ON candidates USING gin (search_tsv);
CREATE INDEX candidates_name_trgm_idx ON candidates USING gin (full_name gin_trgm_ops);
CREATE INDEX candidates_created_idx ON candidates (created_at DESC);

CREATE TABLE candidate_documents (
    id                        BIGSERIAL PRIMARY KEY,
    candidate_id              BIGINT REFERENCES candidates(id) ON DELETE CASCADE,
    upload_batch_id           UUID,
    original_filename         TEXT NOT NULL,
    mime_type                 TEXT NOT NULL,
    file_size                 BIGINT NOT NULL,
    sha256                    TEXT NOT NULL,
    storage_path              TEXT,
    version_number            INTEGER,
    is_active                 BOOLEAN NOT NULL DEFAULT FALSE,
    status                    TEXT NOT NULL DEFAULT 'uploaded' CHECK (status IN (
                                  'uploaded', 'queued', 'extracting_text', 'processing_ai',
                                  'generating_embeddings', 'completed', 'duplicate', 'failed')),
    error_message             TEXT,
    duplicate_of_document_id  BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    page_count                INTEGER,
    used_ocr                  BOOLEAN NOT NULL DEFAULT FALSE,
    extracted_text            TEXT,
    page_texts                JSONB,
    extracted_json            JSONB,
    extraction_model          TEXT,
    security_flags            JSONB NOT NULL DEFAULT '[]'::jsonb,
    uploaded_by               BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at              TIMESTAMPTZ
);
-- One original per file hash; duplicates reference the original.
CREATE UNIQUE INDEX candidate_documents_sha_uq ON candidate_documents (sha256) WHERE duplicate_of_document_id IS NULL;
CREATE INDEX candidate_documents_candidate_idx ON candidate_documents (candidate_id, version_number DESC);
CREATE INDEX candidate_documents_status_idx ON candidate_documents (status);
CREATE INDEX candidate_documents_created_idx ON candidate_documents (created_at DESC);
CREATE INDEX candidate_documents_batch_idx ON candidate_documents (upload_batch_id);

ALTER TABLE candidates
    ADD CONSTRAINT candidates_active_document_fk
    FOREIGN KEY (active_document_id) REFERENCES candidate_documents(id) ON DELETE SET NULL;

CREATE TABLE candidate_experiences (
    id                BIGSERIAL PRIMARY KEY,
    candidate_id      BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    document_id       BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    position          INTEGER NOT NULL,          -- 0 = most recent
    company           TEXT,
    title             TEXT,
    location          TEXT,
    start_date        DATE,
    end_date          DATE,
    is_current        BOOLEAN NOT NULL DEFAULT FALSE,
    date_precision    TEXT NOT NULL DEFAULT 'unknown' CHECK (date_precision IN ('month', 'year', 'unknown')),
    duration_months   INTEGER,
    responsibilities  JSONB NOT NULL DEFAULT '[]'::jsonb,
    achievements      JSONB NOT NULL DEFAULT '[]'::jsonb,
    skills_used       JSONB NOT NULL DEFAULT '[]'::jsonb,   -- canonical skill names
    source_verified   BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE INDEX candidate_experiences_candidate_idx ON candidate_experiences (candidate_id, position);

CREATE TABLE candidate_skills (
    id                BIGSERIAL PRIMARY KEY,
    candidate_id      BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    skill_id          BIGINT NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
    raw_name          TEXT NOT NULL,
    category          TEXT,
    evidence_status   TEXT NOT NULL CHECK (evidence_status IN ('documented', 'self_reported')),
    source_section    TEXT,
    evidence_count    INTEGER NOT NULL DEFAULT 0,
    UNIQUE (candidate_id, skill_id)
);
CREATE INDEX candidate_skills_skill_idx ON candidate_skills (skill_id, evidence_status);

CREATE TABLE candidate_projects (
    id            BIGSERIAL PRIMARY KEY,
    candidate_id  BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    document_id   BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    position      INTEGER NOT NULL,
    name          TEXT,
    description   TEXT,
    technologies  JSONB NOT NULL DEFAULT '[]'::jsonb,
    achievements  JSONB NOT NULL DEFAULT '[]'::jsonb
);
CREATE INDEX candidate_projects_candidate_idx ON candidate_projects (candidate_id);

CREATE TABLE candidate_education (
    id              BIGSERIAL PRIMARY KEY,
    candidate_id    BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    document_id     BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    position        INTEGER NOT NULL,
    degree          TEXT,
    field_of_study  TEXT,
    institution     TEXT,
    start_year      INTEGER,
    end_year        INTEGER
);
CREATE INDEX candidate_education_candidate_idx ON candidate_education (candidate_id);

CREATE TABLE candidate_certifications (
    id            BIGSERIAL PRIMARY KEY,
    candidate_id  BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    document_id   BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    name          TEXT NOT NULL,
    issuer        TEXT,
    year          INTEGER
);
CREATE INDEX candidate_certifications_candidate_idx ON candidate_certifications (candidate_id);

CREATE TABLE candidate_evidence (
    id             BIGSERIAL PRIMARY KEY,
    candidate_id   BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    document_id    BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    evidence_type  TEXT NOT NULL,     -- skill | experience | project | summary | education | certification
    reference_key  TEXT NOT NULL,     -- e.g. skill normalized key, 'experience:0'
    text           TEXT NOT NULL,
    source_page    INTEGER,
    verified       BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX candidate_evidence_candidate_idx ON candidate_evidence (candidate_id, evidence_type, reference_key);

CREATE TABLE candidate_embeddings (
    id             BIGSERIAL PRIMARY KEY,
    candidate_id   BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    document_id    BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('profile', 'skills', 'experience', 'role', 'project', 'qualification')),
    ref_id         BIGINT,            -- candidate_experiences.id / candidate_projects.id
    ref_position   INTEGER NOT NULL DEFAULT 0,
    content        TEXT NOT NULL,
    content_hash   TEXT NOT NULL,
    model          TEXT NOT NULL,
    dimensions     INTEGER NOT NULL,
    embedding      vector({{EMBEDDING_DIM}}) NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX candidate_embeddings_candidate_idx ON candidate_embeddings (candidate_id, kind);
CREATE INDEX candidate_embeddings_hash_idx ON candidate_embeddings (content_hash);
-- Partial HNSW indexes: one per section kind used for ANN retrieval.
CREATE INDEX candidate_embeddings_profile_hnsw ON candidate_embeddings USING hnsw (embedding vector_cosine_ops) WHERE kind = 'profile';
CREATE INDEX candidate_embeddings_skills_hnsw ON candidate_embeddings USING hnsw (embedding vector_cosine_ops) WHERE kind = 'skills';
CREATE INDEX candidate_embeddings_experience_hnsw ON candidate_embeddings USING hnsw (embedding vector_cosine_ops) WHERE kind = 'experience';

CREATE TABLE identity_matches (
    id                          BIGSERIAL PRIMARY KEY,
    candidate_id                BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    possible_match_candidate_id BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    reason                      TEXT NOT NULL,
    status                      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'merged', 'dismissed')),
    resolved_by                 BIGINT REFERENCES users(id) ON DELETE SET NULL,
    resolved_at                 TIMESTAMPTZ,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (candidate_id, possible_match_candidate_id)
);
CREATE INDEX identity_matches_status_idx ON identity_matches (status);

-- ---------------------------------------------------------------- jobs
CREATE TABLE job_descriptions (
    id                      BIGSERIAL PRIMARY KEY,
    title                   TEXT NOT NULL,
    department              TEXT,
    location                TEXT,
    status                  TEXT NOT NULL DEFAULT 'draft' CHECK (status IN (
                                'draft', 'processing', 'review', 'embedding', 'ready', 'failed', 'archived')),
    source_type             TEXT NOT NULL CHECK (source_type IN ('text', 'file', 'manual')),
    source_filename         TEXT,
    storage_path            TEXT,
    raw_text                TEXT,
    extracted_json          JSONB,
    summary                 TEXT,
    min_experience_months   INTEGER,
    experience_text         TEXT,
    experience_mandatory    BOOLEAN NOT NULL DEFAULT FALSE,
    error_message           TEXT,
    created_by              BIGINT REFERENCES users(id) ON DELETE SET NULL,
    confirmed_by            BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    confirmed_at            TIMESTAMPTZ
);
CREATE INDEX job_descriptions_status_idx ON job_descriptions (status, created_at DESC);

CREATE TABLE job_requirements (
    id            BIGSERIAL PRIMARY KEY,
    job_id        BIGINT NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL CHECK (kind IN ('required_skill', 'preferred_skill', 'responsibility', 'qualification', 'certification')),
    text          TEXT NOT NULL,
    skill_id      BIGINT REFERENCES skills(id) ON DELETE SET NULL,
    is_mandatory  BOOLEAN NOT NULL DEFAULT FALSE,
    weight        DOUBLE PRECISION NOT NULL DEFAULT 1.0 CHECK (weight > 0),
    position      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX job_requirements_job_idx ON job_requirements (job_id, kind, position);

CREATE TABLE job_embeddings (
    id              BIGSERIAL PRIMARY KEY,
    job_id          BIGINT NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    requirement_id  BIGINT REFERENCES job_requirements(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL CHECK (kind IN ('summary', 'required_skills', 'experience', 'responsibility', 'qualification')),
    content         TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    model           TEXT NOT NULL,
    dimensions      INTEGER NOT NULL,
    embedding       vector({{EMBEDDING_DIM}}) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX job_embeddings_job_idx ON job_embeddings (job_id, kind);
CREATE INDEX job_embeddings_hash_idx ON job_embeddings (content_hash);

-- job_id NULL = global default configuration (exactly one).
CREATE TABLE scoring_configs (
    id          BIGSERIAL PRIMARY KEY,
    job_id      BIGINT UNIQUE REFERENCES job_descriptions(id) ON DELETE CASCADE,
    weights     JSONB NOT NULL,
    params      JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_by  BIGINT REFERENCES users(id) ON DELETE SET NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX scoring_configs_default_uq ON scoring_configs ((job_id IS NULL)) WHERE job_id IS NULL;

CREATE TABLE match_runs (
    id                BIGSERIAL PRIMARY KEY,
    job_id            BIGINT NOT NULL REFERENCES job_descriptions(id) ON DELETE CASCADE,
    mode              TEXT NOT NULL DEFAULT 'hybrid_fitness',
    config_snapshot   JSONB NOT NULL,
    pool_size         INTEGER NOT NULL DEFAULT 0,
    retrieval_stats   JSONB NOT NULL DEFAULT '{}'::jsonb,
    duration_ms       INTEGER,
    created_by        BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX match_runs_job_idx ON match_runs (job_id, created_at DESC);
CREATE INDEX match_runs_created_idx ON match_runs (created_at DESC);

CREATE TABLE match_results (
    id                 BIGSERIAL PRIMARY KEY,
    run_id             BIGINT NOT NULL REFERENCES match_runs(id) ON DELETE CASCADE,
    candidate_id       BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    rank               INTEGER NOT NULL,
    final_score        DOUBLE PRECISION NOT NULL,
    score_upper_bound  DOUBLE PRECISION NOT NULL,
    evidence_coverage  DOUBLE PRECISION NOT NULL,
    mandatory_status   TEXT NOT NULL,
    criterion_scores   JSONB NOT NULL,
    features           JSONB NOT NULL,
    rrf_score          DOUBLE PRECISION NOT NULL DEFAULT 0,
    retrieval_ranks    JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (run_id, candidate_id)
);
CREATE INDEX match_results_run_rank_idx ON match_results (run_id, rank);
CREATE INDEX match_results_candidate_idx ON match_results (candidate_id);

CREATE TABLE shortlists (
    id          BIGSERIAL PRIMARY KEY,
    job_id      BIGINT NOT NULL UNIQUE REFERENCES job_descriptions(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    created_by  BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE shortlist_candidates (
    shortlist_id  BIGINT NOT NULL REFERENCES shortlists(id) ON DELETE CASCADE,
    candidate_id  BIGINT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    note          TEXT,
    match_score   DOUBLE PRECISION,
    added_by      BIGINT REFERENCES users(id) ON DELETE SET NULL,
    added_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (shortlist_id, candidate_id)
);

-- ---------------------------------------------------------------- background jobs
CREATE TABLE processing_jobs (
    id                  BIGSERIAL PRIMARY KEY,
    job_type            TEXT NOT NULL CHECK (job_type IN ('cv_process', 'jd_extract', 'jd_embed', 'cv_reembed')),
    document_id         BIGINT REFERENCES candidate_documents(id) ON DELETE CASCADE,
    job_description_id  BIGINT REFERENCES job_descriptions(id) ON DELETE CASCADE,
    priority            INTEGER NOT NULL DEFAULT 100,   -- lower runs first
    status              TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    stage               TEXT,
    attempts            INTEGER NOT NULL DEFAULT 0,
    max_attempts        INTEGER NOT NULL DEFAULT 3,
    run_after           TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_at           TIMESTAMPTZ,
    locked_by           TEXT,
    last_error          TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at        TIMESTAMPTZ
);
CREATE INDEX processing_jobs_claim_idx ON processing_jobs (status, priority, run_after, id);
CREATE INDEX processing_jobs_document_idx ON processing_jobs (document_id);
CREATE INDEX processing_jobs_jd_idx ON processing_jobs (job_description_id);
