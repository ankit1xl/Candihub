-- featureos:mail-summary@1.0.0
-- Email settings: each person chooses, per kind of email, Now, Summary or Off (app/services/email_kinds.py,
-- email_gate.py, email_summary.py, email_settings.py). Important emails (sign-in codes, export links) never pass here.
--
-- * email_pref_people: one row per person who opened or saved Email settings: their time zone, and whether they
--   saved their own choices (until then, "Default for everyone" applies).
-- * email_pref_settings: one choice and schedule per person and kind. user_id NULL = "Default for everyone" (super
--   admin). is_own = false marks a schedule row the summary job made from the default for someone with no own row.
-- * email_pref_events: one row per activity that would have been one email, shared by everyone who queues it.
--   Only what the single email showed; never a code, link token, password or IP address. dedupe_key makes a second
--   insert of the same activity reuse the first.
-- * email_pref_queue: one row per person and event; delivery_id is set when a summary (or a Now email) claims it.
-- * email_pref_deliveries: every summary and every ordinary Now email to a person, with its status, tries and the
--   message itself until it is sent (so a retry sends the same email). Tests are never stored.
-- Platform tables: no company_id column of their own and no row-level security, like smtp_servers; the API checks
-- the signed-in person on every call. No data steps: nothing like this existed before (no email preferences, no
-- revision 1 of this module).

CREATE TABLE email_pref_people (
    user_id          BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    time_zone        TEXT CHECK (time_zone IS NULL OR length(time_zone) BETWEEN 1 AND 64),
    has_own_settings BOOLEAN NOT NULL DEFAULT false,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE email_pref_settings (
    id              BIGSERIAL PRIMARY KEY,
    user_id         BIGINT REFERENCES users(id) ON DELETE CASCADE,
    kind_key        TEXT NOT NULL CHECK (kind_key ~ '^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$' AND length(kind_key) <= 80),
    delivery        TEXT NOT NULL CHECK (delivery IN ('IMMEDIATE', 'CONSOLIDATED', 'DISABLED')),
    frequency       TEXT NOT NULL DEFAULT 'DAILY' CHECK (frequency IN ('HOURLY', 'EVERY_N_HOURS', 'DAILY', 'WEEKLY')),
    every_hours     INTEGER NOT NULL DEFAULT 4 CHECK (every_hours IN (2, 3, 4, 6, 8, 12)),
    time_of_day     TEXT NOT NULL DEFAULT '18:00' CHECK (time_of_day ~ '^([01][0-9]|2[0-3]):(00|15|30|45)$'),
    weekdays        SMALLINT[] NOT NULL DEFAULT '{1,2,3,4,5}'
                    CHECK (weekdays <@ '{1,2,3,4,5,6,7}'::SMALLINT[] AND cardinality(weekdays) <= 7),
    send_when_empty BOOLEAN NOT NULL DEFAULT false,
    is_own          BOOLEAN NOT NULL DEFAULT true,
    period_start    TIMESTAMPTZ,
    next_run_at     TIMESTAMPTZ,
    flush_at        TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (frequency <> 'WEEKLY' OR delivery <> 'CONSOLIDATED' OR cardinality(weekdays) >= 1)
);
-- NULL user_id counts as different in a plain unique index, so the default gets its own.
CREATE UNIQUE INDEX email_pref_settings_person_kind ON email_pref_settings (user_id, kind_key) WHERE user_id IS NOT NULL;
CREATE UNIQUE INDEX email_pref_settings_default_kind ON email_pref_settings (kind_key) WHERE user_id IS NULL;
CREATE INDEX email_pref_settings_due_idx ON email_pref_settings (delivery, next_run_at) WHERE user_id IS NOT NULL;
CREATE INDEX email_pref_settings_flush_idx ON email_pref_settings (flush_at) WHERE flush_at IS NOT NULL;

CREATE TABLE email_pref_events (
    id            BIGSERIAL PRIMARY KEY,
    kind_key      TEXT NOT NULL CHECK (length(kind_key) <= 80),
    company_id    BIGINT REFERENCES companies(id) ON DELETE CASCADE,
    occurred_at   TIMESTAMPTZ NOT NULL,
    actor_user_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
    subject_type  TEXT CHECK (subject_type IS NULL OR length(subject_type) <= 40),
    subject_id    TEXT CHECK (subject_id IS NULL OR length(subject_id) <= 80),
    unique_key    TEXT CHECK (unique_key IS NULL OR length(unique_key) <= 200),
    details       JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (octet_length(details::text) <= 2048),
    link_path     TEXT CHECK (link_path IS NULL OR (link_path LIKE '/%' AND length(link_path) <= 500)),
    dedupe_key    TEXT NOT NULL UNIQUE CHECK (length(dedupe_key) BETWEEN 1 AND 200),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX email_pref_events_kind_idx ON email_pref_events (kind_key, occurred_at);
CREATE INDEX email_pref_events_created_idx ON email_pref_events (created_at);

CREATE TABLE email_pref_deliveries (
    id              BIGSERIAL PRIMARY KEY,
    user_id         BIGINT REFERENCES users(id) ON DELETE SET NULL,
    to_email        TEXT NOT NULL CHECK (length(to_email) BETWEEN 3 AND 320),
    kind_key        TEXT NOT NULL CHECK (length(kind_key) <= 80),
    type            TEXT NOT NULL CHECK (type IN ('IMMEDIATE', 'CONSOLIDATED')),
    period_start    TIMESTAMPTZ,
    period_end      TIMESTAMPTZ,
    time_zone       TEXT CHECK (time_zone IS NULL OR length(time_zone) <= 64),
    event_count     INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
    unique_count    INTEGER NOT NULL DEFAULT 0 CHECK (unique_count >= 0),
    scheduled_for   TIMESTAMPTZ,
    status          TEXT NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING', 'SENDING', 'SENT', 'RETRYING', 'FAILED', 'SKIPPED')),
    attempts        INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    next_attempt_at TIMESTAMPTZ,
    lease_until     TIMESTAMPTZ,
    last_error      TEXT CHECK (last_error IS NULL OR length(last_error) <= 500),
    skip_reason     TEXT CHECK (skip_reason IS NULL OR length(skip_reason) <= 200),
    subject         TEXT NOT NULL DEFAULT '' CHECK (length(subject) <= 400),
    body_text       TEXT,
    body_html       TEXT,
    sent_at         TIMESTAMPTZ,
    dedupe_key      TEXT NOT NULL UNIQUE CHECK (length(dedupe_key) BETWEEN 1 AND 200),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX email_pref_deliveries_due_idx ON email_pref_deliveries (status, next_attempt_at);
CREATE INDEX email_pref_deliveries_person_idx ON email_pref_deliveries (user_id, created_at DESC, id DESC);
CREATE INDEX email_pref_deliveries_created_idx ON email_pref_deliveries (created_at DESC, id DESC);

CREATE TABLE email_pref_queue (
    id          BIGSERIAL PRIMARY KEY,
    event_id    BIGINT NOT NULL REFERENCES email_pref_events(id) ON DELETE CASCADE,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind_key    TEXT NOT NULL CHECK (length(kind_key) <= 80),
    delivery_id BIGINT REFERENCES email_pref_deliveries(id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (event_id, user_id)
);
CREATE INDEX email_pref_queue_person_idx ON email_pref_queue (user_id, kind_key, delivery_id);
CREATE INDEX email_pref_queue_delivery_idx ON email_pref_queue (delivery_id) WHERE delivery_id IS NOT NULL;
