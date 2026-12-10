# Implementation Plan & Technical Decisions

This document records the plan and the important technical decisions for the
AI-powered ATS. The guiding principle is unchanged from the brief:

> **Process each CV once, store its structured information and embeddings,
> process each JD once, and reuse the stored data for searching, scoring and ranking.**

---

## 1. Architecture overview

```
┌──────────────────────┐        ┌──────────────────────────────────────────┐
│ React + TS + Tailwind│  HTTP  │ FastAPI (Python)                          │
│  (Vite dev server)   │ ─────► │  /api/*  auth, candidates, jobs, matching │
└──────────────────────┘        │                                            │
                                │  Worker threads (DB-backed job queue)      │
                                │   ├─ Pipeline A: CV processing             │
                                │   └─ Pipeline B: JD extraction / embedding │
                                │                                            │
                                │  Matching engine (Pipeline C) · SQL + math │
                                └──────────────┬─────────────────────────────┘
                                               │
                      ┌────────────────────────▼──────────────────────────┐
                      │ PostgreSQL 18 + pgvector (HNSW) + Full-Text Search │
                      └────────────────────────────────────────────────────┘
                      Original files: local private storage directory
                      AI: OpenAI-compatible API (extraction, embeddings, OCR fallback)
```

### Decisions

| Area | Decision | Why |
|---|---|---|
| Backend | **Python 3 + FastAPI**, SQLAlchemy 2 + psycopg 3 | Best ecosystem for PDF/DOCX/OCR and AI; typed request/response models. |
| Background processing | **PostgreSQL-backed job queue** (`processing_jobs`, `SELECT … FOR UPDATE SKIP LOCKED`) consumed by worker threads | No Redis/Celery to operate. Jobs survive restarts, support retries with exponential back-off and stale-lock recovery. Workers can run inside the API process (default) or as a separate process (`python -m app.worker`). |
| Schema management | Plain, numbered SQL migrations applied at start-up (`schema_migrations` table) | pgvector, HNSW partial indexes and `tsvector` DDL are expressed directly; no hidden magic. |
| Auth | Email + password (bcrypt), signed JWT in an **httpOnly, SameSite=Lax cookie** carrying the role and company (a mismatch with the account answers 401, so a role change applies at once), plus a required `X-Requested-With` header on mutating requests (CSRF defence). Roles: one `super_admin` (no company: companies, platform settings, accounts; a partial unique index allows only one), and inside a company `developer` (runs the company: accounts, inboxes, audit log), `recruiter` (day-to-day work incl. deletions) and `employee` (read-only; was `viewer`). `tests/test_roles_integration.py` walks every route for all four roles. | Keeps tokens out of JavaScript; simple RBAC. |
| Multi-company | One installation hosts several companies (section 1a). | Each company's hiring data must stay its own, also from the platform operator. |
| AI provider | OpenAI-compatible client with configurable `base_url` and models | Works with OpenAI, Azure-compatible gateways or local OpenAI-compatible servers. One provider interface (`extract_structured`, `embed`, `ocr_image`). |
| Embeddings | `text-embedding-3-small`, 1536 dimensions (configurable before first migration) | Model + dimensions stored on every embedding row; searches only compare vectors of the active model. |
| OCR | `auto`: Tesseract (via PyMuPDF) if installed, otherwise a vision-capable model transcribes rendered page images | Works on a machine without Tesseract. |
| File storage | Private directory outside any web root, content-addressed by SHA-256 | Files are served only through authenticated endpoints; PDFs are previewed as server-rendered page images. |
| Frontend | Vite + React + TypeScript + Tailwind CSS v4, TanStack Query, React Router, shadcn-style components written in-repo | Avoids heavy UI dependencies while matching the shadcn look. |

---

## 1a. Companies and isolation (migration 015)

**Model.** `companies` (name unique case-insensitively, slug, `is_active`). Every company table (candidates and all
their children, documents, identity matches, jobs and requirements, embeddings, match runs and results, shortlists,
processing jobs, scores, mail connections/messages/attachments/fetches/rejections, search documents, company
settings) has `company_id BIGINT NOT NULL` with `DEFAULT app_company_id()` and an `ON DELETE CASCADE` foreign key.
Child tables reference their parent with a composite key `(company_id, parent_id)`, so a row can never point into
another company. `users.company_id` is NULL only for the super admin (or a former super admin, switched off);
`audit_logs.company_id` NULL is a platform event; `export_artefacts` carry their owner's company. These three are
scoped in the API because sign-in looks a user up before any company is known.

