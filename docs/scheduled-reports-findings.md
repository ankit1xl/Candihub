<!-- featureos:scheduled-reports-module@1.0.10 -->
# Scheduled reports: findings and implementation report

Source: `scheduled-reports-module-v1.0.8.md` (handed over by the manager). Built on 2026-12-09 as
`featureos:scheduled-reports-module@1.0.10`.

## 1. Is it safe to build? Yes, with three choices made first

The spec adds a page where people set up emails that count what happened in Candihub (CVs in, CVs read, jobs,
matches, shortlists, rejection e-mails, team activity, companies, page speed) and send them on a schedule as an
email, a PDF and an Excel file. Nothing in it deletes or changes recruiting data: it only reads and counts.

The risks were who can see what, whether candidate data leaves the app, and the public link in each email. The
choices made before building:

| Question | Choice | What it means in the code |
| --- | --- | --- |
| How much to build | Build all of it | All 12 parts, the 4 extra Excel sheets, the public page, the stop link, Send now, tests, preview |
| What a report may contain | Counts only | No candidate name, e-mail, phone or CV text anywhere (email, PDF, Excel, public page). Staff are named; a staff e-mail address never appears |
| Who can use it | Super admin + developer | The super admin sees every company; a developer sees only their own company, filtered on the server. Recruiters and employees get 403 |

## 2. What was built

- **Page** `/reports` (super admin and developers only): the list of reports, **Sent history**, the four-step
  builder (What's in it, Who gets it, When, Format & delivery) with a live preview of the email, PDF and Excel,
  **Send a test** (only to yourself), **Save and turn on**, **Send now**, Duplicate, Delete.
- **The emails** carry the figures with a one-line meaning each, an optional PDF and Excel file (a download link
  instead when a file is over 8 MB), a link to a web copy and a stop link for that recipient alone.
- **Public pages** (no sign-in): the web copy `/r/<token>`, file downloads `/api/r/f/<token>` and the stop page
  `/r/s/<token>`. A link is signed with a key derived from the app's secret, works for 30 days and stops working
  when the reader used the stop link or was taken off the list. The pages are not indexed, not cached, cannot be
  framed and send no referrer. A wrong or changed link shows the same calm "This link has expired" page.
- **Schedule**: daily, weekly (Monday to Sunday of the week before) or monthly, at a time in the report's zone.
  **Send now** covers the last full period, never the one still running.
- **Background job**: the worker thread `ats-scheduled-reports` runs once a minute under PostgreSQL advisory lock
  `724007, 0` (one server at a time). It sends what is due, retries failures (+1, +5, +15 minutes), stops reports
  whose owner lost access, and drops stored files after 31 days.
- **Database**: migration `020_scheduled_reports.sql` (tables `scheduled_reports`, `scheduled_report_runs`,
  `scheduled_report_deliveries`, two partial indexes on the audit log for sign-in counts). Rollback:
  `migrations/down/020_scheduled_reports.sql`.
- **Limits**: test 10 an hour, Send now 10 an hour, preview 120 per 10 minutes, public page 120 per 10 minutes per
  IP, file downloads 60, stop page 20. At most 50 recipients a report.
- **Audit**: every create, change, delete, test, Send now, scheduled send, stop by a recipient and automatic stop is
  written to the audit log.

## 3. Problems found in the browser check, and fixed

All were found by using the real page with the restored data, sending through a local mail catcher (no real
email left the machine).

| What was wrong | Fix |
| --- | --- |
| "Custom report" was listed twice in the new-report window | The window no longer repeats the server's copy (`NewReportDialog.tsx`) |
| The builder said no mail server was set up, just after one was added | The builder reloads its settings each time it opens (`Builder.tsx`) |
| The summary counted 4 CVs stopped at upload as exact copies as "read by the AI" (139 where the CV reading part said 135) | A CV counts as read only once reading finished (`board.py`), with a new test |
| Two lines of the "Last 8 weeks" chart were both cut to "Jobs with a…" | Shorter labels that fit: "Jobs scored", "Jobs shortlisted" |
| The row menu (Edit, Send now, …) opened at the far left of the screen | The hidden menu is measured at its real width (`RowMenu.tsx`) |
| After Send now the row kept saying "Not sent yet" | The list follows the run and refreshes when it ends (`ReportsList.tsx`) |
| The Send now window said it covers "the same dates as its next email"; it covers the last full period | The window names it: yesterday, last week (Monday to Sunday) or last month |
| A test sent before the report was first saved read "The report was deleted" in Sent history | Such a test now reads "A test of a report that was not saved, or was deleted since" |
| A stand-in copy of several functions could silently take over if the real one failed | The stand-ins were removed: the real functions are always used and errors show |
| The roles test and the email-kinds test did not know the new routes | The roles table lists `/api/reports` (super admin, developer) and the public file link; the report's background send was renamed `run_detached` so it is not mistaken for an email send |

## 4. Incident during the build: the development database was wiped, then restored

At 18:34 on 2026-12-09 a builder's scratch script, run outside `tests/`, used the test helper `reset_schema()`,
which dropped and recreated the schema of the database in `backend/.env`: the development database `ats`.

- **Restored** from `.dev/backups/ats-before-companies-2026-12-08.dump` (8 Dec 13:31), then upgraded by the
  migrations 015 to 020. Back: 175 candidates, 188 CV files, 5 jobs, 700 match scores, the Gmail connection and
  its Google app, 2 accounts, 197 audit rows.
- **Lost**: anything made between 8 Dec 13:31 and the wipe. The wiped copy is kept as the database
  `ats_wiped_2026_12_09` (nothing was deleted); remove it when it is no longer wanted.
- **Guard added**: `tests/dbkit.reset_schema()` now refuses any database whose name does not end in `_test`.

## 5. Tests

- Backend unit: 747 passed, 19 skipped. Integration (every file, on `ats_test` only): 385 passed.
- Frontend: type check clean, 362 tests passed, production build OK.
- Browser (Chrome, super admin): builder, test send, save, Send now, Sent history, the email in a mail client
  view, the PDF, the public page at desktop and 390 px, dark mode, the tampered link.
- Not checked in a browser: the developer role (no developer account exists in the dev data and none was created);
  its server-side limits are covered by the integration tests (own company only, picker, 403 for others).
