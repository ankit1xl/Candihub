-- A mailbox can sign in with its own Google OAuth app instead of the shared one.
--
-- Each Google Workspace organisation can then use its own Google Cloud project set to "Internal": no publishing,
-- no verification and no 7-day expiry. A mailbox without its own Client ID keeps using mail_oauth_client.
--
-- 'pending': a mailbox being added with its own app, waiting for the Google sign-in to tell its address. It is
-- not listed and is removed when the sign-in is never finished.
ALTER TABLE mail_connections ADD COLUMN client_id TEXT;
ALTER TABLE mail_connections ADD COLUMN client_secret_enc TEXT;   -- encrypted (Fernet)

ALTER TABLE mail_connections DROP CONSTRAINT IF EXISTS mail_connections_status_check;
ALTER TABLE mail_connections ADD CONSTRAINT mail_connections_status_check
    CHECK (status IN ('pending', 'not_connected', 'connected', 'error', 'reauth_required'));
