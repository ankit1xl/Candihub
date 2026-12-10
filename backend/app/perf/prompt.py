# featureos:page-performance@1.2.0
"""The Fix prompt: a ready-to-paste request to fix a slow page, written from the page's own figures.

No AI is involved: everything in it is already on screen, and turning it into prose is string formatting. It is
deterministic: the clock is read once (for the header) and nothing unordered is iterated, so the same figures always
give the same text and two copies can be compared line by line. Nothing is stored, and nothing is sent anywhere: the
person copies it, or downloads it, and pastes it where they choose.
"""

from __future__ import annotations

from typing import Any

from app.perf import catalog, stats
from app.perf import config as cfg

STACK = ("React 19 + Vite + TanStack Query frontend; FastAPI + SQLAlchemy 2 backend on PostgreSQL with row-level "
         "security per company")

RULES = """## Rules — the assistant must follow these
1. Do NOT change any business logic, control flow, routing, permission checks or API contracts.
2. Only make the page faster: indexes, pagination, caching, fewer fields, smaller replies, lazy loading.
3. Keep every response shape exactly as it is — the frontend must not need changes unless a task below says so.
4. Keep the diff minimal — do not refactor or rename.
5. For each change, say what to measure afterwards so the result can be checked in Candihub → Page performance."""

DO_NOT = """## Do not
- Do not change what the endpoints return or how the page is routed.
- Do not remove or alter any calculation, filter, permission check or the row-level security between companies.
- Do not add a new dependency for this."""


def _lim(th: dict, metric: str) -> str:
    t = th[metric]
    if metric in cfg.SECONDS:
        return f"Warning {stats.fmt_limit(t['warning'])} · Slow {stats.fmt_limit(t['slow'])} · Critical {stats.fmt_limit(t['critical'])}"
    return f"Warning {stats.fmt_pct(t['warning'])} · Slow {stats.fmt_pct(t['slow'])} · Critical {stats.fmt_pct(t['critical'])}"


def _status_word(level: str) -> str:
    return "OK" if level == "healthy" else level.capitalize()


def _tasks(r: dict[str, Any], page: dict[str, Any], eps: list[dict], cmds: list[dict]) -> list[str]:
    kind = r["kind"]
    name = page["name"]
    if kind == "failing":
        return [r["text"].replace("Fix the failing request: ", "Reproduce the failure of ") + " and fix its cause — check the "
                "backend log for that request.",
                "Make the page tolerate a failed call: show its error state instead of an empty widget.",
                f"Re-measure in Candihub → Page performance → {name}: target failed requests under the Warning limit."]
    if kind == "db":
        heavy = sorted(cmds, key=lambda c: (-c["total"], c["label"]))[:3]
        out = [f"Find the query behind {c['m']} {c['p']} that reads `{c['label']}` ({c['runs']} runs, "
               f"{stats.fmt_ms(c['avg'])} average) and add the index its filter and sort need, or read fewer rows."
               for c in heavy] or ["Find the slowest query behind the page's API calls and add the index it needs."]
        return out + [f"Re-measure in Candihub → Page performance → {name}: target the database share and the P95 load."]
    if kind == "api":
        heavy = sorted(eps, key=lambda e: (-(float(e.get('server_ms') or 0) - float(e.get('db_ms') or 0)), e["m"], e["p"]))[:2]
        return [f"Profile {e['m']} {e['p']}: its own work (without the database) averages "
                f"{stats.fmt_ms(float(e.get('server_ms') or 0) - float(e.get('db_ms') or 0))}. Cache what does not change "
                "and compute less per request." for e in heavy] + \
               [f"Re-measure in Candihub → Page performance → {name}: target the P95 load under the Warning limit."]
    if kind == "network":
        big = sorted(eps, key=lambda e: (-float(e.get('kb') or 0), e["m"], e["p"]))[:2]
        return [f"Make the reply of {e['m']} {e['p']} smaller ({round(float(e.get('kb') or 0))} KB per call): return only the "
                "fields the page shows and page long lists." for e in big] + \
               ["Merge calls the page makes one after another where the same data could come in one reply.",
                f"Re-measure in Candihub → Page performance → {name}."]
    if kind == "render":
        return ["Find the component that draws the most rows or the heaviest chart on first open and paginate, virtualise "
                "or defer it.", f"Re-measure in Candihub → Page performance → {name}: the render share should drop."]
    if kind == "spread":
        return ["Compare the slow opens with the quick ones in the API calls table: which call or company is slow only sometimes?",
                "Fix that case (usually a company with much more data, or a cold start after signing in).",
                f"Re-measure in Candihub → Page performance → {name}: the gap between typical and slowest should close."]
    if kind == "lcp":
        return ["Draw the page's frame and headline before its data arrives.",
                "Load large images and charts after the main content.",
                f"Re-measure in Candihub → Page performance → {name}: target LCP P75 under the Warning limit."]
    if kind == "ttfb":
        return ["Check the web server and proxy in front of the app: compression, caching of the built files, cold starts.",
                f"Re-measure in Candihub → Page performance → {name}: target TTFB P95 under the Warning limit."]
    return ["Compare this page's API calls and render time with an earlier period and find what changed.",
            f"Re-measure in Candihub → Page performance → {name}."]


