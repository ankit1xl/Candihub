<!-- featureos:multi-smtp@1.0.0 -->
# Several SMTP servers with automatic failover: findings (spec multi-smtp 1.0.0, §3)

Written before building, updated after. Date: 2026-12-09.

## The project

| Looked for | Found in Candihub |
| --- | --- |
| Every place that sends email | One SMTP mailer, `backend/app/services/mailer.py` (Python `smtplib`), used by sign-in codes (`services/login_code.py`), export links (`api/exports.py`) and page performance alerts (`perf/monitor.py`). All three send in the background (`send_detached`, or the worker thread). No API SDK, no `SMTP_*` environment variables |
| An existing SMTP screen or store | **Settings → Outgoing email** (`frontend/src/pages/SettingsPage.tsx`, `MailSettingsCard`) saving **one** server as the `smtp_settings` row of `app_settings`, through `PUT/DELETE /api/settings/email` (`api/admin.py`), with a check before saving and a test email |
| Rejection emails | Sent through each company's own Gmail inbox (`mail/rejections.py`, `gmail.send`), so they come from the address the CV was sent to. A separate channel on purpose: left alone, not routed through the pool |
| Roles | `super_admin` administers the whole deployment; `developer`, `manager`, `recruiter`, `employee` belong to one company |
| Settings page | One page with a section list (`?tab=`); the Outgoing email section is already super-admin only |
| Secrets | `backend/app/crypto.py`: Fernet, key derived from `CREDENTIALS_KEY`, else `JWT_SECRET` |
| ORM, migrations, jobs, locking | SQLAlchemy 2 on PostgreSQL; numbered SQL files in `backend/app/migrations/` run on start-up; worker threads in `worker/runner.py`; PostgreSQL advisory locks for once-per-cluster jobs |
| Audit log, toasts, dialogs, switches, dark mode | `services/audit.py` (category = first segment of the action), sonner toasts, `Dialog`/`Switch`/`Tabs`/`Badge` in `components/ui.tsx`, `.dark` theme in `index.css` |
| Proxy timeout | No proxy config in the repository (a `Dockerfile` only). Product email never waits in a request. A check or test talks to one server and gives up within 10 s to connect and 20 s per command |

## Mode: Extend

Evidence: SMTP settings stored in the database and managed on a screen (`services/mailer.py`, `api/admin.py`,
`SettingsPage.tsx`). The existing mailer became the pool. No second mail system was added, and the old routes and the
section's name are kept.

## Role: super admin

Candihub has a platform role, `super_admin`, above the per-company roles. Every new route depends on `SuperAdmin`
(`app.security`), so other roles get `403` whatever the screen shows.

## Decisions taken with the user before building

1. **Names:** the section keeps its name, **Outgoing email** (the spec says "SMTP"), and the old `/api/settings/email`
   routes keep working: they now read and edit the Primary server. The spec's rule "names in the project win" (§3.2).
2. **Encryption key:** passwords use the existing Fernet helper in `crypto.py`. No new environment variable.
3. **Check before saving:** as before, a server is only saved after it connects and signs in. A failed check returns
   `400 CHECK_FAILED` with the reason and the step that failed, and nothing is saved.
4. **Username stays optional:** some relays take mail without sign-in. A password is required only with a username.
5. **Duplicates:** a new server with the same host, port and username as another is refused (`409
   SMTP_SERVER_DUPLICATE`). Existing duplicates, which cannot exist after the migration, would stay editable.

## Mapping (§3.2)

| Spec | Candihub |
| --- | --- |
| Server table §10.1 | New `smtp_servers` table (migration `018_smtp_servers.sql`). The old single row was a JSON value, not a table, so it is copied in as "Main server" with priority 10, its provider read from the host, and its last check as `last_success_at`. The old row is left in `app_settings` and is no longer read |
| Events §10.2 | New `smtp_events` table, 90-day retention |
| Pool §6 | `mailer.deliver()`: active servers in order, each tried once. Rules in `services/mail_failover.py` (pure, unit-tested) |
| Presets §6.4 | `services/mail_servers.py` `PRESETS`: all of Appendix B.1. Candihub had no preset list before |
| Routes §11 | `api/outgoing_mail.py`, under `/api/settings/email/…` |
| Jobs §12 | Worker thread `ats-mail-health`, once a minute, advisory lock 724005. Markers in `app_meta` |
| Screens §7 | `frontend/src/components/outgoing-mail/`, replacing the single-server card. Loaded on demand |

