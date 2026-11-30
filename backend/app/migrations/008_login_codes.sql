-- featureos:sign-in-code@1.0.0
-- Sign in with an email code (app/services/login_code.py).
-- One live code per address: a new code replaces the old one (upsert on email) and resets the attempt count.
-- Only the SHA-256 hash of the code is stored. Using a code deletes its row in the same transaction that checks it.
CREATE TABLE IF NOT EXISTS login_codes (
    id          BIGSERIAL PRIMARY KEY,
    email       TEXT NOT NULL UNIQUE,
    code_hash   TEXT NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS login_codes_expires_at ON login_codes (expires_at);
