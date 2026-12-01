<!-- featureos:sign-in-code@1.0.0 featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 -->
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

## Accounts and roles

| | Super admin (exactly one) | Recruiter | User (read-only) |
|---|---|---|---|
| View dashboard, pipeline, candidates, jobs and scores | ✓ | ✓ | ✓ |
| Upload CVs, create/edit jobs, shortlist, edit/archive/delete candidates, resolve duplicates, retry processing | ✓ | ✓ | |
| Settings: platform overview, scoring model, Gmail, outgoing email, AI & processing, uploads, data retention, users, audit log | ✓ | | |
| Create accounts (Recruiter or User), change roles, deactivate, reset passwords | ✓ | | |
| Change own password (Settings → My account) | ✓ | ✓ | ✓ |

**The super admin is defined in the environment** (`backend/.env` locally, the server's environment in
production): `SUPER_ADMIN_EMAIL`, `SUPER_ADMIN_PASSWORD` and optionally `SUPER_ADMIN_NAME`
(`ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_NAME` are accepted too). On every start of the API:

- the account is created if it does not exist (or promoted and re-activated if it does);
- its password is updated when `SUPER_ADMIN_PASSWORD` changed, so to change it, edit the value and restart;
- a different `SUPER_ADMIN_EMAIL` hands the role over and the previous super admin becomes a recruiter.

Each change is recorded in the audit log. Outside development the API refuses to start with only one of the
two values set or with a weak password (at least 10 characters, letters mixed with numbers or symbols).
While these values are set, the super admin's password and the transfer commands are managed only through
them (Settings → My account shows a note instead of the password form). Without them, the super admin is
managed with `python -m app.cli create-super-admin` and `python -m app.cli transfer-super-admin <email>`.

Keep `backend/.env` out of version control (it is in `.gitignore`). In production, set the same keys as
environment variables or through the hosting platform's secret store rather than committing them.

### Signing in with an email code ("Try another way")

Under the password field, **Try another way** lets anyone with an account sign in with a 6-digit code sent to their
email, or find out who can reset their password (the super admin, in Settings → Users).

- **Turn it on:** the super admin saves an outgoing mail server in **Settings → Outgoing email** (SMTP host, port,
  STARTTLS or SSL/TLS, username, app password, sender address). Candihub connects and signs in before saving, stores
  the password encrypted, and **Send test email** sends one to the super admin. Until a server is saved the option is
  hidden; on a development machine the code is written to the API log instead (tag
  `auth.login-code.DEVELOPMENT_ONLY_no_mail_server`).
- **The rules:** codes last 10 minutes and work once; 5 wrong tries burn a code; one code a minute and five an hour
  per address; the screens never reveal whether an address has an account; a code signs in through the same path as
  a password (same session, same checks, audit entry with `method: email_code`) and a "signed in with an email code"
  notice follows.
- `SIGN_IN_CODE_ENABLED=false` switches it off. Details and the security checklist: `docs/sign-in-code-findings.md`.

## The header: search, notifications and display settings

One header on every signed-in page: collapse the sidebar (a menu button below 1024px) · where you are · **Search
everything** · Upload CVs · a pill with the bell, display settings and your profile · Sign out.

- **Search** (`Ctrl K`, `⌘ K` or `/`): candidates, jobs, pages, actions and, for the super admin, accounts. Results are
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

1. **Settings → Gmail** (super admin): follow the one-time Google Cloud steps shown on the page
   (enable the Gmail API, OAuth consent screen, a *Web application* OAuth client with the redirect URI
   the page displays). Paste the Client ID / Client secret, save, click **Connect Gmail** and sign in
   with the HR mailbox once. For a personal Gmail account set the consent screen to *In production*
   (in *Testing* mode Google expires the access every 7 days).
2. The backend stores the refresh token encrypted, renews the 1-hour access tokens itself and checks
   the inbox **every 2 minutes** (read-only `gmail.readonly` scope, so nothing in the mailbox is changed).
3. Each attachment is classified **without AI**: PDF/DOCX only → malware/format checks → text → CV
   likeness score (CV headings, contact details, date ranges, file name, application subject vs
   invoice / offer-letter / contract / job-description / brochure / cover-letter wording).
   *Likely* and *possible* CVs are imported like a manual upload; *unlikely* ones are ignored and
   listed with the reason. The AI extraction then confirms the document is a CV (safety net).
4. When a CV finishes processing it is scored against every confirmed job; when a job is confirmed
   every candidate is scored against it. Results are stored per (candidate, job) and shown on the
   **Pipeline** page, the job's scores page, the candidate profile and the dashboard.

`PUBLIC_APP_URL` (backend/.env) must be the address users open the app at, because it forms the redirect URI.
