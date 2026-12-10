<!-- featureos:sign-in-code@1.0.0 featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0 featureos:multi-smtp@1.0.0 featureos:mail-summary@1.0.0 featureos:scheduled-reports-module@1.0.10 -->
# Candihub: AI-powered ATS & candidate matching

HR uploads CVs (or they arrive automatically from the HR Gmail inbox) and job descriptions.
Each CV is processed **once**: text is extracted, AI turns it into validated structured data,
and section-level embeddings are stored in PostgreSQL + pgvector. When a job description is
confirmed, only the JD is processed. Every CV is then scored **automatically** against every
open job with a deterministic, fixed fitness function (database operations and math, no AI
calls), with an explanation and CV evidence for every score.

See [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) for the architecture,
scoring formulas and technical decisions.

```
backend/    FastAPI, SQLAlchemy, worker, pipelines, matching engine, tests
frontend/   React + TypeScript + Tailwind (Vite)
scripts/    Windows setup scripts (pgvector build, local database, dev launcher)
docs/       Implementation plan & decisions
```

## Setup (Windows, development)

Prerequisites: Python 3.12+, Node 20+, PostgreSQL 18, Visual Studio Build Tools (C++).

1. **Build pgvector** from the official source into `.dev\pgvector` (no admin rights):
   ```powershell
   .\scripts\setup-pgvector.ps1
   ```
2. **Create the local development database** (`.dev\pgdata`, port 5433; your system
   PostgreSQL service is not touched):
   ```powershell
   .\scripts\db-init.ps1
   ```
   *Alternative:* install pgvector into your existing PostgreSQL (admin PowerShell, `nmake /F Makefile.win install`
   in `.dev\pgvector-src` with `PGROOT` set) and point `DATABASE_URL` at it.
3. **Configure the backend**: copy `backend\.env.example` to `backend\.env`, then set
   `JWT_SECRET` and the super admin's `SUPER_ADMIN_EMAIL` / `SUPER_ADMIN_PASSWORD`. After signing in, the super admin
   enters the OpenAI API key in **Settings → AI & processing** (checked with OpenAI and stored encrypted).
4. **Install dependencies** (already done if you are reading this after the initial build):
   ```powershell
   cd backend; python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt; cd ..
   cd frontend; npm install; cd ..
   ```
5. **Run**:
   ```powershell
   .\scripts\dev.ps1
   ```
   Open http://localhost:5173 and sign in with the bootstrap super admin. API docs: http://127.0.0.1:8000/api/docs.

Migrations run automatically on start-up (`python -m app.cli migrate` to run them manually;
`python -m app.cli create-super-admin` creates the super admin interactively when there is none).

## Companies, accounts and roles

Candihub hosts several **companies** on one installation (the data that existed before companies became
**1XL Infra**). Each company's candidates, CVs, jobs, scores, inboxes, rejection e-mails, exports, search index and
audit log are sealed off from every other company, and from the super admin (except its read-only company view,
below), in two layers:

- **The database** (PostgreSQL row-level security, migration `015_companies.sql`): every company table carries
  `company_id`, its policy only shows rows of the company set for the current transaction (`app.company_id`), and with
  no company set a table shows nothing. The API connects as the `candihub_app` role, which cannot bypass these
  policies, even on a development database whose login user is a superuser. Cross-company references are impossible
  (composite foreign keys), and stored files live under a per-company folder.
- **The API**: every route checks the caller's role and company; a record of another company answers 404, as if it
  did not exist. Background work (the worker, the Gmail poller, fetching older CVs, rejection e-mails) lists due work
  across companies and then handles each item inside its own company.

The super admin adds a company together with its first **developer** account (name, e-mail, password), so no company
starts without someone to run it; if either is refused, neither is saved. A company also has a region and currency
and an optional profile (migration `016_company_profile.sql`): logo, legal name, website, support e-mail and phone,
office address, VAT / TRN, brand colour and tagline, all editable later from **Edit company**. The logo (PNG, JPG,
WebP or SVG, 2 MB at most) is recognised by its bytes, SVGs with scripts or outside links are refused, and it is
served only to the super admin and the company's own people, who see it next to the company's name in the header.

