<!-- featureos:global-header@1.0.0 -->
# Global header: findings and decisions (spec global-header 1.0.0)

Date: 2026-11-30. First install (no `featureos:global-header` marker or `.featureos/global-header.json` existed).

## The project

| Looked for | Found in Candihub |
| --- | --- |
| Frontend | React 19, TypeScript, Vite 6, Tailwind v4 with CSS-variable tokens (`src/index.css`), lucide icons, sonner toasts, TanStack Query, React Router 7 |
| Theme switch | `.dark` class on `<html>` (Tailwind `dark:` variant), set before paint by an inline script; key `ats-theme` |
| Brand colour | `--primary` (and `--primary-hover/-soft/-mid`, `--ring`, `--ink`) as fixed teal hex values, plus four teal literals in `login.css`, `KpiCards.tsx`, `SettingsPage.tsx`, `index.css` |
| Sizes | About 200 fixed-pixel sizes (`text-[13px]`, `h-[34px]`, ...) and a 14px body |
| Backend | FastAPI, SQLAlchemy 2, PostgreSQL + pgvector, numbered SQL migrations run on start-up (`app/migrate.py`), cookie session, roles super_admin / recruiter / viewer, PostgreSQL rate limiter |
| Companies / tenants | None: one organisation per installation |
| Notifications | None |
| Search | A Ctrl K palette (`CommandPalette.tsx`) calling the candidate and job list endpoints; no index, no results page |

## The old header, control by control

| Old control | Where it was | Where it is now | Checked |
| --- | --- | --- | --- |
| Open navigation (below 1024px) | top bar | header menu button "Open menu": 280px drawer, closes on backdrop, `Esc` and choosing a link | works |
| Breadcrumb | top bar, from a path table | header breadcrumb from route patterns (`lib/routes.ts`), record name as a third level | works |
| Search button (phones) | top bar | header search button (icon only up to 1100px) | works |
| Upload CVs | top bar, 640px and wider, recruiters | same place in the header, same rule | works |
| Search button + `Ctrl K` | sidebar | header search button; `Ctrl/⌘ K` (opens and closes) and `/` | works |
| Avatar, name, role | sidebar foot | profile chip and menu | works |
| Dark mode toggle | sidebar foot | Display settings → Theme, and a palette quick action | works |
| Sign out (no confirmation) | sidebar foot | sign-out circle, profile menu and a palette action, all with "Sign out?" | works |
| Collapse | sidebar foot | header collapse button and a palette action; state kept | works |
| Gmail inbox card, Live badge, menu links, logo | sidebar | unchanged (the sidebar is the project's own) | works |

Removed: `frontend/src/components/CommandPalette.tsx` and the sidebar's search, avatar, theme, sign-out and collapse
controls (backup: `.dev/backups/header-before-global-header-2026-11-30/`). Storage migrated on first load and the old
keys removed: `ats-theme` → `candihub.display` (`theme`), `ats-sidebar` → `candihub.sidebarCollapsed`.

## Decisions taken with the user before building

1. Notifications for: new CVs from Gmail, a CV that failed to process, a possible duplicate, a Gmail inbox that needs
   signing in again.
2. Text size: every size converted to `rem`, so S / M / L scale every page (Medium looks exactly as before).
3. Accents: Candihub teal as the default, then the spec's other twelve.
4. Vitest added for the frontend logic the spec asks to test.

## Where Candihub differs from the spec

- **No companies.** `companyId` is left out of both tables; the profile chip and menu show the role where the spec
  shows the company. Record ids are numbers (the project's convention), shown as `#42`.
- **Migration** `009_global_header.sql` in the project's numbered-SQL runner (the spec's Prisma command does not apply);
  it runs on the next start of the API.
- **Endpoints the project already had:** `GET /api/auth/me` (instead of `/api/me`) and `POST /api/auth/logout`.
- **Search modules:** Candidates, Jobs and People (accounts, super admin only, so others see them only as the withheld
  count), plus Pages and Actions from the app. Statuses are the records' own words (Active, Archived, Ready, ...).
- **Default teal** is `#0c8276` instead of `#0d8a7e`: the spec's readable-text rule (and its 4.5:1 bar) would otherwise
  turn every primary button's text black; the 4% darker teal keeps white text at 4.7:1.
- **Project type and copy rules win over the reference:** Google Sans (not Geist), weights 400/500, the role chip in
  sentence case, no em dashes, no trailing periods on labels.
- **First visit:** with nothing saved, the theme follows the system setting, as the old header did; Reset goes to light.
- **Medium** is the browser's own size (16px) so nothing changes for anyone who never opens the panel; Small and Large
  keep the spec's ratios (90% and 110.7%).
- **Spacing** drives Tailwind's `--spacing`, so every padding, gap and control height follows (32 / 36 / 40px controls).
- **Signed-out pages** have their own frame (the sign-in page), so the header is not shown there; they still follow the
  accent. The sign-in page keeps its fixed one-screen layout (checked at Large text on 1280×620: no scroll).
- **The palette's sidebar action** opens the drawer below 1024px, where there is no rail.
- **Notifications are kept** (the spec leaves retention open). `GLOBAL_SEARCH` was not added: nothing needed it.

## Not verified

- `prefers-reduced-motion`: every animation is switched off in CSS, but the browser pane cannot emulate the setting.
- Real Gmail events: the poller, worker and pipeline hooks are covered by integration tests (the duplicate one through
  the real CV pipeline with the synthetic AI), not by a live inbox.
- Desktop screenshots were taken with the page scaled down (the browser pane was hidden); layout at 1440px was measured
  in the page itself.
