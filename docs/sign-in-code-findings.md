<!-- featureos:sign-in-code@1.0.0 -->
# Sign in with an email code: findings (spec sign-in-code 1.0.0, §3)

Written before building, updated after. Date: 2026-11-30.

## The project

| Looked for | Found in Candihub |
| --- | --- |
| Auth library | None. Custom auth in `backend/app/security.py` (bcrypt 12 rounds, HS256 JWT in an httpOnly `ats_session` cookie, 10-hour lifetime) and `backend/app/api/auth.py` |
| Password → session, and its checks | `login()` in `api/auth.py`: per-account and per-network limits (`services/rate_limit.py`), unknown or switched-off accounts refused with the generic "Invalid email or password", `last_login_at` stamp, `auth.login` audit, cookie. Now one function, `start_session()`, used by both sign-ins |
| Two-factor | None |
| "Email verified" flag | None (no such column) |
| Tenants / company suspension / maintenance mode | None. The only account check is `users.is_active` |
| Library code-login routes to close | None (no auth library) |
| Existing magic link or code login | None |
| Mailer | **None.** Gmail is connected read-only (`gmail.readonly`) to collect CVs. No outgoing email existed |
| Sign-in page, reset page, layout, 6-box input | Sign-in page `frontend/src/pages/LoginPage.tsx` (dark CV-wall design). No reset page, no "Forgot password?" link, no code input. The super admin sets passwords in Settings → Users |
| Remembered destination ("from") | None. Every role lands on `/` after sign-in |
| Rate limiting | `services/rate_limit.py`: PostgreSQL sliding windows, atomic, shared by every API process |
| Roles | `super_admin` (Super admin), `recruiter` (Recruiter), `viewer` (User). All land on `/` (Dashboard) |

## Path: C (build it)

No auth library with a code sign-in, so: a `login_codes` table (migration `008_login_codes.sql`, the project's
numbered-SQL migration runner), code minting and checking in `services/login_code.py`, and the session through the
project's own `start_session()`.

Decisions taken with the user before building:

1. **Email sender:** SMTP set up by the super admin in Settings → Outgoing email (stored encrypted, checked before
   saving, test email). No new libraries (Python's `smtplib`), no new required environment variables.
2. **"Reset my password":** Candihub has no self-service reset, so the card explains that the super admin sets a new
   password in Settings → Users (and that the super admin's own password is in the server's environment).

## How each §9 rule is met

| Rule | In Candihub |
| --- | --- |
| 9.1 Two-factor not skipped | Not applicable: Candihub has no two-factor step |
| 9.2 Unverified accounts keep their password | Not applicable: no "email verified" flag; the code sign-in never touches passwords (tested: the password still works after a code sign-in) |
| 9.3 Codes are secret | `secrets.randbelow(1_000_000)`, zero-padded; only SHA-256 stored; `hmac.compare_digest`; never logged except the development fallback |
| 9.4 Short-lived, single-use | 10 minutes; one row per address (upsert resets attempts); 5 wrong tries burn it; check and use happen in one transaction holding `FOR UPDATE` (tested with 6 parallel tabs: exactly one succeeds) |
| 9.5 No account enumeration | Same 202 body for every address; cooldown and hourly limit counted for every address before the lookup; email sent from a background thread; same 401 for wrong, expired, used and never-sent codes; unknown addresses never create accounts |
| 9.6 One way to make a session | `start_session()` in `api/auth.py` serves both sign-ins: same cookie, lifetime, `last_login_at`, audit (`method: email_code`). A switched-off account gets no session and the same generic refusal the password sign-in gives |
| 9.7 Cooldown and hourly limit | `login_code_cooldown` (1 per 60 s) and `login_code_hourly` (5 per hour) in the shared PostgreSQL limiter, so they hold across processes |
| 9.8 Route limits | `login_code_route` (30 per hour per network + address) plus the existing per-network sign-in limit `login_ip` on both routes |
| 9.9 Close the library's doors | Not applicable: no library routes. The browser only reaches `POST /api/auth/login/code` and `/verify` |
| 9.10 Development without a mail server | `ENVIRONMENT=development` and no mail server: the code is logged under `auth.login-code.DEVELOPMENT_ONLY_no_mail_server`. In production a send failure is logged as an error without the code, and the option is hidden until a mail server is saved |
| 9.11 Email out of the URL | The hand-off travels in React Router state (`{ email }`), never the query string |

## Where the spec and Candihub differ

- **Messages:** the spec's sentences are kept word for word, except the hourly limit, which points to the super admin
  instead of a reset page Candihub does not have.
- **`rememberMe`:** accepted on Verify for the spec's request shape; Candihub has no "keep me signed in", so a code
  session lasts exactly as long as a password session.
- **Off switch:** `SIGN_IN_CODE_ENABLED=false` hides the option and refuses both routes (503 `LOGIN_CODE_UNAVAILABLE`).
- **One extra public read:** `GET /api/auth/login/code` returns `{ "available": bool }` so the page shows the option
  only when email can actually be sent (agreed with the user).
- **Title punctuation:** the project's style has no trailing periods on headings, so "Try another way", not "Try another way.".