| | Super admin (exactly one, no company) | Developer | Recruiter | Employee (read-only) |
|---|---|---|---|---|
| Companies: create, rename, switch off/on, delete (type the name) | ✓ | | | |
| Each company's totals (CVs received/evaluated, candidates, jobs, scores, accounts, inboxes): **numbers only** | ✓ | | | |
| See the company's dashboard, pipeline, candidates, jobs, scores, processing | only in a **read-only company view** | ✓ | ✓ | ✓ |
| Upload CVs, create/edit jobs, shortlist, edit/archive/delete candidates, resolve duplicates, retry, fetch older CVs | | ✓ | ✓ | |
| Accounts: add, change role, rename, reset password, deactivate | ✓ any company | ✓ own company | | |
| Gmail inboxes: connect, switch off, own Google app, remove | ✓ any company | ✓ own company | | |
| Rejection e-mails | | ✓ | ✓ | |
| Audit log | platform events | own company's | | |
| AI & processing | AI key, models, limits, re-embed all | status and usage, re-process own CVs | | |
| Platform overview, scoring model, outgoing email, shared Google app, uploads, data retention | ✓ | scoring model (read-only) | | |
| Change own password (Settings → My account) | ✓ | ✓ | ✓ | ✓ |

- An account belongs to one company for good; e-mail addresses are unique across companies, so signing in needs no
  company picker. Nobody can change their own role or switch off their own account.
- **Switching a company off** signs its people out (their next request answers 401, sign-in answers 403) and stops
  its inboxes; nothing is deleted. **Deleting** erases the company's records, files, inboxes, audit log and accounts.
- A new company starts empty: the super admin adds its first developer in **Settings → Users** (or from the company
  on the **Companies** page), and the developer takes it from there.