**Row-level security.** Each company table has `ENABLE` + `FORCE ROW LEVEL SECURITY` and one policy,
`company_id = app_company_id() OR app_scope() = 'system'`, for reading and writing. The functions read the
transaction-local settings `app.company_id` and `app.scope`; with neither set a table shows no rows and accepts no
inserts (fail closed). The API runs as `candihub_app` (`NOLOGIN NOBYPASSRLS`, `SET ROLE` on every pooled connection),
so the policies hold even when the login user is a superuser. Migrations and tests use the owner's connection.

**Tenancy in code** (`app/tenancy.py`). A session carries its tenant in `session.info`: a company, `PLATFORM` (the
super admin: sees no company rows) or `SYSTEM` (narrow cross-company work). The settings are re-applied after every
`BEGIN`, so commits inside a request keep the scope. Request dependencies set the caller's company; the worker,
the Gmail poller, fetching older CVs, rejection e-mails and nightly maintenance list due work under `SYSTEM` and
then handle each item under its own company, so de-duplication, identity matching and automatic scoring are
company-local by construction (the same CV sent to two companies is processed in both). Stored files live under
`{kind}/c{company_id}/...`. The super admin's company totals (`app/services/companies.counts`) are aggregate
queries grouped by company and never return a row.

**Life cycle.** Switching a company off makes its users' next request answer 401 and their sign-in 403, and its
inboxes stop polling. Deleting it (the super admin types the name) cascades through every company table, removes its
accounts and its stored files after the commit, and is recorded in the platform audit log with the totals removed.

**Existing data.** Migration 015 creates **1XL Infra**, moves every existing row and every account except the super
admin into it, renames `viewer` to `employee`, and moves the rejection-e-mail settings into the company's settings.

**Tests.** `tests/test_companies_integration.py` (RLS as `candihub_app`, cross-company 404s, search, exports, skill
suggestions, artefacts, the same CV in two companies, totals without records, switching off, deleting) and the
four-role route walk in `tests/test_roles_integration.py`.

---

## 2. Pipelines

### Pipeline A: CV processing (background)

1. **Upload** → validate (extension, magic bytes, size, DOCX zip-bomb/macro checks, PDF `/Launch`/`/JavaScript` checks, optional ClamAV) → SHA-256.
2. **Exact duplicate?** Same hash already stored → record as `duplicate`, no AI calls.
3. **Text extraction** (PyMuPDF / python-docx). Hidden text (white or microscopic spans) is removed and flagged. Scanned pages → OCR.
4. **AI structured extraction** with a strict JSON schema; CV text is wrapped as *untrusted data*.
5. **Validation & anti-fabrication**: Pydantic validation; contact fields, skills and evidence quotes must be found in the source text; unverified evidence is downgraded.
6. **Normalization**: skills mapped to canonical names via an alias table (Java ≠ JavaScript, MySQL ≠ PostgreSQL, Flask ≠ FastAPI).
7. **Durations computed programmatically**: month intervals merged to avoid double-counting overlaps.
8. **Identity resolution**: email match → new version of the existing candidate; phone or exact-name match → *suggested* duplicate for HR to resolve. Never merged on names alone.
9. **Section embeddings** (profile, skills, experience, each role, each project, qualifications), personal data excluded. Embeddings are reused when the section text hash is unchanged.
10. **Store** structured profile, evidence, embeddings, full-text vector. Status → `completed`.

Statuses: `uploaded → queued → extracting_text → processing_ai → generating_embeddings → completed` (or `duplicate` / `failed`).

### Pipeline B: JD processing

`create (text / file / manual)` → AI extraction → **HR review & edit** → confirm → JD section embeddings (summary, required skills, experience, each responsibility, qualifications) → `ready`.

### Pipeline D: Gmail inbox (automatic, every 2 minutes)

`Settings → Gmail` stores the Google OAuth Client ID and (encrypted) secret. "Connect Gmail" runs the
OAuth authorization-code flow once (`access_type=offline`, scopes `gmail.readonly` and `gmail.send`, the latter only
for rejection e-mails and recorded per inbox as `can_send`; signed state bound to
the super admin's browser by a cookie); the **refresh token** is stored encrypted (Fernet, key from
`CREDENTIALS_KEY` or derived from `JWT_SECRET`), 1-hour **access tokens** are renewed automatically.
`invalid_grant` (revoked / expired) → status *reconnect required*, polling stops.

