-- AI summary of a candidate, written on request from the stored profile (one per candidate).
-- input_hash identifies the exact profile data, prompt and model the summary was written from:
-- when the profile changes (new CV version, edits, merges) the summary is shown as out of date.
CREATE TABLE candidate_ai_summaries (
    candidate_id    BIGINT PRIMARY KEY REFERENCES candidates(id) ON DELETE CASCADE,
    document_id     BIGINT REFERENCES candidate_documents(id) ON DELETE SET NULL,
    input_hash      TEXT NOT NULL,
    model           TEXT NOT NULL,
    prompt_version  TEXT NOT NULL,
    content         JSONB NOT NULL,
    created_by      BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
