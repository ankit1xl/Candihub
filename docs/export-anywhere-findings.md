<!-- featureos:export-anywhere@1.0.1 -->
# Export anywhere: findings and decisions (spec export-anywhere 1.0.1)

Date: 2026-11-30. First install: no `featureos:export-anywhere` marker, no `.featureos/export-anywhere.json` and no
export code existed. The sweep for `Export`, `Download`, `CSV`, `XLSX`, `toCSV`, `download=` and
`Content-Disposition` found one hit, the original-CV download in `backend/app/api/documents.py`. That is a file
download, not an export, so it stays.

## The project

| Looked for | Found in Candihub |
| --- | --- |
| Frontend | React 19, TypeScript, Vite 6, Tailwind v4 with CSS-variable tokens (`src/index.css`), lucide icons, sonner toasts, TanStack Query, React Router 7 |
| Theme switch | `.dark` class on `<html>`, accent and sizes from the header's display settings |
| Dialogs | Custom portal dialogs; `#root` made `inert` while one is open; one Escape stack (`lib/escape.ts`) |
| Lists | Each list screen builds a query string for its list endpoint (`ListControls.tsx`, `FilterBar`) |
| Backend | FastAPI, SQLAlchemy 2, PostgreSQL + pgvector, numbered SQL migrations run on start-up, cookie session with roles super_admin / recruiter / viewer, PostgreSQL rate limiter, audit log, notifications, mailer |

## Decisions taken with the user before building

1. **Libraries**: the user asked for a browser stack (ExcelJS, pdf-lib, a CSV helper) instead of Python, then chose
   "In the browser". Files are built in a Web Worker; the server checks the role, sends the rows and logs the export.
   Used: `exceljs`, `pdf-lib` + `@pdf-lib/fontkit` (Liberation Sans from `pdfjs-dist`, so accents survive),
   `hyparquet-writer` (Snappy built in, Zstandard from `@bokuweb/zstd-wasm`, gzip from `fflate`), `fflate` for zip,
   `hyparquet` + `hyparquet-compressors` and `pdfjs-dist` to read files back for the preview.
2. **SQL dialect**: PostgreSQL.
3. **Large exports**: background build, bell notification and e-mail with a link, file kept 24 hours.
4. **Screens**: Candidates and candidate scores, Jobs, Pipeline, Uploads, and the admin lists (Processing, Settings →
   Users, Settings → Audit log). The Dashboard was not chosen.

## How it works

1. The **Export** button opens the dialog with `GET /api/exports/sources/{key}`: the columns this role may see and
   the counts for "Current filter", "All records" and "Selected rows".