## Where this differs from the spec, and why

- **Test endpoints answer `200` with a body** (the spec says `204`), so the screen can show the server, subject and time
  of the email that was sent. A failed test is `502 EMAIL_SEND_FAILED` with the reason, as the spec says.
- **Audit actions** follow the project's style: `settings.mail_server_created`, `_updated`, `_deleted`, `_checked`,
  `_tested`, `settings.mail_config_tested`, `settings.mail_servers_reordered`. They land in the Settings category.
- **A refused sender address** (`MAIL FROM` refused) counts as a server problem and moves on to the next server. Each
  server has its own sender, so the next one may accept it.
- **Private hosts:** outside development, a host that resolves to a private or loopback address is refused, with no
  switch. In development (`ENVIRONMENT=development`) private hosts are allowed so a local catcher can be used. "No
  encryption" is accepted only for a host whose every address is loopback, and only in development.
- **Phone layout:** dialogs use the project's centred `Dialog` rather than bottom sheets, like every other dialog in
  Candihub. Below 640 px two sub-tabs read **Order** and **Simulator** so the four tabs and their counts fit a 360 px
  screen.
- **Tab counts:** Servers shows the number of servers, Activity the number of events kept.

## What now behaves differently

- Several servers can be saved; when one fails, the email goes through the next (once).
- A duplicate host + port + username is refused.
- Checks and test emails are rate-limited per super admin: 30 connection checks an hour (saving a changed connection
  counts as one) and 10 test emails an hour.
- The sign-in-code option shows when at least one server is **active** (it showed when the one server was saved).
- A stored password is never sent to a new host: changing the host or username asks for the password again.
- Every failover, delivery after a failover, failed delivery, test, check and settings change is in the Activity history.

## Security checks

- Passwords: encrypted with Fernet, never returned (`hasPassword` only), redacted from every stored reason. The
  integration test `test_no_plain_password_anywhere` searches responses, `smtp_servers`, `smtp_events` and
  `audit_logs` for the typed password.
- Real mail never stores its recipient; test emails and simulations do, for the super admin's own history.
- Every route is super-admin only and rate-limited where it opens a connection.

## Tests

- `backend/tests/test_mail_failover.py`: 97 unit cases (classification, the decision rules, the delivery plan,
  redaction, presets, validation, the simulator, the host policy).
- `backend/tests/test_multi_smtp_integration.py`: 28 tests on a real PostgreSQL database (the migration copy, every
  route, roles, validation, duplicates, password rules, order and stale orders, checks, tests, rate limits, the
  simulator, real failover through local servers, refused recipients, the old routes, paging, the health job, clean-up,
  no plain password anywhere).
- `frontend/src/lib/outgoingMail.test.ts`: 23 cases (autofill never overwriting, host mismatch, regions, port advice,
  validation, edit payloads, error mapping, order helpers, simulator scenarios).
- Full suites on 2026-12-09: backend 360 unit and 207 integration tests passing, frontend 163 tests, type-check and
  build passing.

## Checked in the browser (2026-12-09)

With `ENVIRONMENT=development` and two local SMTP catchers on ports 2525 and 2526:

- Added servers through the form (validation summary, field errors, Zoho autofill and region, the wrong-host warning
  and its fix, duplicate refused, a dead port refused before saving, no encryption to a public host refused).
- Real failover: with the first two servers down, a real sign-in code email arrived through the 3rd. The history
  showed two **Failover** rows and one **Delivered after failover** row, and both cards read **Failing**. With every
  server down the error names the last answer; a refused recipient stopped at once and did not count against the server.
- Connection check, test email, sending order (arrows, Make primary, drag, Save, stale order refused), choose a new
  Primary, delete the Primary, switch off the only active server, discard guard, simulator, Activity.
- 360, 390, 640, 820, 1024 and 1440 px with no horizontal scroll; light and dark; keyboard only (tabs with arrow keys,
  Escape closes only the top dialog and returns focus). No console errors and no server errors.
