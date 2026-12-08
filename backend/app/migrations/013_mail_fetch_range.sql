-- Fetch older CVs: the dates each fetch covered, so the Pipeline can say "50 e-mails received from 21 Nov to 23 Nov".
-- oldest_at / newest_at: the oldest and newest e-mail it checked. (cursor_at is where the next batch lists from; it can
-- pass e-mails that were already checked, so it is not the same thing.)
ALTER TABLE mail_fetches ADD COLUMN oldest_at TIMESTAMPTZ;
ALTER TABLE mail_fetches ADD COLUMN newest_at TIMESTAMPTZ;

-- Fetches made before these columns: one fetch after another walks back from where the previous one stopped, so each
-- covered the e-mails of its inbox from its own cursor up to where the one before it had reached.
WITH spans AS (
    SELECT id, mailbox, cursor_at,
           COALESCE(LAG(cursor_at) OVER (PARTITION BY connection_id, received_before ORDER BY id), received_before) AS upper_at
    FROM mail_fetches
    WHERE cursor_at IS NOT NULL AND checked > 0
)
UPDATE mail_fetches f
SET oldest_at = r.oldest, newest_at = r.newest
FROM spans s
CROSS JOIN LATERAL (SELECT MIN(m.received_at) AS oldest, MAX(m.received_at) AS newest FROM mail_messages m
                    WHERE m.mailbox = s.mailbox AND m.received_at >= s.cursor_at AND m.received_at < s.upper_at) r
WHERE f.id = s.id;
