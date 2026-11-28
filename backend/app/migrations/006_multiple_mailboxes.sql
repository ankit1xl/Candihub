-- Several Gmail mailboxes feed the pipeline.
--
-- * mail_oauth_client: the Google OAuth app (Client ID / secret). One app signs in any number of mailboxes.
-- * mail_connections: one row per mailbox (its own refresh token, status, schedule and import start date).
-- * mail_messages: each e-mail belongs to the mailbox it was read from. "Already imported" is checked per mailbox,
--   because Gmail message ids are only unique within one account. The mailbox address is kept as text, so a
--   mailbox that is removed and added again never imports its old e-mails a second time.

-- ---------------------------------------------------------------- the Google OAuth app
CREATE TABLE mail_oauth_client (
    id                 SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    client_id          TEXT,
    client_secret_enc  TEXT,           -- encrypted (Fernet)
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO mail_oauth_client (id, client_id, client_secret_enc)
SELECT 1, client_id, client_secret_enc FROM mail_connections
WHERE id = 1 AND (client_id IS NOT NULL OR client_secret_enc IS NOT NULL);

-- ---------------------------------------------------------------- one row per mailbox
ALTER TABLE mail_connections DROP CONSTRAINT IF EXISTS mail_connections_id_check;
ALTER TABLE mail_connections ALTER COLUMN id DROP DEFAULT;
ALTER TABLE mail_connections ALTER COLUMN id TYPE BIGINT;
CREATE SEQUENCE mail_connections_id_seq OWNED BY mail_connections.id;
SELECT setval('mail_connections_id_seq', GREATEST((SELECT COALESCE(MAX(id), 0) FROM mail_connections), 1),
              (SELECT COUNT(*) > 0 FROM mail_connections));
ALTER TABLE mail_connections ALTER COLUMN id SET DEFAULT nextval('mail_connections_id_seq');
ALTER TABLE mail_connections DROP COLUMN client_id;
ALTER TABLE mail_connections DROP COLUMN client_secret_enc;
ALTER TABLE mail_connections ADD COLUMN label TEXT;
ALTER TABLE mail_connections ADD COLUMN created_at TIMESTAMPTZ NOT NULL DEFAULT now();
UPDATE mail_connections SET email = lower(email) WHERE email IS NOT NULL;

-- ---------------------------------------------------------------- e-mails belong to a mailbox
ALTER TABLE mail_messages ADD COLUMN mailbox TEXT;
ALTER TABLE mail_messages ADD COLUMN connection_id BIGINT REFERENCES mail_connections(id) ON DELETE SET NULL;
UPDATE mail_messages m SET mailbox = c.email, connection_id = c.id
FROM mail_connections c WHERE c.id = 1 AND c.email IS NOT NULL;
UPDATE mail_messages SET mailbox = '' WHERE mailbox IS NULL;   -- e-mails of an unknown mailbox (none expected)
ALTER TABLE mail_messages ALTER COLUMN mailbox SET NOT NULL;
ALTER TABLE mail_messages DROP CONSTRAINT IF EXISTS mail_messages_gmail_id_key;
ALTER TABLE mail_messages ADD CONSTRAINT mail_messages_mailbox_gmail_uq UNIQUE (mailbox, gmail_id);
CREATE INDEX mail_messages_connection_idx ON mail_messages (connection_id);

-- A row that never had a mailbox (only held the OAuth app) carries nothing any more.
DELETE FROM mail_connections WHERE email IS NULL AND refresh_token_enc IS NULL;
CREATE UNIQUE INDEX mail_connections_email_uq ON mail_connections (email) WHERE email IS NOT NULL;
