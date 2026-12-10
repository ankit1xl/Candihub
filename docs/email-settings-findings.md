<!-- featureos:mail-summary@1.0.0 -->
# Email settings (Now, Summary or Off): findings (spec mail-summary 1.0.0, §3)

Written before building, updated after. Date: 2026-12-09.

## The project

| Looked for | Found in Candihub |
| --- | --- |
| The function all emails go through | `backend/app/services/mailer.py`. Product mail goes out through `send_now` (waits) or `send_detached` (background thread); both call `deliver`, the raw SMTP pool. The gate sits inside `send_now` and `send_detached`; `deliver` stays the raw transport |
| Every place that sends an email | See the inventory below: 5 product sends and 4 kinds of test or out-of-account mail |
| Forgot or reset password | **None.** Candihub has no forgot-password email. An admin can set a user's password (`api/auth.py`, `changes["password"] = "reset"`), but no email is sent. `mailer.reset_subject` was added for any future reset email (§20) |
| Email preferences, unsubscribe, digests, mail log or outbox | None before this feature |
| Revision 1 of this module | None: no `email_pref_*` tables, routes or text |
| Roles and organisations | `super_admin` is platform-wide. `developer`, `manager`, `recruiter` and `employee` each belong to one company |
| Time zone on users or organisations; time format | None stored. The feature adds a time zone per person (`email_pref_people.time_zone`) and one for the default. Times are shown in 12-hour form ("6:00 PM"), as the rest of the app does |
| Product name; white-label | `mailer.PRODUCT = "Candihub"`. No white-label |
| Job runner and locking | Worker threads in `backend/app/worker/runner.py`. Once-per-cluster jobs take PostgreSQL advisory locks (724001 to 724005 were already used; this feature uses `724006, 1`) |
| Account area, dialog, side panel, tabs, table, toast | User menu in `GlobalHeader.tsx` (My account), `Dialog`/`Tabs` in `components/ui.tsx`, sonner toasts, an Escape stack in `lib/escape.ts`. The page lives at `/email-settings`, next to My account |

## Role map (§3.1)

| Access | Who |
| --- | --- |
| Person | Every signed-in user, any role |
| Top admin | `super_admin` (deployment-wide). Only they see **Default for everyone** and **Sent to everyone** |

## Email inventory (§3.2)

| Send (file:line) | What it says | Who gets it | Kind key | Decision |
| --- | --- | --- | --- | --- |
| `backend/app/services/login_code.py:251` | Your sign-in code | the user signing in | `auth.sign_in_code` | **important**: needed to sign in |
| `backend/app/services/login_code.py:292` | You signed in with an email code | the user | `auth.code_sign_in` | choice (everyone; recommended Now, since it is a security notice) |
| `backend/app/api/exports.py:137` | Your export is ready (link for 24 hours) | the user who asked | `export.ready` | **important**: the link expires, and they asked for it |
| `backend/app/perf/monitor.py:362` | A page is slow, got slower or is fast again | recipients with an account | `perf.alert` | choice (super admin and developer; recommended Now) |
| `backend/app/perf/monitor.py:362` | The same alert | typed-in addresses with no account | — | left out: no account, so no settings |
| `backend/app/perf/monitor.py:405` | Test alert | the person testing | — | left out: a test |
| `backend/app/api/admin.py:422`, `backend/app/services/mail_servers.py:588`, `:615` | SMTP test emails | the person testing | — | left out: a test, sent on the raw transport |
| `backend/app/mail/rejections.py:733`, `:815` | Rejection email (and its test) | candidates | — | left out: candidates have no account; sent through each company's own Gmail inbox |
| `backend/app/services/email_summary.py:500` | "Send me a test" summary | the person testing | the kind tested | always sent (marked TEST), never stored |

Important kinds (always sent at once, never in a summary, shown under **Always sent right away**):
`auth.sign_in_code` and `export.ready`.

## Defaults taken (§0.6)

- `EMAIL_SUMMARY_DEFAULT_MODE = "keep-current"`: on the first deploy every email stays **Now**, so nobody's mail
  changes until they or the top admin choose otherwise.
- A choice is resolved as: the person's own row, then the **Default for everyone** row, then the mode.
- Zone: the person's own, else the default's, else UTC. A new person starts from their browser's zone on screen.
- The job runs every minute under `pg_try_advisory_xact_lock(724006, 1)`: due summaries, owed last summaries, retries
  (+1, +5, +15 minutes, 4 tries in all), leases stuck over 10 minutes (to Failed) and daily retention.
- Wall-clock schedules: a time skipped by a clock change runs at the first valid minute after it, and a time that
  happens twice runs once, the first time. Python (`email_schedule.py`) and TypeScript (`emailSchedule.ts`) are
  checked against the same cases (`frontend/src/lib/emailSchedule.vectors.json`).
- Any error inside the gate sends the email now: a broken setting never loses mail.
- "Send me a test" is limited to 5 an hour per person (`email_summary_test` in `rate_limit.py`).
- Audit actions follow the project's style: `email_settings.saved` and `email_settings.default_changed`.

## Where the build differs from the spec, and why

1. **The last summary owed** after leaving Summary goes out on the first job run at least 60 s after `flush_at`, so
   events from the last minute are in it. If nothing is queued, nothing is sent and no `flush_at` is set.
2. **Going back to Summary** while a last summary is still owed keeps the period's start, so no event is covered twice
   or missed.
3. **A person who loses the role** for a kind gets no summary for it; a kind removed from the catalogue has its rows
   deleted.
4. **An empty summary** (sent only when "send when empty" is on) has no "View all" button.
5. **`send_now` failures** go straight to Failed (the caller already reported the error); background sends use the
   retry ladder, and only the final failure is logged as an error.
6. **Names without letters** (a stored name of "...") give "Hello," instead of "Hello ...,".
7. **A Now email stores no zone**, so the Sent emails list and panel show its times in the person's zone. Every time
   on the page then reads in one zone.
8. **The router** became a data router (`createBrowserRouter` with one catch-all route), which `useBlocker` needs for
   the "Leave without saving?" prompt. Every page and link works as before.
9. **"Use recommended settings"** says exactly what changes: how many emails become a summary and which stay on Now.
   In Candihub both kinds are recommended Now, so the dialog says that instead of "most emails become a summary".

## Checked in the browser (dev, super admin, a local SMTP catcher)

The three tabs, all three choices, "All emails at once" with its confirmation, Use recommended, Discard, the leave
prompt from the sidebar (switching tabs keeps unsaved changes), the schedule dialog (frequencies, weekly with no day, zone search, test preview and send),
save and reload, a real code sign-in queued under Summary and sent by the job, the owed last summary, Retrying and
Try again, the Sent emails list and panel (keyboard, Escape, focus back to the row), widths 390 and 820 px, dark mode,
the user menu entry, signed-out redirect, and the rest of the app after the router change. No console errors.
