-- featureos:global-header@1.0.0
-- Global header: the bell's notifications and the global search index.

-- One row per recipient (app/services/notifications.py: notify()). `parts` is structured text, never HTML:
-- [{"text": "5 new CVs", "bold": true}, {"text": " arrived from "}, ...]. read_at is set once, so repeating it is harmless.
CREATE TABLE IF NOT EXISTS notifications (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    parts       JSONB NOT NULL,
    href        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    read_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS notifications_user_read ON notifications (user_id, read_at);
CREATE INDEX IF NOT EXISTS notifications_user_created ON notifications (user_id, id DESC);

-- One index every module contributes to on the same shape (app/services/search.py). `restricted` is not stored: it
-- is worked out per caller from `roles` (empty = everyone) and `owner_id`. The *_norm columns are lower-cased with
-- accents removed, so "jose" finds "José".
CREATE TABLE IF NOT EXISTS search_documents (
    id          BIGSERIAL PRIMARY KEY,
    module      TEXT NOT NULL,
    type        TEXT NOT NULL,
    ref_id      TEXT NOT NULL,
    title       TEXT NOT NULL,
    sub         TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT '',
    date        TIMESTAMPTZ NOT NULL,
    href        TEXT NOT NULL,
    owner_id    BIGINT REFERENCES users(id) ON DELETE SET NULL,
    roles       TEXT[] NOT NULL DEFAULT '{}',
    title_norm  TEXT NOT NULL,
    sub_norm    TEXT NOT NULL DEFAULT '',
    ref_norm    TEXT NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (module, ref_id)
);
CREATE INDEX IF NOT EXISTS search_documents_module ON search_documents (module);
CREATE INDEX IF NOT EXISTS search_documents_date ON search_documents (date);
