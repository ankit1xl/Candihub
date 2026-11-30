-- Rate limiting (app/services/rate_limit.py).
-- One row per counted request: sign-in attempts and requests that start AI work. A request that costs more than
-- one unit (an upload of several CVs) stores its cost. Rows older than a day are deleted by the app.
CREATE TABLE IF NOT EXISTS rate_limit_hits (
    id      BIGSERIAL PRIMARY KEY,
    bucket  TEXT NOT NULL,
    key     TEXT NOT NULL,
    cost    INTEGER NOT NULL DEFAULT 1 CHECK (cost > 0),
    at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS rate_limit_hits_lookup ON rate_limit_hits (bucket, key, at);
CREATE INDEX IF NOT EXISTS rate_limit_hits_at ON rate_limit_hits (at);