A worker thread polls when due (single poller across processes via a PostgreSQL advisory lock):
list `has:attachment … after:<watermark − 2 days>` → skip e-mail ids already recorded
(`mail_messages.gmail_id` unique → exactly once) → oldest first, max 40 per poll →
per attachment: type/size check → `validate_upload` → text (no OCR, no AI) → **rule-based CV
detection** (`app/mail/detect.py`, score 0–100: ≥55 likely, 30–54 possible, <30 ignored) →
`ingest_cv_bytes(source="email")`. The AI extraction returns `document_is_cv`; an e-mailed document
the AI rejects becomes `not_cv` (no candidate, file deleted). Sender, subject and decision of every
attachment are recorded; e-mails without a CV are anonymised after 90 days and records are erased
with the candidate.

**Fetch older CVs** (on request, `app/mail/fetch.py`): a recruiter asks for N older e-mails of one inbox. A
`mail_fetches` row records it; the mailbox worker thread runs one batch (40 e-mails) per turn under the same advisory
lock as the poller. Each batch lists `QUERY_FILTER before:<cursor>` newest first, skips ids already in `mail_messages`
(failed ones under 3 attempts are retried), processes the rest with `process_message`, and counts each e-mail in its own
transaction. `cursor_at` (the oldest date reached, also taken from known e-mails while listing) makes the next batch
list below it, so a long history is never re-listed from the top. Done when N e-mails were checked or Gmail has no
older page (`exhausted`). Lost access / switched off / removed inbox → `failed` with the reason; Gmail 5xx → retried
after a minute, failed after 15 in a row. One active fetch per inbox (partial unique index).

### Pipeline E: Rejection e-mails (on request, off by default)

Settings (`app_settings` row `rejections`): enabled, `enabled_since`, days, bands, company, subject, body. Only
processed e-mails received after `enabled_since` count; due = received + days. `app/mail/rejections.py` assesses each
due e-mail in one batched pass (`_facts`: candidates, shortlists, open jobs, current scores, inboxes, team addresses,
already-sent pairs, sends in the last 24 h) and decides: *not planned* (with the reason), *waiting* (CV being read or
scored, inbox cannot send, daily limit) or *send*. The role: recruiter's choice, else a title named in the subject,
else the best score; the band comes from the scoring model's bands.

The mailbox worker thread calls `run_due()` every 30 s under advisory lock 724102 (200 assessed, 20 sent per pass).
Sending claims the `mail_rejections` row with an upsert to `sending` (only from `scheduled`), guarded by a partial
unique index on `(lower(to_address), job_id)` for `sending`/`sent`, so one person gets at most one e-mail per role. The
e-mail (`EmailMessage`, plain text, fixed Message-ID) goes through `POST /gmail/v1/users/me/messages/send`. Retryable
errors back off 5 m / 30 m / 2 h / 6 h, 5 attempts; before resending, `in:sent rfc822msgid:<id>` is searched. A row left
in `sending` for 15 minutes (a crash) goes back to `scheduled`. Missing send permission sets `can_send=false` and tells
the super admin; a revoked token marks the inbox for reconnecting.

### Pipeline C: Automatic scoring (no AI calls)

* CV completed → `cv_score` job → scored against every `ready` job.
* Job confirmed → `job_score` job → every active candidate scored against it.
* Results: `candidate_job_scores` (one row per candidate × job, upserted) with `spec_hash` = hash of
  the job's confirmed requirements + model version; the job keeps one copy of the requirements
  (`job_descriptions.score_spec`). Scores whose hash no longer matches are hidden and recomputed;
  the worker re-queues stale jobs hourly (e.g. after a model change).
* Each score depends only on that CV and that job; the ranking on the job page is a sort of the
  stored scores. The manual hybrid search below remains available through the API only.

### Pipeline C (legacy API): Hybrid search

1. **Retrieval** (each limited, default 300):
   - Vector: HNSW ANN on three section pairs (JD summary↔CV profile, JD skills↔CV skills, JD experience↔CV experience).
   - Keyword: PostgreSQL FTS (skill keys + titles + text) ranked with `ts_rank_cd`.
   - Structured: normalized skill matches + experience.
2. **Reciprocal Rank Fusion** `Σ 1/(k + rank)` (k = 60): prioritises / caps the pool only.
3. **Feature computation in SQL**: best section match per responsibility (`MAX` cosine), role relevance, skill evidence status.
4. **Fitness function** (deterministic, pure Python, unit tested) with HR-adjustable weights.
5. Persist the run and results (search history) with the model version used.