2. Preview or Export calls `POST /api/exports/rows`. The server re-runs the screen's own list query with the same
   filters (the request carries the list's query string), pages through it, keeps only the chosen visible columns and
   returns typed values (numbers as numbers, datetimes in ISO 8601 with offset, lists as lists). Refused: unknown or
   hidden columns (422), more than 50,000 rows (422 with the count), more than 1,000 selected IDs. Rate limit: 60 per
   10 minutes per person. Audit: `export.prepared`.
3. The Web Worker builds the file. The preview reads that same file back from its bytes (`decode.ts`), so what it shows
   is what Export writes.
4. Downloading logs `export.downloaded` (`POST /api/exports/log`).
5. When the estimate is over 10 seconds, the dialog closes and the build continues in the background; the file is
   uploaded (`POST /api/exports/artefacts`, 20 an hour, 200 MB at most, safe file names only), the bell and an e-mail
   link to `/exports/<id>`. Only the owner can read it (404 for anyone else), and after 24 hours it answers 410; the
   worker deletes expired files.

## Problems found while testing, and fixed

| Problem | Fix |
| --- | --- |
| The first export in development made Vite reload the page (it discovered the worker's libraries late) | `optimizeDeps.include` lists them in `vite.config.ts` |
| PDF preview stayed blank in a background tab: pdf.js waits for animation frames there | Pages are drawn with the print intent, which does not wait for frames |
| PDF tables wasted space: every column shrank alike, so "Candida/te ID", phone numbers and "Complet/ed" broke mid-word while Skills got 60pt; 27 candidates took 22 pages | Each column gets what it cannot do without (its longest word; whole numbers and IDs), then spare width goes to whichever column saves the most lines; one type step down (8.5 → 7.5pt) when that makes a long-text table over a quarter shorter. 27 candidates now take 9 pages. Regression test reads the PDF text back |
| PDF dates printed as `2026-11-30T16:17:36+04:00` | A PDF is read, so ISO dates print as `2026-11-30 16:17`; the time zone is in the page header. The data formats keep full ISO 8601 |
| A page behind the PDF preview showed white, hiding the spinner | Grey desk background (`.xp-desk`) |
| "Pick at least one column" stayed after choosing columns again | A message is cleared as soon as the columns, format, scope or options change |
| Escape with a dropdown open closed the whole dialog when focus was not on the dropdown (Safari does not focus clicked buttons) | An open dropdown listens for Escape on the page, and the Escape stack steps aside while one is open |
| Preview on phones was 32px narrower than the screen | Full width below 600px |
| The background upload answered `expiresAt` in UTC, the read endpoint in the server's zone | Times are read back from the database after saving |

## Second pass: the PDF and branding (after a real Pipeline export)

A 15-column Pipeline PDF broke words mid-way ("Attachme/nt ID", "2026-11-3/0", "hr@1xl.co/m"), squeezed Job scores
to about 45pt and had no logo. Cause: when 15 columns did not fit A4 landscape, every column shrank by the same
proportion. Fixed:

| Change | Where |
| --- | --- |
| Words break only between words; a long word breaks after `@ / - _ : ; ,` (an e-mail after the `@`); characters last. A word up to 46pt (`Completed`, `hr@1xl.com`) never breaks | `builders/pdf.ts` `wrap`, `pieces` |
| When the minimums do not fit, only the widest columns give way (`capLeast`); short columns keep their width | `builders/pdf.ts` |
| Spare width goes where it saves the most lines, counting each cell's lines too, so a long column still gets width when another ties it for the tallest cell | `tableLines`, `fitColumns` |
| A table too wide for A4 landscape at 8.5 or 7.5pt is laid out on A3 landscape (prints on A4 with "fit to page"). The preview's page chip says the paper, e.g. "Page 1 of 4 · A3 landscape" | `builders/pdf.ts`, `ExportPreview.tsx` |
| Every PDF page: Candihub icon and gradient wordmark, a teal rule, title, summary; shaded header row; banded rows; "Candihub · title" and "Page n of m" at the foot | `builders/pdf.ts`, `brand.ts` |
| HTML: the logo (icon embedded, wordmark as inline SVG), banded rows, sticky header, readable dates, dates and numbers kept on one line | `builders/text.ts` |
| Excel: the logo and title on Export info, a shaded bordered header, long text wrapped in its column; the preview draws the sheet's pictures and row heights | `builders/xlsx.ts`, `decode.ts`, `ExportPreview.tsx` |
| "Exported by ..." when the account's name has no letters: now the e-mail alone | `backend/app/services/exports.py` `exported_by` |

Result on the real data: Pipeline 14 pages → 4 (A3), Candidates 22 → 9, every other source checked (Jobs 1, Candidate
scores 2 on A3, Uploads 3, Processing 7, Users 1, Audit log 16). Formats with no place for a picture (CSV, TSV, JSON,
NDJSON, XML, SQL, Markdown, Parquet) carry "Candihub" in their export summary.

## Assumptions (where the spec was silent)

- **Formula guard on phone numbers**: the spec's rule (prefix values starting `=`, `+`, `-`, `@`) is applied as
  written, so `+971 …` is written as `'+971 …` in CSV and TSV. Without it Excel reads such a phone number as a formula
  and shows an error. Excel files are typed and need no guard.
- **Empty exports** are allowed: a filter with 0 rows gives a file with the header and the export information.
- **Locked columns**: none of today's columns are role-restricted inside a source, so the "locked" row in the column
  list never shows; the mechanism (`Col.min_role`) is tested with a patched column.
- **Admin lists**: Users and Audit log are super-admin sources; a recruiter or viewer gets 404 for them, as for any
  unknown source.
- **File names**: `<source>-<date in your time zone>[-selection].<ext>`, lower case, ASCII.
- **Background threshold**: an estimate from rows × columns per format; 10 seconds as in the spec.

## Places

| Place | Source | Status |
| --- | --- | --- |
| `/candidates` | `candidates` | done |
| `/jobs/:id/match` (candidate scores, with "Selected rows") | `job-scores` | done |
| `/jobs` | `jobs` | done |
| `/pipeline` (CVs received / ignored) | `pipeline` | done |
| `/upload` (uploaded documents) | `documents` | done |
| `/processing` | `processing` | done |
| `/settings?tab=users` | `users` (super admin) | done |
| `/settings?tab=audit` | `audit-log` (super admin) | done |
| `/dashboard` | none | skipped: the user did not choose it (charts and counts, not a list) |
| `/search`, `/notifications`, record pages | none | skipped: not lists the user chose |

## What was checked

- Backend (second pass): `pytest` 218 passed; integration 119 passed (adds the name fallback).
- Backend (first pass): `pytest` 218 passed (8 skipped); integration (`-m integration`, PostgreSQL test database) 118 passed,
  including 10 export tests (sources by role, typed rows, refusals, preview limit, logging and rate limit, admin
  sources, artefact owner, 24-hour expiry and cleanup, file-name checks) and a candidate-scores export with a selection.
- Frontend (second pass): `npx vitest run` 57 passed, including the 15-column Pipeline PDF read back with pdf.js (whole words, e-mails broken after the `@`, the icon embedded), the logo in HTML and Excel, and Excel wrapping.
- Frontend (first pass): `npx vitest run` 54 passed (27 export tests: every format, names, values, injection guard, PDF layout,
  Parquet with each compression, zip contents and byte-identical rebuilds); `npx tsc -b` clean; `npm run build` emits
  the worker, fonts, wasm and the pdf.js worker.
- In the browser, against a copy of the real database:
  - All 12 formats built and previewed on Candidates at 1440px.
  - Each place exported a file, through the toast's Download (CSV, Excel, JSON, Markdown, SQL, TSV, NDJSON).
  - "Selected rows" on Matching.
  - Escape order: dropdown, then preview, then dialog, with focus returned each time.
  - Refusals for no columns and an empty zip.
  - Zip entries opened in place.
  - Background path: artefact, bell, `/exports/<id>`, not found, and expired (410).
  - Phone (390px) and tablet (820px) layouts.
  - Every place's button and dialog in light and dark.
  - No console errors from the feature.
- Not checked: a real 10-second export through the dialog (the test data has at most 191 rows; the same calls were
  made directly), the e-mail itself (no mail server in the test setup), and a viewer account in the browser (covered
  by the role integration tests).
