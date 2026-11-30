-- featureos:export-anywhere@1.0.1
-- Export anywhere: files are built in the browser. A large export is built in the background and then kept here for
-- 24 hours, so the bell and an e-mail can bring a link to it. Only the person who made it can download it.
CREATE TABLE IF NOT EXISTS export_artefacts (
    id          UUID PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source      TEXT NOT NULL,
    filename    TEXT NOT NULL,
    mime_type   TEXT NOT NULL,
    size        BIGINT NOT NULL CHECK (size >= 0),
    rows        INTEGER NOT NULL DEFAULT 0,
    storage_path TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS export_artefacts_user ON export_artefacts (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS export_artefacts_expires ON export_artefacts (expires_at);