---

## 3. Scoring model (r2: fixed, calibrated, not user-editable)

The scoring model is defined once in `backend/app/matching/config.py` and applied to every JD and
every CV. There is no UI or API to change weights or thresholds; HR controls *what* a job requires
(skill groups, core/mandatory flags, responsibilities, qualifications), not *how* it is scored.

### Why r1 was replaced
A real AI-Engineer CV scored 35 where recruiters expected 75–80. Causes: 40 listed tools were treated
as 40 independent must-haves (alternatives such as "Pinecone, Qdrant, ChromaDB" each required);
skills present in the CV text but missed by extraction ("RAG", "MCP", "Anthropic") got no credit;
whole-role similarity mislabelled AI internships as irrelevant; and every weight/threshold was a
user-editable guess.

### Requirement model
* **Skill groups**: the JD is extracted into groups of interchangeable items with synonyms
  (e.g. *Vector databases* = Pinecone | Qdrant | ChromaDB | pgvector). Soft skills are filtered out
  (shown, never scored). Groups central to the role are **core** (count double). At most 4 groups may be
  mandatory; if the AI flags more, none are treated as mandatory.
* Extraction runs at temperature 0 so the same JD always yields the same requirements.

### Evidence model
* **Lexical**: every item/synonym is searched in the full CV text (links/e-mails removed) with
  technology-aware word boundaries. Found in a role/project = *documented* (1.0), elsewhere = *listed* (0.8).
* **Semantic**: each CV is split into evidence chunks (each bullet, project, education entry,
  certificate) and embedded once. Each JD requirement is compared with every chunk; the best match is
  the evidence (and is shown to HR).

### Criteria and fixed weights
| Criterion | Weight | Calculation |
|---|---|---|
| Required skills | 35 | group credit = max(0.75·best item + 0.25·avg item, 0.8·semantic); weighted coverage ÷ 0.75, capped at 100 |
| Responsibilities | 30 | per duty: normalized best chunk similarity; mean after ignoring the lowest 20 % (generic duties) |
| Relevant experience | 20 | months in relevant roles (overlaps once) ÷ minimum (12-month reference if none stated) |
| Preferred skills | 10 | as required skills, coverage target 0.60 |
| Education | 5 | best qualification ↔ education/certification similarity |

Not-applicable criteria are excluded and weights renormalized. Unknown information lowers only the
documented score and raises the upper bound (never a confirmed mismatch). Mandatory requirements are
reported separately and never reject anyone. Bands: ≥80 strong, ≥65 good, ≥50 partial, <50 weak.

### Calibration (tests/calibration)
* Similarity ranges measured on real and synthetic CVs: unrelated chunk evidence ≤ ~0.37,
  relevant median 0.47–0.56 → requirement normalization L = 0.33, U = 0.60; education L = 0.37, U = 0.52.
* Role relevance = mean of the role's 3 strongest bullet ↔ requirement matches ≥ 0.47
  (unrelated roles measured ≤ 0.46, relevant ≥ 0.479), or ≥ 2 required groups named in the role.
* 10 CVs (2 real, 8 synthetic) × 2 real JDs = 20 cases with recruiter-judged ranges; all 20 pass, and
  perturbing any constant changes at most one borderline case (`python -m tests.calibration.robustness`).
* `tests/test_calibration.py` replays the cached features offline on every test run.

To change the model: edit `config.py`, rebuild features if extraction changed
(`python -m tests.calibration.build`), run `python -m tests.calibration.report` and the test-suite.

---

## 4. Delivery stages

1. Project setup, database, migrations, auth.
2. Upload, validation, text extraction/OCR, AI extraction.
3. Normalization, embeddings, candidate storage, duplicates/versions.
4. JD processing with review.
5. Hybrid retrieval, RRF, fitness function, explanations.
6. React frontend (dashboard, upload, candidates, profile, jobs, matching workspace, comparison, processing centre, settings).
7. Tests (unit tests for all formulas, normalization, durations, validation; integration tests against PostgreSQL), evaluation harness (keyword-only vs vector-only vs hybrid vs hybrid+fitness, Precision@10/20, recall, nDCG), security review.

## 5. Out of scope (v1) / future

- E-mail ingestion beyond Gmail attachments: CVs sent as links (Drive, job portals) or pasted in the body; other mail providers (the poller talks to a small Gmail client, so another provider only needs the same three calls).
- Cross-encoder / LLM re-ranking of the top results (optional, would add AI cost).
