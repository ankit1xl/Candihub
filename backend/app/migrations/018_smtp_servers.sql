-- featureos:multi-smtp@1.0.0
-- Outgoing email through several SMTP servers, in order, with automatic failover (app/services/mailer.py,
-- app/services/mail_servers.py). One pool per deployment, managed by the super admin in Settings → Outgoing email.
--
-- * smtp_servers: each server. The password is encrypted (Fernet, app/services/crypto.py, the same key as the AI key
--   and the Gmail secrets) and never returned. Health (last success / failure, the last reason, failures in a row) is
--   written by every send, check and test; it is shown, never used to skip a server. Only enabled = false takes a
--   server out of the sending order (priority, then created_at).
-- * smtp_events: the activity history (checks, tests, failovers, simulations, settings changes). Real product mail
--   never stores a recipient here. Rows are removed after 90 days by the worker.
-- * The single server saved before this migration (app_settings 'smtp_settings') becomes the first server, so mail
--   keeps going out the moment this is deployed. That row is left in place, unread.
-- Platform tables: no company_id and no row-level security, like app_settings.

CREATE TABLE smtp_servers (
    id                   BIGSERIAL PRIMARY KEY,
    name                 TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    priority             INTEGER NOT NULL DEFAULT 100 CHECK (priority BETWEEN 0 AND 100000),
    enabled              BOOLEAN NOT NULL DEFAULT true,
    provider             TEXT NOT NULL DEFAULT 'CUSTOM'
                         CHECK (provider IN ('GMAIL', 'OUTLOOK', 'ZOHO', 'BREVO', 'SENDGRID', 'MAILGUN', 'SES', 'SMTP2GO',
                                             'MAILTRAP', 'CUSTOM')),
    host                 TEXT NOT NULL CHECK (length(host) BETWEEN 1 AND 255),
    port                 INTEGER NOT NULL CHECK (port BETWEEN 1 AND 65535),
    security             TEXT NOT NULL DEFAULT 'starttls' CHECK (security IN ('starttls', 'ssl', 'none')),
    username             TEXT CHECK (username IS NULL OR length(username) BETWEEN 1 AND 320),
    password_enc         TEXT,
    from_email           TEXT NOT NULL CHECK (length(from_email) BETWEEN 3 AND 320),
    from_name            TEXT NOT NULL CHECK (length(from_name) BETWEEN 1 AND 120),
    last_success_at      TIMESTAMPTZ,
    last_failure_at      TIMESTAMPTZ,
    last_error           TEXT CHECK (last_error IS NULL OR length(last_error) <= 500),
    consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX smtp_servers_order_idx ON smtp_servers (enabled, priority, created_at);

CREATE TABLE smtp_events (
    id             BIGSERIAL PRIMARY KEY,
    type           TEXT NOT NULL CHECK (type IN ('CONNECTION_CHECK', 'TEST_EMAIL', 'FAILOVER', 'DELIVERED',
                                                 'DELIVERY_FAILED', 'SIMULATION', 'SETTINGS')),
    server_id      BIGINT REFERENCES smtp_servers(id) ON DELETE SET NULL,
    server_name    TEXT NOT NULL CHECK (length(server_name) <= 200),
    ok             BOOLEAN,
    classification TEXT CHECK (classification IN ('TRANSIENT', 'SERVER_FATAL', 'MESSAGE_FATAL')),
    position       INTEGER CHECK (position >= 1),
    detail         TEXT NOT NULL CHECK (length(detail) <= 500),
    recipient      TEXT CHECK (recipient IS NULL OR length(recipient) <= 320),
    actor_id       BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX smtp_events_created_idx ON smtp_events (created_at DESC, id DESC);
CREATE INDEX smtp_events_type_idx ON smtp_events (type, created_at DESC);

-- The server saved before (one row in app_settings) becomes the Primary. Idempotent: only into an empty table.
INSERT INTO smtp_servers (name, priority, enabled, provider, host, port, security, username, password_enc,
                          from_email, from_name, last_success_at, created_at, updated_at)
SELECT 'Main server', 10, true,
       CASE lower(s.value->>'host')
           WHEN 'smtp.gmail.com' THEN 'GMAIL'
           WHEN 'smtp-mail.outlook.com' THEN 'OUTLOOK'
           WHEN 'smtp.office365.com' THEN 'OUTLOOK'
           WHEN 'smtp.zoho.com' THEN 'ZOHO'
           WHEN 'smtp.zoho.eu' THEN 'ZOHO'
           WHEN 'smtp.zoho.in' THEN 'ZOHO'
           WHEN 'smtp.zoho.com.au' THEN 'ZOHO'
           WHEN 'smtp-relay.brevo.com' THEN 'BREVO'
           WHEN 'smtp.sendgrid.net' THEN 'SENDGRID'
           WHEN 'smtp.mailgun.org' THEN 'MAILGUN'
           WHEN 'smtp.eu.mailgun.org' THEN 'MAILGUN'
           WHEN 'mail.smtp2go.com' THEN 'SMTP2GO'
           WHEN 'sandbox.smtp.mailtrap.io' THEN 'MAILTRAP'
           ELSE CASE WHEN lower(s.value->>'host') ~ '^email-smtp\.[a-z0-9-]+\.amazonaws\.com$' THEN 'SES' ELSE 'CUSTOM' END
       END,
       lower(s.value->>'host'),
       COALESCE((s.value->>'port')::int,
                CASE s.value->>'security' WHEN 'ssl' THEN 465 WHEN 'none' THEN 25 ELSE 587 END),
       COALESCE(NULLIF(s.value->>'security', ''), 'starttls'),
       NULLIF(s.value->>'username', ''),
       NULLIF(s.value->>'password_enc', ''),
       lower(s.value->>'from_email'),
       left(COALESCE(NULLIF(btrim(s.value->>'from_name'), ''), 'Candihub'), 120),
       (s.value->>'checked_at')::timestamptz,
       COALESCE((s.value->>'updated_at')::timestamptz, now()),
       now()
FROM app_settings s
WHERE s.key = 'smtp_settings'
  AND COALESCE(s.value->>'host', '') <> ''
  AND COALESCE(s.value->>'from_email', '') <> ''
  AND NOT EXISTS (SELECT 1 FROM smtp_servers);