def page_section(page: dict[str, Any], f: dict[str, Any], th: dict, r: dict[str, Any], eps: list[dict],
                 cmds: list[dict], scope_label: str, period_label: str, open_incident: str | None) -> str:
    lv = stats.level_set(f, th)
    lines = [f"# Fix page speed — {page['name']} ({page['route']})", "",
             "> Generated by Candihub — read-only suggestion. This prompt does not modify your code.", "", RULES, "",
             "## Context",
             f"- Organization: {scope_label} · Page: {page['name']} (`{page['route']}`, type: {page['kind']}) · Period: {period_label}",
             f"- Stack: {STACK}",
             f"- Limits (P95 load): {_lim(th, 'pageLoad')} · Failed requests: {_lim(th, 'errorRate')}"]
    if open_incident:
        lines.append(f"- Open incident: {open_incident}")
    lines += ["", "## What was measured", "| Measure | Value | Limit | Status |", "|---|---|---|---|",
              f"| Page loads | {f['loads']} ({f['users']} user{'s' if f['users'] != 1 else ''}) | — | — |",
              f"| Typical open (P50) | {stats.fmt_ms(f.get('p50'))} | — | — |",
              f"| P95 load | {stats.fmt_ms(f.get('p95'))} | {stats.fmt_limit(th['pageLoad']['warning'])} | {_status_word(lv['pageLoad'])} |",
              f"| Loads with a failed request | {stats.fmt_pct(f.get('error_pct'))} | {stats.fmt_pct(th['errorRate']['warning'])} | {_status_word(lv['errorRate'])} |",
              f"| TTFB P95 (full loads) | {stats.fmt_ms(f.get('ttfb_p95'))} | {stats.fmt_limit(th['ttfb']['warning'])} | {_status_word(lv['ttfb'])} |",
              f"| LCP P75 (full loads) | {stats.fmt_ms(f.get('lcp_p75'))} | {stats.fmt_limit(th['lcp']['warning'])} | {_status_word(lv['lcp'])} |"]
    parts = f.get("parts") or {}
    if parts:
        lines += ["", "## Where the time goes (average open)"]
        for key, label in (("db", "Database queries"), ("api", "API processing"), ("network", "Network"), ("render", "Frontend render")):
            lines.append(f"- {label}: {stats.fmt_ms(parts.get(key, 0.0))}")
    if eps:
        lines += ["", "## API calls on this page", "| Endpoint | Calls | Avg | API time | Database | Size | Errors |",
                  "|---|---|---|---|---|---|---|"]
        for e in sorted(eps, key=lambda e: (-float(e.get('avg_ms') or 0), e["m"], e["p"]))[:10]:
            lines.append(f"| {e['m']} {e['p']} | {int(e['calls'])} | {stats.fmt_ms(e.get('avg_ms'))} | "
                         f"{stats.fmt_ms(e.get('server_ms'))} | {stats.fmt_ms(e.get('db_ms'))} | "
                         f"{round(float(e.get('kb') or 0), 1)} KB | {int(e.get('failed') or 0)} |")
    if cmds:
        lines += ["", "## Database commands (table and command only — never a query's values)",
                  "| Command | Behind | Runs | Avg | Max |", "|---|---|---|---|---|"]
        for c in sorted(cmds, key=lambda c: (-c["total"], c["label"], c["p"]))[:10]:
            lines.append(f"| {c['label']} | {c['m']} {c['p']} | {c['runs']} | {stats.fmt_ms(c['avg'])} | {stats.fmt_ms(c['max'])} |")
    lines += ["", "## Diagnosis", r.get("problem") or r["text"], f"Why: {r['why']}", "", "## Tasks"]
    lines += [f"{i}. {t}" for i, t in enumerate(_tasks(r, page, eps, cmds), 1)]
    lines += ["", DO_NOT]
    return "\n".join(lines)


def filename(routes: list[str], period: str) -> str:
    if len(routes) == 1:
        slug = routes[0].strip("/").replace("/:id", "").replace("/", "-") or "page"
        return f"fix-page-speed-{slug}-{period}.md"
    return f"fix-page-speed-{len(routes)}-pages-{period}.md"


def known_routes(routes: list[str]) -> list[str]:
    """The pages asked for, in the catalog's order (so the document never depends on the order they were ticked)."""
    wanted = set(routes)
    return [p.route for p in catalog.PAGES if p.route in wanted]