- **Read-only company view**: on a company's page the super admin can **View company** and see it as its employees
  do (dashboard, pipeline, candidates, jobs, scores, CV pages), under a strip with **Exit company view**. Nothing can
  change: the session carries the company (`POST /api/companies/{id}/view`, left with `POST /api/auth/view/exit` or by
  signing out, the session's end unchanged), every request that would write answers 403, and the database
  transaction is read-only, so PostgreSQL refuses any write that gets that far. Settings, notifications, exports and
  original CV files stay out of it. Starting and leaving are recorded in the platform's audit log and the company's,
  and so is every candidate profile opened, under the super admin's name. A company that is deleted ends the view.

**The super admin is defined in the environment** (`backend/.env` locally, the server's environment in
production): `SUPER_ADMIN_EMAIL`, `SUPER_ADMIN_PASSWORD` and optionally `SUPER_ADMIN_NAME`
(`ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_NAME` are accepted too). On every start of the API:

- the account is created if it does not exist (or promoted and re-activated if it does);
- its password is updated when `SUPER_ADMIN_PASSWORD` changed, so to change it, edit the value and restart;
- a different `SUPER_ADMIN_EMAIL` hands the role over; the previous super admin keeps no company and is switched
  off (kept for the audit trail).

Each change is recorded in the audit log. Outside development the API refuses to start with only one of the
two values set or with a weak password (at least 10 characters, letters mixed with numbers or symbols).
While these values are set, the super admin's password and the transfer commands are managed only through
them (Settings → My account shows a note instead of the password form). Without them, the super admin is
managed with `python -m app.cli create-super-admin` and `python -m app.cli transfer-super-admin <email>`.

Keep `backend/.env` out of version control (it is in `.gitignore`). In production, set the same keys as
environment variables or through the hosting platform's secret store rather than committing them.

### Signing in with an email code ("Try another way")

Under the password field, **Try another way** lets anyone with an account sign in with a 6-digit code sent to their
email, or find out who can reset their password (their company's developer, else the super admin, in Settings →
Users).

- **Turn it on:** the super admin adds at least one active mail server in **Settings → Outgoing email** (see
  [Outgoing email](#outgoing-email-super-admin) below). Until one is active the option is hidden; on a development
  machine the code is written to the API log instead (tag
  `auth.login-code.DEVELOPMENT_ONLY_no_mail_server`).
- **The rules:** codes last 10 minutes and work once; 5 wrong tries burn a code; one code a minute and five an hour
  per address; the screens never reveal whether an address has an account; a code signs in through the same path as
  a password (same session, same checks, audit entry with `method: email_code`) and a "signed in with an email code"
  notice follows.
- `SIGN_IN_CODE_ENABLED=false` switches it off. Details and the security checklist: `docs/sign-in-code-findings.md`.

## The header: search, notifications and display settings

One header on every signed-in page: collapse the sidebar (a menu button below 1024px) · where you are · **Search
everything** · Upload CVs · a pill with the bell, display settings and your profile · Sign out.

- **Search** (`Ctrl K`, `⌘ K` or `/`): candidates, jobs, pages and actions of your own company and, for developers and the
  super admin, accounts (the super admin is offered pages and accounts only, never candidates or jobs). Results are
  ranked in a fixed order (exact name or reference, then starts with, then title contains, then the context line) and
  filtered by role on the server; a match you may not open is never sent, only counted ("2 more records match but are
  hidden by your role"). **See all** opens `/search` with Module, Type, Status and Updated filters; the address holds
  every filter, so a search can be shared. Searching is limited to 30 requests per 10 seconds per person. The index
  (`search_documents`) follows every change as it is saved, is filled on start-up and re-checked nightly at 02:00.
  References are record numbers: `#42` or `42`.
- **Notifications**: new CVs from Gmail (recruiters and the super admin), a CV that could not be processed (whoever
  uploaded it; the super admin for e-mailed CVs), a possible duplicate (recruiters and the super admin) and a Gmail
  inbox that was disconnected (the super admin). The badge refreshes every minute; opening the panel marks nothing
  read. All of them: `/notifications`.
- **Display settings**, saved on this device and applied before the page draws: light or dark, 13 accent colours or
  your own (a picker that previews on the whole app as you drag), text size S / M / L and spacing Compact / Default /
  Roomy. Every page follows the choice: all brand colours come from the accent, and sizes are in `rem`.
- **Sidebar**: drag its right edge to make it wider or narrower (200 to 400px, never more than 40% of the window);
  drag it nearly closed to fold it into the icon rail, double-click the edge for the default width, or focus the edge
  and use the arrow keys (Enter folds and opens). The width is saved on this device.
- The dashboard lives at `/dashboard`; unknown addresses go there. `/` is the landing page for visitors and sends
  signed-in people to the dashboard; `/welcome` shows the landing page to anyone, signed in or not
  (`frontend/src/pages/LandingPage.tsx`, styles in `frontend/src/landing.css`, the hero scene in
  `frontend/src/components/LandingSwarm.tsx`, the walkthrough's backdrop in
  `frontend/src/components/LandingField.tsx`, loaded as its own chunk). Its animations run on a clock, not on the
  scroll position, and stop for people who ask their system for reduced motion.
- `/privacy`, `/terms` and `/cookies` are public pages (`frontend/src/pages/LegalPage.tsx`), linked from the footer
  of the landing page (`frontend/src/components/LandingFooter.tsx`). Their wording is in
  `frontend/src/lib/legalContent.tsx` and describes what the code does: update it, and `LEGAL_UPDATED`, whenever a
  cookie, a storage key, a connected service or a retention period changes. Fill in `LEGAL_OPERATOR` (legal name,
  address, contact e-mail, governing law) before going live, and have the texts reviewed by a lawyer.
- Details, the spec's checklist and the old header's controls: `docs/global-header-findings.md`.

## Export

Every list has an **Export** button at the right of its filter bar: Candidates, the candidate scores of a job
(Matching), Jobs, Pipeline, Upload CVs (uploaded documents), the Processing center, and for the super admin Settings →
Users and Settings → Audit log.

- **What**: the current filter (exactly what the list shows, in its sort order), all records, or the rows ticked on
  the Matching page (up to 1,000). Columns can be unticked; columns your role may not see are never offered or sent.
- **Formats**: Excel, CSV, TSV, JSON, NDJSON, XML, PDF, HTML, Markdown, SQL (PostgreSQL), Parquet, or several of them
  in one zip. Every file states its source, scope, filters, sort, row count, who exported it and when (an "Export
  info" sheet, a header comment, a `-info.txt` next to it, or the PDF page header). CSV and TSV values that a
  spreadsheet would run as a formula (`=`, `+`, `-`, `@`) start with a `'`.
- **PDF, Excel and HTML carry the Candihub logo.** PDFs put the logo, title and filter summary on every page,
  repeat the header row, band the rows and break lines only between words (an e-mail after its `@`). A table too wide
  for A4 landscape is laid out on A3 landscape, which prints on A4 with "fit to page".
- **Preview** shows the very file that Export will write, read back from its bytes: sheets with frozen header and
  filters, the PDF's pages, the Parquet schema, the zip's entries (open one in place). Up to 200 rows, 2 MB or 5
  pages are shown, and it says so when the file has more.
- **Built in the browser**: the server only checks the role and sends the rows (`POST /api/exports/rows`, at most
  50,000 rows, 60 exports per 10 minutes per person); a Web Worker builds the file, so the page never freezes.
  Every export is in the audit log (`export.prepared`, `export.downloaded`).
- **Large exports** (estimated at over 10 seconds) build in the background: keep working, and the bell (and an
  e-mail, if mail is set up) brings a link to `/exports/<id>`. Only your account can download it, for 24 hours; the
  worker deletes expired files. Up to 20 large exports an hour, 200 MB each.
- Details, decisions and what was checked: `docs/export-anywhere-findings.md`.

## Page performance (super admin)

**Platform → Page performance** shows how fast each page opens for the people using it, per organization, and emails
the right people when a page stays slow. Only the super admin can open it (`/api/page-performance/*`), and only company
members are measured: the super admin's own pages and the read-only company view are not.

- **What is measured**: the browser reports each page open (`POST /api/page-performance/track`, at most 120 reports a
  minute per person): the route with record ids folded to `:id`, the load time (a full load from navigation start, an
  in-app one from the click until the page's requests settle), first byte, first content, main content, layout shift
  and responsiveness, and each API call's pattern, time, size and status. The API adds `Server-Timing` and `X-Perf-DB`
  headers so a call's time splits into database, API work and network, with the slow database commands named by table
  and command only. Never recorded: names, e-mail addresses, IP addresses, query strings, search text or record values.
  A person is counted with an HMAC code that changes daily.
- **Screens**: Overview (health strip, figures with a comparison period, load chart, slowest pages), Organizations,
  Pages (status, search, columns, Problem summary, Fix prompt), a page's detail (vitals, where the time goes, API
  calls, database commands, devices, other organizations, history), Incidents, Alerts, Thresholds & Rules (with its
  change log) and Settings & Recipients (per-organization monitoring, developers emailed, own limits).
- **Alerts**: the worker checks every minute (`worker/runner.py`, one run per minute across workers). Only the page load
  time opens incidents: Critical or Slow for 5 minutes in a row, or Warning for 10, with at least 5 opens in the last
  5 minutes. An email goes out when an incident opens, gets worse, is still open after 60 minutes (escalation) and,
  if switched on, when it recovers after 15 calm minutes. A repeat inside the 30-minute cooldown is held back and listed.
  All of these are set on Thresholds & Rules; outgoing mail uses the SMTP settings.
- **Fix prompt**: a Markdown brief for an AI coding assistant, written by the server from the figures (no AI is called),
  to copy, download or open in claude.ai.
- **Kept**: measurements 90 days, incidents and alerts 400 days (pruned by the worker every 6 hours).
- Not available on this server: PDF reports attached to the emails (the email holds the figures instead).
- Code: `backend/app/api/performance.py`, `backend/app/perf/`, migration `017_page_performance.sql`,
  `frontend/src/lib/perfTracker.ts`, `frontend/src/pages/performance/`.

## Outgoing email (super admin)

**Settings → Outgoing email** holds several SMTP servers. Every email Candihub sends (sign-in codes, export links, page
performance alerts) tries the active servers in order, one at a time, and the first that works sends it, once.

- **Servers**: add one from a preset (Gmail, Outlook / Microsoft 365, Zoho with its regions, Brevo, SendGrid, Mailgun,
  Amazon SES, SMTP2GO, Mailtrap) or as a custom server. Saving connects and signs in first, so a server that cannot
  connect is never saved. Passwords are stored encrypted (Fernet, key from `CREDENTIALS_KEY`, else `JWT_SECRET`) and
  are never shown again; a stored password is only ever sent to the host it was saved for. Each card has **Test
  connection** (no email sent), **Send test email** and an active switch. The same host, port and username cannot be
  added twice.
- **Sending order**: drag a row, use the arrows or **Make primary**, then **Save order**. Switching off or deleting the
  Primary asks which server takes over.
- **Failover rules**: a timeout, a refused connection or a temporary 4xx answer moves on to the next server; so does a
  failed sign-in or TLS error. A refused recipient (5xx on the address) stops at once, because every server would
  refuse it too. A server that keeps failing stays in its turn and is marked **Failing** on its card.
- **Failover simulator**: plays out what each server answers, using the real rules. Nothing is sent.
- **Activity**: failovers, deliveries after a failover, failed deliveries, tests, checks and settings changes, kept 90
  days. Reasons are stored with any password removed; the recipient of real mail is never stored.
- **Background job**: every 15 minutes the worker checks the active servers not used in the last 15 minutes
  (`SMTP_HEALTH_CHECK_ENABLED=false` switches it off), and once a day after 03:15 deletes history older than 90 days.
- **Security**: no encryption ("None") is only accepted for a server on this machine, and only in development. Outside
  development a host that resolves to a private or loopback address is refused.
- Upgrading: migration `018_smtp_servers.sql` copies an existing single server from the old settings as "Main server"
  (Primary). The old `/api/settings/email` endpoints keep working on the Primary.
- Code: `backend/app/services/mailer.py` (the pool), `mail_failover.py` (the rules), `mail_servers.py`,
  `backend/app/api/outgoing_mail.py`, `frontend/src/components/outgoing-mail/`. Details: `docs/multi-smtp-findings.md`.

## Email settings: Now, Summary or Off

Everyone can choose, per email, how it reaches them: from the user menu, **Email settings** (`/email-settings`).

- **My emails**: each email that has a choice (today *Sign-ins with an email code* for everyone, and *Page speed
  alerts* for the super admin and developers) is **Now** (one email each time), **Summary** (one email on a schedule:
  every hour, every 2 to 12 hours, daily on the chosen days, or weekly, at a time in the person's own zone) or **Off**. **All emails at once**
  sets every row; **Use recommended settings** fills the form; nothing is stored until **Save changes**, and leaving
  with unsaved changes asks first. Each summary row has **Send me a test** (5 an hour).
- **Always sent right away**: sign-in codes and export links cannot wait, so they never have a choice.
- **Sent emails**: every Now email and summary sent to the person, with its status (Pending, Sent, Retrying, Failed,
  Skipped), what it covered and the events in it. A failed one has **Try again**.
- **Default for everyone** (super admin): the choices for everyone who has not changed their own, with its own zone.
  The super admin also sees **Sent to everyone**.
- **On the first deploy nothing changes**: every email stays Now until someone chooses otherwise.
- **Background job**: once a minute the worker sends due summaries, the last summary owed after leaving Summary,
  retries (+1, +5, +15 minutes, 4 tries in all) and, once a day, deletes events 90 days after their email and sent
  emails after a year. One server runs it at a time
  (PostgreSQL advisory lock `724006, 1`). If anything in the settings fails, the email is sent now: mail is never lost.
- Code: `backend/app/services/email_gate.py` (the choice for each send), `email_summary.py` (the job),
  `email_delivery.py`, `email_settings.py`, `email_schedule.py`, `backend/app/api/email_settings.py`,
  `frontend/src/pages/EmailSettingsPage.tsx`, `frontend/src/components/email-settings/`. Migration
  `019_email_settings.sql`. Details: `docs/email-settings-findings.md`.

## Scheduled reports (super admin and developers)

**Scheduled reports** (`/reports`) e-mails counts of what happened in Candihub on a schedule, as an email, a PDF and
an Excel file. **Counts only**: no report ever names a candidate, and staff are named without their e-mail address.

- **Who**: the super admin (every company, with a row per company) and a company's developer (their own company
  only, filtered on the server). Recruiters and employees do not see the page.
- **Make one**: **New report**, then a ready start or **Custom report**; four steps (What's in it, Who gets it, When,
  Format & delivery) with a live preview. **Send a test** goes only to you. Nothing is sent until **Save and turn on**.
- **Send now** sends the last full period (yesterday, last week or last month) at once; the schedule does not change.
- **Each email** has a link to a web copy and a stop link for that recipient alone. Links work for 30 days.
- **Needs** a mail server in Settings, Outgoing email. The emails go out whatever anyone chose in Email settings:
  a recipient stops a report with its own stop link.
- **Background job**: once a minute (PostgreSQL advisory lock `724007, 0`); retries +1, +5 and +15 minutes; stored
  files are dropped after 31 days.
- Code: `backend/app/reports/`, `backend/app/api/reports.py`, `frontend/src/pages/reports/`,
  `frontend/src/components/reports/`. Migration `020_scheduled_reports.sql`. Details and the build report:
  `docs/scheduled-reports-findings.md`.

## Tests

```powershell
cd backend
.\.venv\Scripts\python -m pytest                      # unit tests (no database needed)
$env:TEST_DATABASE_URL = "postgresql+psycopg://ats:ats-dev-password@127.0.0.1:5433/ats_test"
.\.venv\Scripts\python -m pytest -m integration       # end-to-end, uses a synthetic AI stand-in
```

The integration database's schema is **dropped and recreated**. Only point it at `ats_test`.

Frontend logic (colours, the badge, search ranking and highlighting, stored settings):

```powershell
cd frontend
npm test
```
The synthetic provider in `tests/fakes.py` is clearly labelled and used only by tests.

### Scoring model calibration

Scoring is fixed in `backend/app/matching/config.py` (no UI/API can change it). The calibration
suite in `backend/tests/calibration` holds 20 recruiter-judged cases (2 real + 8 synthetic CVs × 2 JDs):

```powershell
.\.venv\Scripts\python -m tests.calibration.report       # scores vs expected ranges (offline)
.\.venv\Scripts\python -m tests.calibration.robustness   # sensitivity of every constant (offline)
.\.venv\Scripts\python -m tests.calibration.build        # rebuild features with the real AI pipeline (uses ats_calib DB, costs cents)
```

### Measuring recommendation quality

Label relevant candidates for a few jobs (recruiter review), then compare keyword-only,
vector-only, hybrid and hybrid + fitness ranking:

```powershell
.\.venv\Scripts\python -m app.eval labels.json   # {"jobs":[{"job_id":1,"relevant_candidate_ids":[...]}]}
```

Add any newly labelled cases to `tests/calibration/expected.json` before changing the fixed model.
No accuracy figure is claimed until measured on your own data.

## Production notes

- `npm run build` in `frontend/`; the API then serves `frontend/dist` from the same origin.
- `ENVIRONMENT=production` and `COOKIE_SECURE=true` are the defaults. In production the API refuses to start
  without a long random `JWT_SECRET` (32+ characters), with a weak super admin password, or when `PUBLIC_APP_URL` is a
  plain `http://` address (sign-in cookies need HTTPS). Set `JWT_SECRET`, `PUBLIC_APP_URL=https://…` and the super
  admin's `SUPER_ADMIN_EMAIL` / `SUPER_ADMIN_PASSWORD` in the server's environment (not in the repository).
- On a developer machine `ENVIRONMENT=development` relaxes these checks; secure cookies still work on
  `http://localhost` in Chrome, Edge and Firefox (Safari needs `COOKIE_SECURE=false` locally).
- Worker threads and AI requests at once are set in **Settings → AI & processing** (super admin) and apply
  within seconds without a restart. The embedding model is fixed in code (`text-embedding-3-small`, 1536).
- Run background processing as a separate process if preferred: `RUN_WORKER_IN_API=false` and
  `python -m app.worker.runner` (any number of instances; the queue uses `SKIP LOCKED`).
- Rate limits (`backend/app/services/rate_limit.py`, stored in PostgreSQL so they hold across every API process):
  - Sign-in: 5 wrong passwords per account from one address, 20 per account from anywhere, and 30 from one
    address across all accounts, in any 15 minutes. Unknown emails count the same, so the limits reveal nothing.
    A correct password does not count and clears that user's own typos.
  - Changing your password: 5 wrong current passwords in 15 minutes.
  - Requests that start AI work, per user. Reading data is never limited.

    | What | Limit |
    | --- | --- |
    | AI summaries | 30 per 10 minutes |
    | CV uploads | 1000 files per hour (every file counts) |
    | Job descriptions: create from text, upload, re-extract, confirm | 30 per 10 minutes |
    | Retrying failed CVs or processing jobs | 60 per 10 minutes |
    | Manual mailbox checks | 20 per 10 minutes |
    | Fetch older CVs (starting one) | 10 per hour |
    | Rejection e-mails: "Send me a test" | 10 per hour |
    | AI key checks with the provider (super admin) | 10 per 10 minutes |
    | Re-embedding everything (super admin) | 3 per hour |
  - Over a limit the API answers `429` with a `Retry-After` header and a message such as "Too many sign-in attempts
    for this account. Try again in 15 minutes".
  - Behind a reverse proxy, start uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy address>` so the
    per-address limits see each visitor's address, not the proxy's.
  - `RATE_LIMITS_ENABLED=false` switches them off; for emergencies only.
- Configure `CLAMAV_HOST` to add antivirus scanning to the built-in file validation.
- Enable the retention policy in Settings to delete inactive candidate data automatically.

## E-mail pipeline (Gmail) and automatic scoring

CVs sent to the HR Gmail inbox are imported automatically and every CV is scored against every
open job, so nobody has to click "Match".

1. **Settings → Gmail** (the company's developer, or the super admin after picking the company; the shared Google
   app is the super admin's): follow the one-time Google Cloud steps shown on the page
   (enable the Gmail API, OAuth consent screen, a *Web application* OAuth client with the redirect URI
   the page displays). Paste the Client ID / Client secret as the shared Google app, save, click
   **Add Gmail account** and sign in with the HR mailbox once. Up to 10 mailboxes can be connected.
   - Set the consent screen to *Internal* while signed in to the Google Workspace that owns the mailbox:
     no publishing or verification is needed. Add the scopes `gmail.readonly` and `gmail.send` (send is only used
     for rejection e-mails).
   - A mailbox in another Workspace can sign in with **its own Google app**: an *Internal* project in that
     Workspace, whose Client ID / secret are entered when the mailbox is added (or later, with the key
     button on the mailbox). Changing one mailbox's app, or the shared app, only signs out the mailboxes
     that use it.
   - Personal Gmail addresses cannot use *Internal*: set the consent screen to *External* and *In production*
     (in *Testing* mode Google expires the access every 7 days).
2. The backend stores the refresh token encrypted, renews the 1-hour access tokens itself and checks
   the inbox **every 2 minutes** (`gmail.readonly` to read: nothing in the mailbox is changed, moved or deleted;
   `gmail.send` only for rejection e-mails, see below).
3. Each attachment is classified **without AI**: PDF/DOCX only → malware/format checks → text → CV
   likeness score (CV headings, contact details, date ranges, file name, application subject vs
   invoice / offer-letter / contract / job-description / brochure / cover-letter wording).
   *Likely* and *possible* CVs are imported like a manual upload; *unlikely* ones are ignored and
   listed with the reason. The AI extraction then confirms the document is a CV (safety net).
4. When a CV finishes processing it is scored against every confirmed job; when a job is confirmed
   every candidate is scored against it. Results are stored per (candidate, job) and shown on the
   **Pipeline** page, the job's scores page, the candidate profile and the dashboard.

### Fetch older CVs

A new inbox imports e-mails from the moment it is connected (or from its *Import e-mails received from* date). To bring
in CVs that arrived before that, use **Fetch older CVs** at the top of the **Pipeline** page (recruiters and the super
admin; the clock button on a mailbox in Settings → Gmail opens it with that inbox chosen).

- **Choose the inbox and how many e-mails to check** (50, 100, 250, 500, 1,000, 2,000 or any number up to 2,000).
  The dialog shows the start date and how many older e-mails were already checked.
- **Only e-mails never checked before count.** Every e-mail is recorded once per inbox whatever its outcome (CV, no CV,
  unreadable), and a fetch skips those records, newest first, going back from the start date. So "100" means 100 new
  e-mails, every fetch reaches further back, and the strip says *No older e-mails left* when the inbox is done. E-mails
  that failed before are tried again, up to 3 times. Only e-mails with a PDF, Word or e-mail attachment are listed.
- **The same import path as new e-mail**: rule-based CV check, then the shared queue; a CV already on file is recognised
  and costs no AI call. Old CVs appear in the list under the date they arrived and are scored like any other.
- **In the background**: the worker checks 40 e-mails per turn between the regular 2-minute checks, under the same
  per-inbox lock (an e-mail is never handled twice at once). The strip on the Pipeline page follows the counts e-mail by
  e-mail and has a **Stop** button (what was imported stays). A restart carries on where it stopped. One fetch at a time
  per inbox; at most 10 started per person per hour.
- **The dates it covered**: each fetch shows when the e-mails it checked were received (*E-mails received Oct 17 to Dec 5,
  2026*), so back-to-back fetches show they never overlap. The notification says the same; dates are shown in the
  reader's own time zone.
- **When it ends** the person who started it gets a notification. If the inbox is switched off, disconnected or removed,
  the fetch stops and says why; if Gmail is briefly unavailable it waits a minute and tries again (it gives up after
  about 15 minutes). Every start and stop is in the audit log (`gmail.fetch_started`, `gmail.fetch_cancelled`).
- Code: `backend/app/mail/fetch.py`, table `mail_fetches` (migrations 012 and 013), API under `/api/pipeline/gmail/…/fetch-older`,
  `frontend/src/components/FetchOlder.tsx`.

### Rejection e-mails

A polite e-mail to people whose CV scored low for the role they applied for, sent automatically a set number of days
after the CV arrived. Each company's recruiters and developers set it up in **Settings → Rejection e-mails**; it is off until
someone switches it on.

- **Who gets one**: the recruiter picks the score bands (*Weak*, *Partial*, *Good match*; *Strong* is never offered) and
  the number of days (1 to 90, default 14). Only CVs received **after** it was switched on are included.
- **The role**: the one a recruiter chose for that e-mail in the Pipeline, else an open role named word for word in the
  e-mail subject (the longest title wins), else the open role the CV scores best for. The e-mail names that role.
- **From and to**: a new e-mail (not a reply), from the inbox that received the CV, to the address the CV came from.
  Plain text, with `Auto-Submitted: auto-generated` so autoresponders stay quiet.
- **The template**: subject and message are editable, with fill-ins `{first_name}`, `{full_name}`, `{role}`,
  `{company}`, `{applied_date}`, a live preview, *Default text* and **Send me a test** (goes to your own address, from an
  inbox you pick, with sample details).
- **Never sent** to: shortlisted, archived or deleted candidates; forwarded CVs; e-mails with CVs of several people or
  none; no-reply addresses, your own inboxes, team members or your own company domain; anyone who already got one for
  the same role (a database index makes a second one impossible, also with several workers).
- **Decided again on the day**, with the latest scores, shortlists and settings. A CV still being read or scored waits
  (up to 3 days past the due date).
- **Recruiter control**: the Pipeline's detail panel shows each application's rejection e-mail (when, for which role,
  why not) with **Don't send**, **Send as planned**, a role picker and **Try again**. Settings lists *Planned*, *Waiting*,
  *Don't send*, *Sent*, *Failed* and *Not sent*, with the reason for each.
- **Safe sending**: at most 300 per inbox per 24 hours (the rest wait), 20 per worker pass. Gmail errors are retried
  after 5 minutes, 30 minutes, 2 hours and 6 hours; after 5 attempts it is marked *Failed* and recruiters get a
  notification. Before a retry, Gmail's Sent folder is searched for the e-mail's Message-ID, so a lost answer from
  Gmail never leads to a second e-mail.
- **Sending permission**: inboxes connected before this feature, or whose owner did not tick *Send email on your
  behalf*, show **Allow sending** in Settings → Gmail (sign in again). Until then their rejection e-mails wait (up to
  30 days past the due date).
- Every settings change, test e-mail and recruiter action is in the audit log (`rejection.*`).
- Code: `backend/app/mail/rejections.py`, `backend/app/api/rejections.py`, table `mail_rejections` and
  `mail_connections.can_send` (migration 014), `frontend/src/components/RejectionSettings.tsx` and
  `RejectionPanel.tsx`.

`PUBLIC_APP_URL` (backend/.env) must be the address users open the app at, because it forms the redirect URI.
