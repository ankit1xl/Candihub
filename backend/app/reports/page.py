# featureos:scheduled-reports-module@1.0.10
"""The shared report page, the stop page and the workbook drawn as HTML (parts 89-99, 113-117, 123-128, 149-151,
170, 186).

Server-rendered HTML and CSS, **no script**, light only, no shell: the page is one send, drawn from the run's stored
snapshot, and a dead end — the only way into Candihub is an ordinary link to its front door.

* ``render_page`` — three faces at one address: live (the report), expired and stopped (no figure, no download,
  who to ask, and a sign-in link).
* ``render_workbook_html`` — the workbook as pages: the file bar with the download on top, the sheet in a window of
  fixed height with its own always-visible scrollbar, and CSS-only radio tabs underneath (never ``:target``). The
  window is the one vertical scroller inside the report; each table's header row sticks to its top; nothing inside it
  scrolls on its own; no ``overscroll-behavior: contain`` anywhere. The page and the builder's preview both use it.
* ``render_stop_page`` — confirm, stopped, invalid: a plain form POST, no script.

Privacy: only the model's fields are printed; the recipient's address is shown masked.
"""

from __future__ import annotations

import base64
import html
from typing import Literal

from dataclasses import dataclass

from app.reports import charts
from app.reports.email import covers_words, schedule_line
from app.reports.model import (LINK_WINDOW_DAYS, LOGIN_PAGE_ROWS, PRODUCT, Column, LoginHistory, ReportModel,
                               ScheduleDef, Section, Sheet, Table)
from app.reports.palette import BOARD, PALETTE as P, SANS, TAGLINE, TONE, VERDICT, WORDMARK
from app.reports.subject import file_names
from app.reports.xlsx import ABOUT_DASH, sheet_titles

Face = Literal["live", "expired", "stopped"]
NUMERIC = ("count", "rate", "duration")


@dataclass(frozen=True)
class PageLinks:
    pdf: str | None              # the file links (the configured API address, part 96)
    xlsx: str | None
    stop: str                    # the stop link
    sign_in: str                 # Candihub's front door


def e(text: object) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def mask_address(address: str | None) -> str:
    """"ada.lovelace@acme.test" → "ad…@acme.test": the page says whom it was shared with without printing the address
    in full, so a forwarded link does not hand it on."""
    if not address:
        return ""
    if "@" not in address:
        return address
    local, _, domain = address.partition("@")
    return f"{local[:2]}…@{domain}"


def _img(svg: str, alt: str, cls: str) -> str:
    data = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f'<img class="{cls}" src="data:image/svg+xml;base64,{data}" alt="{e(alt)}">'


# ---------------------------------------------------------------- styles
BASE_CSS = f"""
:root{{color-scheme:light}}
*,*::before,*::after{{box-sizing:border-box}}
html{{-webkit-text-size-adjust:100%}}
body{{margin:0;background:{P['ground']};color:{P['ink']};font:14px/1.5 {SANS}}}
a{{color:{P['brand']}}}
a:focus-visible,button:focus-visible,[tabindex]:focus-visible,summary:focus-visible{{outline:2px solid {P['brand']};outline-offset:2px}}
@media (prefers-reduced-motion:reduce){{*,*::before,*::after{{transition:none!important;animation:none!important;scroll-behavior:auto!important}}}}
"""

WB_CSS = f"""
.wb{{position:relative;min-width:0;background:#fff;color:{BOARD['ink']};border:1px solid {P['line']};border-radius:10px;overflow:hidden;font-size:12.5px;display:flex;flex-direction:column}}
.wb-bar{{display:flex;align-items:center;gap:8px;padding:8px 12px;background:{BOARD['navy']};color:#fff;flex-wrap:wrap}}
.wb-logo{{display:inline-grid;place-items:center;width:20px;height:20px;border-radius:4px;background:#fff;color:{BOARD['navy']};font-weight:800;font-size:11px}}
.wb-fn{{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600}}
.wb-count{{opacity:.85;font-size:12px}}
.wb-dl{{display:inline-block;background:rgba(255,255,255,.16);color:#fff;border-radius:6px;padding:4px 10px;font-size:12px;text-decoration:none;font-weight:600}}
.wb-dl:hover{{background:rgba(255,255,255,.26)}}
.tab-input{{position:absolute;left:12px;bottom:10px;opacity:0;width:1px;height:1px;margin:0;pointer-events:none}}
.wb-sheets{{position:relative}}
.wb-sheet{{display:none;height:min(34rem,70svh);overflow:auto;scrollbar-gutter:stable;scrollbar-width:thin;scrollbar-color:#b4b4bb transparent;padding:14px 16px 24px;background:#fff}}
@media (min-width:640px){{.wb-sheet{{height:34rem}}}}
.wb-sheet:focus-visible{{outline:2px solid {P['brand']};outline-offset:-2px}}
.wb-sheet::-webkit-scrollbar{{width:10px;height:10px}}
.wb-sheet::-webkit-scrollbar-thumb{{background:#b4b4bb;border-radius:6px;border:2px solid #fff}}
.wb-sheet::-webkit-scrollbar-track{{background:#f4f4f5}}
.wb-tabs{{display:flex;gap:3px;overflow-x:auto;overscroll-behavior-x:contain;padding:0 8px 6px;background:#f0f0f1;border-top:1px solid #d6d6d9;scrollbar-width:thin}}
.wb-tabs label{{flex:none;padding:6px 12px;font-size:12px;font-weight:600;color:{BOARD['ink2']};background:#e6e6e8;border-radius:0 0 6px 6px;cursor:pointer;white-space:nowrap;user-select:none}}
.wb-tabs label:hover{{background:#dcdce0}}
.wb-tabs label.sum{{color:{BOARD['navy']}}}
.wb h3{{margin:0;font-size:17px;color:{BOARD['navy']}}}
.wb h4{{margin:18px 0 6px;font-size:13px;color:{BOARD['navy']}}}
.wb p{{margin:2px 0}}
.xh{{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;justify-content:space-between;border:2px solid {BOARD['navy']};padding:10px 12px;margin-bottom:12px}}
.xh p{{color:{BOARD['sub']};font-size:12px}}
.badge{{font-size:12px;font-weight:700;padding:6px 10px;border-radius:4px}}
.sentence{{color:{BOARD['ink2']}}}
.covers{{color:{BOARD['sub']};font-size:12px}}
.xtiles{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:10px 0}}
@media (min-width:760px){{.xtiles{{grid-template-columns:repeat(3,minmax(0,1fr))}}}}
@media (min-width:1180px){{.xtiles{{grid-template-columns:repeat(6,minmax(0,1fr))}}}}
.xcharts{{display:grid;grid-template-columns:minmax(0,1fr);gap:10px;margin:10px 0}}
@media (min-width:900px){{.xcharts{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
@media (min-width:1300px){{.xcharts{{grid-template-columns:repeat(3,minmax(0,1fr))}}}}
.pic{{display:block;width:100%;height:auto}}
.hv{{position:relative}}
.hv:focus{{outline:none}}
.hv:focus-visible{{outline:2px solid {P['brand']};outline-offset:2px}}
.panel{{display:none;position:absolute;left:0;right:0;top:100%;z-index:6;min-width:min(16rem,calc(100vw - 40px));max-width:calc(100vw - 40px);margin-top:4px;padding:10px 12px;background:#fff;color:{BOARD['ink']};border:1px solid {P['line']};border-radius:8px;box-shadow:0 12px 32px -6px rgb(0 0 0 / .18);font-size:12px;line-height:1.5;text-align:left}}
.hv:hover .panel,.hv:focus-within .panel{{display:block}}
.panel dt{{font-weight:700;color:{BOARD['ink2']};margin-top:6px}}
.panel dt:first-child{{margin-top:0}}
.panel dd{{margin:0}}
table.xt{{border-collapse:separate;border-spacing:0;width:max-content;min-width:100%;font-size:12px;background:#fff}}
.xt th{{position:sticky;top:-14px;z-index:2;background:{BOARD['navy']};color:#fff;text-align:left;font-weight:600;padding:6px 8px;white-space:nowrap;border-right:1px solid rgba(255,255,255,.15)}}
.xt td{{padding:5px 8px;border-bottom:1px solid {P['line']};vertical-align:top;max-width:28rem}}
.xt tbody tr:nth-child(even) td{{background:{BOARD['band_row']}}}
.xt .num{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
.xt .rn{{color:{BOARD['sub']};text-align:right;font-variant-numeric:tabular-nums}}
.xt .dash{{color:{BOARD['sub']}}}
.xt tr.co td{{background:{TONE['brand'][1]};color:{BOARD['navy']};font-weight:700}}
.xt tr.pp td{{color:{BOARD['ink2']};font-style:italic}}
.xt tr.tot td{{background:{BOARD['green_fill']};color:{BOARD['green_text']};font-weight:700;border-bottom:2px solid {BOARD['green']}}}
.xt tr.none td{{color:{BOARD['sub']};font-style:italic}}
.xt .red{{color:{BOARD['red']};font-weight:700}}
.hn{{position:relative;cursor:help;border-bottom:1px dotted rgba(255,255,255,.7)}}
.hn .tip{{display:none;position:absolute;left:0;top:100%;margin-top:6px;z-index:7;width:16rem;max-width:calc(100vw - 40px);white-space:normal;background:#fff;color:{BOARD['ink']};border:1px solid {P['line']};border-radius:6px;padding:6px 8px;font-weight:400;box-shadow:0 8px 20px -6px rgb(0 0 0 / .2)}}
.hn:hover .tip,.hn:focus .tip,.hn:focus-within .tip{{display:block}}
details.about{{margin:10px 0;border:1px solid {P['line']};border-radius:8px;background:#fafafa}}
details.about summary{{cursor:pointer;padding:8px 10px;font-weight:700;color:{BOARD['navy']}}}
details.about dl{{margin:0;padding:0 12px 10px;display:grid;grid-template-columns:minmax(8rem,14rem) minmax(0,1fr);gap:4px 12px}}
details.about dt{{font-weight:700;color:{BOARD['ink2']}}}
details.about dd{{margin:0}}
dl.guide{{display:grid;grid-template-columns:minmax(8rem,14rem) minmax(0,1fr);gap:3px 12px;margin:6px 0 0}}
dl.guide dt{{font-weight:700;color:{BOARD['ink2']}}}
dl.guide dd{{margin:0}}
ul.kp{{margin:0;padding:0;list-style:none}}
ul.kp li{{padding:6px 0;border-bottom:1px solid {P['line']}}}
.mk{{font-weight:700;margin-right:6px}}
.cap{{margin:6px 0;padding:6px 10px;border-radius:6px;background:{BOARD['amber_fill']};color:{BOARD['amber_text']};font-weight:600}}
.notes li{{margin:2px 0}}
.blk{{display:inline-block;letter-spacing:-1px;font-family:monospace}}
"""


# ---------------------------------------------------------------- workbook pieces
def _num_class(col: Column) -> str:
    return ' class="num"' if col.kind in NUMERIC else ""


def _head_cell(label: str, note: str) -> str:
    return (f'<th scope="col"><span class="hn" tabindex="0">{e(label)}'
            f'<span class="tip" role="tooltip">{e(note or label)}</span></span></th>')


def _table(t: Table, *, row_numbers: bool = True, limit: int | None = None) -> str:
    head = ('<th scope="col">#</th>' if row_numbers else "") + "".join(_head_cell(c.label, c.note) for c in t.columns)
    body = []
    rows = t.display or [[("—" if v is None else str(v)) for v in r] for r in t.rows]
    shown = rows if limit is None else rows[:limit]
    for i, row in enumerate(shown):
        cells = [f'<td class="rn">{i + 1:,}</td>'] if row_numbers else []
        for j, col in enumerate(t.columns):
            v = row[j] if j < len(row) else "—"
            cls = []
            if col.kind in NUMERIC:
                cls.append("num")
            if v in ("—", ""):
                cls.append("dash")
                v = "—"
            elif any(w in (col.key + col.label).lower() for w in ("overdue", "failed")) and v not in ("0", "0%"):
                cls.append("red")
            attr = f' class="{" ".join(cls)}"' if cls else ""
            cells.append(f"<td{attr}>{e(v)}</td>")
        body.append(f"<tr>{''.join(cells)}</tr>")
    if not shown:
        span = len(t.columns) + (1 if row_numbers else 0)
        body.append(f'<tr><td colspan="{span}" class="dash">{e(t.note or "Nothing in this period.")}</td></tr>')
    return f'<table class="xt"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def _guides(columns: list[Column], codes) -> str:
    out = ['<h4>Column guide</h4><dl class="guide">']
    out += [f"<dt>{e(c.label)}</dt><dd>{e(c.note or '—')}</dd>" for c in columns]
    out.append("</dl>")
    if codes:
        out.append('<h4>Code guide</h4><dl class="guide">')
        out += [f"<dt>{e(c.code)}</dt><dd>{e(c.meaning)}</dd>" for c in codes]
        out.append("</dl>")
    return "".join(out)


def _about(about, model: ReportModel, formulas: list[str]) -> str:
    rows = [("What it shows", about.what), ("Where the data comes from", about.source), ("One row is", about.one_row),
            ("How it is worked out", about.measured)]
    if formulas:
        rows.append(("With this report's numbers", "\n".join(formulas)))
    rows += [("Period", f"{model.period.label}, {model.period.zone_label}"), ("What “—” means", ABOUT_DASH)]
    items = "".join(f"<dt>{e(k)}</dt><dd>{'<br>'.join(e(x) for x in str(v or '—').splitlines())}</dd>" for k, v in rows)
    return f'<details class="about" open><summary>About this sheet</summary><dl>{items}</dl></details>'


def _figures_table(s: Section, model: ReportModel) -> str:
    if not s.figures:
        return ""
    rows = []
    for i, f in enumerate(s.figures):
        change = f"{f.delta_display} vs {model.previous.label}" if f.delta_display and model.previous else "—"
        rows.append(f'<tr><td class="rn">{i + 1}</td><td>{e(f.label)}</td><td class="num">{e(f.display or "—")}</td>'
                    f'<td>{e(change)}</td><td>{e(f.explain.counts)}</td><td>{e(f.explain.formula or "—")}</td>'
                    f'<td>{e(f.explain.why or "")}</td></tr>')
    head = "".join(_head_cell(a, b) for a, b in (
        ("Figure", "What and of what"), ("Value", "— when unknown, never 0"),
        ("Change", "Against the period before, when there is a fair one"), ("What it counts", "In one line"),
        ("With this report's numbers", "The formula, filled in"), ("Why", "Why a zero is zero, or a figure is —")))
    return (f'<h4>Figures</h4><table class="xt"><thead><tr><th scope="col">#</th>{head}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def _tile_panel(rows: list[tuple[str, str | None]]) -> str:
    items = "".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in rows if v)
    return f'<div class="panel" role="tooltip"><dl>{items}</dl></div>'


def _summary_sheet(model: ReportModel) -> str:
    b = model.board
    badge = ""
    if b.mode == "track":
        verdict = b.badge or "Not counted"
        fill, ink = VERDICT.get(verdict, VERDICT["Not counted"])
        style = f"background:{fill};color:{ink}" if fill else f"color:{ink};border:1px solid {P['line']}"
        badge = f'<span class="badge" style="{style}">Oversight: {e(verdict)}</span>'
    out = [f'<div class="xh"><div><h3>{e(b.title)}</h3><p>{e(b.subtitle)}</p></div>{badge}</div>']
    tiles = []
    for t in sorted(b.tiles, key=lambda t: t.slot):
        panel = _tile_panel([("What it counts", t.explain.counts), ("How it is worked out", t.explain.formula),
                             ("Why", t.explain.why), ("Where it comes from", t.explain.source),
                             ("Compared with", t.line2), ("Period", f"{model.period.label}, as of {model.made_at_display}")])
        tiles.append(f'<div class="hv" tabindex="0">{_img(charts.tile_svg(t), f"{t.label}: {t.display}. {t.line1}. {t.line2}", "pic")}'
                     f'{panel}</div>')
    out.append(f'<div class="xtiles">{"".join(tiles)}</div>')
    out.append('<h4>At a glance — how each number is worked out</h4>')
    glance = Table("glance", "At a glance", [Column("card", "Card", "text", "The tile on this board"),
                                             Column("figure", "Figure", "text", "The tile's figure"),
                                             Column("counts", "What it counts", "text", "In one line"),
                                             Column("formula", "Formula with numbers", "text",
                                                    "Worked out with this report's numbers")],
                   [], [[str(x) for x in (list(r) + ["", "", "", ""])[:4]] for r in b.at_a_glance])
    out.append(_table(glance, row_numbers=False))
    marks = {"dot": "●", "up": "▲", "square": "■"}
    points = "".join(f'<li><span class="mk" style="color:{TONE.get(p.tone, TONE["slate"])[0]}">{marks.get(p.mark, "●")}'
                     f'</span>{e(p.text)}</li>' for p in b.key_points)
    out.append(f'<h4>Key points</h4><ul class="kp">{points or "<li>Nothing to point out in this period.</li>"}</ul>')
    pics = "".join(_img(charts.chart_svg(c), f"{c.title}. {c.subtitle}. " + "; ".join(
        " ".join(str(x) for x in row if x is not None) for row in charts.chart_cells(c)[:8]), "pic")
        for c in sorted(b.charts, key=lambda c: c.slot))
    out.append(f'<div class="xcharts">{pics}</div>')
    if b.mode == "track":
        tiles_by = {t.slot: t for t in b.tiles}
        chase = Table("chase", "Chase first", [
            Column("person", "Team member", "text", "Who to chase"),
            Column("group", b.breakdown.columns[0].label if b.breakdown and b.breakdown.columns else "Group", "text",
                   "Where the overdue items sit"),
            Column("a", tiles_by[2].label if 2 in tiles_by else "Track A overdue", "count", "Overdue count"),
            Column("b", tiles_by[4].label if 4 in tiles_by else "Track B overdue", "count", "Overdue count"),
            Column("what", "What to chase", "text", "In words")], [],
            [[("—" if v is None else (f"{v:,}" if isinstance(v, int) else str(v))) for v in (list(r) + [None] * 5)[:5]]
             for r in b.chase_first[:10]], note="No one to chase: nothing is overdue.")
        out.append("<h4>Chase first</h4>" + _table(chase, row_numbers=False))
        orows = []
        for o in b.oversight:
            fill, ink = VERDICT.get(o.result, VERDICT["Not counted"])
            style = f' style="background:{fill};color:{ink};font-weight:700"' if fill else ""
            share = "overdue" in o.check.lower()
            bands = ("10% or more", "Under 10%", "None") if share else ("Under 78%", "78% to 87%", "88% or more")
            orows.append(f"<tr><td>{e(o.check)}</td><td{style}>{e(o.value)}</td>"
                         + "".join(f"<td>{e(x)}</td>" for x in bands) + f"<td{style}>{e(o.result)}</td></tr>")
        worst = b.oversight_worst or "Not counted"
        fill, ink = VERDICT.get(worst, VERDICT["Not counted"])
        wstyle = f' style="background:{fill};color:{ink};font-weight:700"' if fill else ""
        orows.append(f'<tr><td colspan="5"><b>Oversight — the worst of the {len(b.oversight)}</b></td>'
                     f'<td{wstyle}>{e(worst)}</td></tr>')
        head = "".join(_head_cell(a, n) for a, n in (
            ("Check", "What is checked"), (f"This {model.scope_word}", "This report's value"),
            ("Needs attention", "Red band"), ("Watch", "Amber band"), ("On track", "Green band"),
            ("Result", "Where the value falls")))
        out.append(f'<h4>Oversight</h4><table class="xt"><thead><tr>{head}</tr></thead><tbody>{"".join(orows)}</tbody></table>')
    for t in b.measure_tables:
        out.append(f"<h4>{e(t.title)}</h4>" + _table(t, row_numbers=False))
    if b.breakdown is not None:
        out.append(f"<h4>{e(b.breakdown.title)}</h4>" + _table(b.breakdown))
    about = "".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in ((list(r) + ['', ''])[:2] for r in b.about))
    out.append(f'<h4>About this report</h4><dl class="guide">{about}</dl>')
    notes = [(str(k), str(v)) for k, v in ((list(r) + ["", ""])[:2] for r in b.notes)]
    notes += [(f"Tile {t.slot} · {t.label}", f"{t.display} — {t.explain.formula or t.explain.why or t.explain.counts or '—'}")
              for t in sorted(b.tiles, key=lambda t: t.slot)]
    notes += [(f"Code {c.code} ({s.label})", c.meaning) for s in model.sections for c in (s.table.codes if s.table else [])]
    notes += [("What “—” means", ABOUT_DASH)] + [("Note", n) for n in model.notes]
    out.append('<h4>Notes</h4><dl class="guide">' + "".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in notes) + "</dl>")
    return "".join(out)


def _section_sheet(s: Section, model: ReportModel) -> str:
    sentence = s.empty_line if s.empty and s.empty_line else (s.summary or s.line)
    formulas = [f.explain.formula for f in s.figures if f.explain.formula]
    out = [f"<h3>{e(s.label)}</h3>", f'<p class="sentence">{e(sentence)}</p>', f'<p class="covers">{e(model.covers.line)}</p>',
           _about(s.about, model, formulas), _figures_table(s, model)]
    if s.standing and s.standing.parts:
        legend = " · ".join(f"{e(p.label)} {p.count:,}" for p in s.standing.parts)
        out.append(f"<h4>{e(s.standing.label)}</h4><p>{legend}</p>")
    if s.funnel:
        steps = " → ".join(f"{e(st.label)} {st.count:,}" for st in s.funnel)
        out.append(f"<h4>Step by step</h4><p>{steps}</p>")
    if s.table is not None and s.table.columns:
        if s.table.note:
            out.append(f'<p class="covers">{e(s.table.note)}</p>')
        out.append(f"<h4>{e(s.table.title)}</h4>" + _table(s.table) + _guides(s.table.columns, s.table.codes))
    elif s.empty_line:
        out.append(f'<p class="covers">{e(s.empty_line)}</p>')
    if s.notes:
        out.append('<ul class="notes">' + "".join(f"<li>{e(n)}</li>" for n in s.notes) + "</ul>")
    return "".join(out)


def _login_sheet(sh: Sheet, model: ReportModel) -> str:
    lh: LoginHistory = sh.login
    cols = [Column("company", "Company", "text", "The company the person belongs to"),
            Column("person", "Team member", "text", "Full name; Deleted member when the account is gone"),
            Column("role", "Role", "text", "Candihub role"), *lh.columns]
    width = len(cols)
    out = [f"<h3>{e(sh.title)}</h3>",
           f'<p class="sentence">{lh.total_rows:,} logins of {len(lh.groups):,} team members, {e(lh.dates_label)}. '
           f'{e(lh.kinds_label)}.</p>', f'<p class="covers">{e(model.covers.line)}</p>']
    if lh.note:
        out.append(f'<p class="covers">{e(lh.note)}</p>')
    listed = sum(len(g.rows) for g in lh.groups)
    if listed > LOGIN_PAGE_ROWS:
        out.append(f'<p class="cap">The first {LOGIN_PAGE_ROWS:,} are kept here; the file has them all.</p>')
    if lh.capped:
        out.append(f'<p class="cap">The file lists the first {listed:,} logins; the totals count all {lh.total_rows:,}.</p>')
    out.append(_about(sh.about, model, []))
    if lh.summary:
        out.append('<dl class="guide">' + "".join(f"<dt>{e(k)}</dt><dd>{e(f'{v:,}' if isinstance(v, int) else v)}</dd>"
                                                 for k, v in lh.summary) + "</dl>")
    head = "".join(_head_cell(c.label, c.note) for c in cols)
    body, left = [], LOGIN_PAGE_ROWS
    by_company: dict[str, list] = {}
    for g in lh.groups:
        by_company.setdefault(g.company, []).append(g)
    for company in sorted(by_company, key=str.casefold):
        groups = by_company[company]
        n = sum(g.total for g in groups)
        body.append(f'<tr class="co"><td colspan="{width}">{e(company)} · {len(groups):,} team members · {n:,} logins</td></tr>')
        for g in groups:
            for row in g.rows:
                if left <= 0:
                    break
                left -= 1
                vals = [g.company, g.person, g.role] + [("—" if v is None else _when(v, c)) for v, c in zip(row, lh.columns)]
                body.append("<tr>" + "".join(f"<td>{e(v)}</td>" for v in vals) + "</tr>")
            if not g.rows and g.total == 0:
                body.append(f'<tr class="none"><td>{e(g.company)}</td><td>{e(g.person)}</td>'
                            f'<td colspan="{width - 2}">No logins in this period</td></tr>')
                continue
            for product, count in g.per_product:
                body.append(f'<tr class="pp"><td>{e(g.company)}</td><td>{e(g.person)}</td>'
                            f'<td colspan="{width - 2}">{e(product)} — {int(count or 0):,} logins</td></tr>')
            body.append(f'<tr class="tot"><td>{e(g.company)}</td><td>{e(g.person)}</td>'
                        f'<td colspan="{width - 2}">Total — {g.total:,} logins (all products)</td></tr>')
    if not body:
        body.append(f'<tr class="none"><td colspan="{width}">No logins in this period</td></tr>')
    out.append(f'<table class="xt"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>')
    out.append(_guides(cols, []))
    return "".join(out)


def _when(v, col: Column) -> str:
    """A login time as people read it: "Mon 16 Nov 2026, 6:41 PM" (the ISO value carries the report zone)."""
    if col.kind in ("datetime", "date") and isinstance(v, str):
        from datetime import datetime

        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return v
        if col.kind == "date":
            return f"{dt:%a} {dt.day} {dt:%b %Y}"
        return f"{dt:%a} {dt.day} {dt:%b %Y}, {(dt.hour % 12) or 12}:{dt:%M} {'AM' if dt.hour < 12 else 'PM'}"
    return str(v)


def _extra_sheet(sh: Sheet, model: ReportModel) -> str:
    if sh.login is not None:
        return _login_sheet(sh, model)
    out = [f"<h3>{e(sh.title)}</h3>", f'<p class="sentence">{e(sh.about.what)}</p>',
           f'<p class="covers">{e(model.covers.line)}</p>', _about(sh.about, model, [])]
    if sh.table is not None and sh.table.columns:
        if sh.table.note:
            out.append(f'<p class="covers">{e(sh.table.note)}</p>')
        out.append(_table(sh.table) + _guides(sh.table.columns, sh.table.codes))
    else:
        out.append('<p class="covers">Nothing in this period.</p>')
    return "".join(out)


def workbook_fragment(model: ReportModel, *, download_url: str | None = None, uid: str = "wb") -> str:
    """The workbook viewer: file bar, one window per sheet (radio tabs, CSS only), the tab strip underneath."""
    titles = sheet_titles(model)
    bodies = [_summary_sheet(model)] + [_section_sheet(s, model) for s in model.sections] + \
             [_extra_sheet(sh, model) for sh in model.sheets]
    _, xlsx_name = file_names(model)
    dl = (f'<a class="wb-dl" href="{e(download_url)}" rel="nofollow noopener" download>Download the Excel file</a>'
          if download_url else '<span class="wb-count">The file itself comes with the e-mail</span>')
    inputs = "".join(f'<input type="radio" class="tab-input" name="{uid}-tab" id="{uid}-t{i}"{" checked" if i == 0 else ""}>'
                     for i in range(len(titles)))
    sheets = "".join(f'<div class="wb-sheet" data-sheet="{i}" tabindex="0" role="region" aria-label="{e(title)} sheet">'
                     f'{body}</div>' for i, (title, body) in enumerate(zip(titles, bodies)))
    tabs = "".join(f'<label for="{uid}-t{i}"{" class=sum" if i == 0 else ""}>{e(title)}</label>'
                   for i, title in enumerate(titles))
    rules = "".join(
        f'#{uid}-t{i}:checked~.wb-sheets [data-sheet="{i}"]{{display:block}}'
        f'#{uid}-t{i}:checked~.wb-tabs label[for="{uid}-t{i}"]{{background:#fff;color:{BOARD["navy"]};'
        f'box-shadow:inset 0 -3px 0 {BOARD["navy"]};text-decoration:underline;text-underline-offset:3px}}'
        f'#{uid}-t{i}:focus-visible~.wb-tabs label[for="{uid}-t{i}"]{{outline:2px solid {P["brand"]};outline-offset:-2px}}'
        for i in range(len(titles)))
    return (f"<style>{rules}</style>"
            f'<section class="wb" aria-label="The workbook">'
            f'<div class="wb-bar"><span class="wb-logo" aria-hidden="true">X</span><span class="wb-fn">{e(xlsx_name)}</span>'
            f'<span class="wb-count">{len(titles)} sheets</span>{dl}</div>'
            f'{inputs}<div class="wb-sheets">{sheets}</div>'
            f'<div class="wb-tabs" role="radiogroup" aria-label="Sheets">{tabs}</div></section>')


def render_workbook_html(model: ReportModel, *, download_url: str | None = None) -> str:
    """The workbook as a whole HTML document (the builder's preview iframe, ``sandbox=""``)."""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light">'
            f'<meta name="robots" content="noindex, nofollow"><title>{e(model.report_name)} — Excel</title>'
            f'<style>{BASE_CSS}{WB_CSS}body{{background:#fff;padding:8px}}</style></head><body>'
            f'{workbook_fragment(model, download_url=download_url)}</body></html>')


# ---------------------------------------------------------------- the shared page
PAGE_CSS = f"""
.pg{{max-width:72rem;margin:0 auto;padding:0 16px 48px}}
.bar{{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:14px 0;border-bottom:1px solid {P['line']}}}
.mark{{font-weight:600;font-size:17px;color:{P['band']}}}
.mark span{{color:{P['brand']}}}
.chip{{font-size:11.5px;font-weight:600;color:{P['brand']};background:{P['soft']};padding:2px 9px;border-radius:999px}}
.files{{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}}
.files a{{display:inline-block;padding:6px 12px;border:1px solid {P['line']};border-radius:8px;background:#fff;color:{P['ink']};text-decoration:none;font-size:13px;font-weight:600}}
.files a:hover{{border-color:{P['brand']}}}
h1{{margin:22px 0 4px;font-size:24px;line-height:1.25;color:{P['band']}}}
.meta,.cov{{margin:2px 0;color:{P['mut']};font-size:13px}}
.key{{margin:14px 0;padding:10px 12px;border-left:3px solid {P['brand']};background:{P['soft']};font-size:13px}}
.note{{margin:12px 0;padding:10px 12px;border-left:3px solid {P['brand']};background:#fff;font-size:13px}}
h2{{margin:26px 0 10px;font-size:13px;font-weight:700;letter-spacing:1.4px;text-transform:uppercase;color:{P['mut']}}}
.parts{{display:grid;grid-template-columns:minmax(0,1fr);gap:10px}}
@media (min-width:640px){{.parts{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
@media (min-width:1000px){{.parts{{grid-template-columns:repeat(4,minmax(0,1fr))}}}}
.part{{background:#fff;border-top:3px solid {P['brand']};border-radius:0 0 8px 8px;padding:12px;box-shadow:0 0 0 1px rgb(0 0 0 / .06)}}
.part .fig{{font-size:26px;font-weight:600;line-height:1.1;color:{P['band']}}}
.part .lbl{{margin-top:5px;font-size:10px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:{P['mut']}}}
.part .mean{{margin-top:3px;font-size:12px;color:{P['mut']}}}
.part .say{{margin-top:8px;font-size:13px}}
.part .chg{{margin-top:3px;font-size:12px}}
.stand{{display:flex;height:12px;border-radius:3px;overflow:hidden;background:{P['line']}}}
.legend{{margin:7px 0 0;color:{P['mut']};font-size:12px}}
.legend i{{display:inline-block;width:9px;height:9px;margin:0 4px 0 10px;vertical-align:-1px}}
.foot{{margin-top:28px;padding-top:14px;border-top:1px solid {P['line']};color:{P['sub']};font-size:12px;text-align:center}}
.foot p{{margin:4px 0}}
.dead{{max-width:34rem;margin:12vh auto 0;background:#fff;border-radius:12px;padding:28px;box-shadow:0 0 0 1px rgb(0 0 0 / .06)}}
.dead h1{{margin-top:0}}
.btn{{display:inline-block;margin-top:14px;padding:10px 18px;border-radius:8px;background:{P['brand']};color:#fff;text-decoration:none;font-weight:600;border:0;font:600 14px/1 {SANS};cursor:pointer}}
"""


def _document(title: str, body: str, extra_css: str = "") -> str:
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">'
            f'<meta name="color-scheme" content="light"><title>{e(title)}</title>'
            f'<style>{BASE_CSS}{PAGE_CSS}{extra_css}</style></head><body>{body}</body></html>')


def _wordmark() -> str:
    return f'<span class="mark">{e(WORDMARK[0])}<span>{e(WORDMARK[1])}</span></span>'


def _part_tile(s: Section, model: ReportModel) -> str:
    f = s.figures[0] if s.figures else None
    sentence = s.empty_line if s.empty and s.empty_line else s.summary
    figure = f.display if f else "—"
    change = ""
    if f and f.delta_display and model.previous is not None:
        change = f'<div class="chg">{e(f.delta_display)} vs {e(model.previous.label)}</div>'
    panel = _tile_panel([
        ("What it is", (f.explain.counts if f else s.line) or s.line), ("Why it matters", s.line),
        ("Where the data comes from", (f.explain.source if f else "") or s.about.source),
        ("How it is worked out", s.about.measured), ("With this report's numbers", f.explain.formula if f else None),
        ("Why it reads this way", f.explain.why if f else None),
        ("Compared with", f"{model.previous.label}, the period before" if model.previous else "No period before to compare with"),
        ("Period", f"{model.period.label}, as of {model.made_at_display}")])
    return (f'<div class="part hv" tabindex="0"><div class="fig">{e(figure)}</div><div class="lbl">{e(f.label if f else s.label)}</div>'
            f'<div class="mean">{e(f.explain.counts if f else s.line)}</div>{change}<div class="say">{e(sentence)}</div>{panel}</div>')


def _standing_page(model: ReportModel) -> str:
    for s in model.sections:
        parts = [p for p in (s.standing.parts if s.standing else []) if p.count > 0]
        if len(parts) >= 2:
            total = sum(p.count for p in parts)
            colour = {"ok": P["ok"], "warn": P["warn"], "alert": P["alert"], "brand": P["brand"]}
            bar = "".join(f'<i style="display:block;width:{100 * p.count / total:.3f}%;background:{colour.get(p.tone, P["grey"])}"></i>'
                          for p in parts)
            legend = "".join(f'<span><i style="background:{colour.get(p.tone, P["grey"])}"></i>{e(p.label)} {p.count:,}</span> '
                             for p in parts)
            return (f'<h2>{e(s.standing.label)}</h2><div class="stand" role="img" aria-label="'
                    f'{e(", ".join(f"{p.label} {p.count:,}" for p in parts))}">{bar}</div><p class="legend">{legend}</p>')
    return ""


def render_page(model: ReportModel | None, *, face: Face, recipient: str | None, sent_at_display: str | None,
                expires_on_display: str | None, owner_name: str | None, links: PageLinks | None,
                schedule: ScheduleDef | None = None) -> str:
    """The shared report page. A forged, unknown or deleted link gets the expired face from the caller; the dead faces
    never print a figure or a download, whatever model is passed."""
    who = owner_name or "the person who sent it to you"
    sign_in = links.sign_in if links else "/"
    if face != "live" or model is None:
        if face == "stopped":
            title, lines = "This link was stopped.", [
                "You asked to stop getting this report, or you were taken off it, so its link no longer opens.",
                f"Ask {who} if you would like to be added back."]
        else:
            title, lines = "This link has expired.", [
                f"Report links work for {LINK_WINDOW_DAYS} days"
                + (f"; this one was sent on {sent_at_display}." if sent_at_display else "."),
                f"Ask {who} if you need this report again. The next report will carry a fresh link."]
        body = (f'<div class="pg"><div class="bar">{_wordmark()}</div><div class="dead"><h1>{e(title)}</h1>'
                + "".join(f"<p>{e(x)}</p>" for x in lines)
                + f'<p>Have an account? <a href="{e(sign_in)}" rel="nofollow">Sign in to {PRODUCT}</a></p></div></div>')
        return _document(f"{title} · {PRODUCT}", body)

    m = model
    files = []
    pdf_name, xlsx_name = file_names(m)
    if links and links.pdf and m.formats.pdf:
        files.append(f'<a href="{e(links.pdf)}" rel="nofollow noopener" download="{e(pdf_name)}">PDF</a>')
    if links and links.xlsx and m.formats.xlsx:
        files.append(f'<a href="{e(links.xlsx)}" rel="nofollow noopener" download="{e(xlsx_name)}">Excel</a>')
    shared = mask_address(recipient)
    meta = [f"{m.period.label}, {m.period.zone_label}"]
    if sent_at_display:
        meta.append(f"Sent {sent_at_display}")
    if shared:
        meta.append(f"Shared with {shared}")
    out = [f'<div class="pg"><header class="bar">{_wordmark()}<span class="chip">Scheduled report</span>'
           f'<span class="files">{"".join(files)}</span></header><main>',
           f"<h1>{e(m.report_name)}</h1>", f'<p class="meta">{e(" · ".join(meta))}</p>',
           f'<p class="cov">{e(m.covers.line)}</p>']
    for x in m.covers.left_out:
        out.append(f'<p class="cov">Left out: {e(x)}</p>')
    out.append(f'<p class="key">This link is the key: anyone who has it can read this report without signing in. '
               f'It stops working on {e(expires_on_display or "the day its window closes")}.</p>')
    if m.note.strip():
        owner = (m.owner_name or "An admin").split()[0] if m.owner_name != "An admin" else "An admin"
        out.append(f'<div class="note"><b>From {e(owner)}:</b> ' + "<br>".join(e(x) for x in m.note.strip().splitlines()) + "</div>")
    if m.sections:
        out.append(f'<h2>The parts · {e(covers_words(m))}</h2><div class="parts">'
                   + "".join(_part_tile(s, m) for s in m.sections) + "</div>")
    out.append(_standing_page(m))
    if m.formats.xlsx or m.sheets:
        out.append("<h2>The workbook</h2>" + workbook_fragment(m, download_url=links.xlsx if links else None))
    why = (f"You get this because {m.owner_name or 'An admin'} added you to “{m.report_name}” · "
           f"{schedule_line(m, schedule)}.")
    stop = f' <a href="{e(links.stop)}" rel="nofollow">Stop these emails</a>' if links and links.stop else ""
    out.append(f'</main><footer class="foot"><p>{e(why)}{stop}</p>'
               f'<p>Have an account? <a href="{e(sign_in)}" rel="nofollow">Open {PRODUCT}</a></p>'
               f'<p>{e(PRODUCT)} · {e(TAGLINE)}</p></footer></div>')
    return _document(f"{m.report_name} — {m.period.label}", "".join(out), WB_CSS)


def render_stop_page(*, state: Literal["confirm", "stopped", "invalid"], report_name: str | None,
                     action_url: str | None) -> str:
    """The stop link's page: says which report before anything happens, a plain form POST, then confirms (part 20)."""
    name = f"“{report_name}”" if report_name else "this report"
    if state == "confirm":
        title = f"Stop getting {name}?"
        body = (f"<p>You will no longer get {e(name)} by e-mail. Other e-mails from {PRODUCT} do not change.</p>"
                f'<form method="post" action="{e(action_url or "")}"><button class="btn" type="submit">Stop these emails</button></form>')
    elif state == "stopped":
        title = "Done: you will not get this report any more."
        body = (f"<p>{e(name[0].upper() + name[1:] if not report_name else name)} will no longer be sent to you. "
                f"Its links no longer open. Ask the person who set it up if you want it back.</p>")
    else:
        title = "This link does not work."
        body = "<p>It may have been copied incompletely, or it is not a stop link. Ask the person who sent you the report.</p>"
    page = (f'<div class="pg"><div class="bar">{_wordmark()}</div><div class="dead"><h1>{e(title)}</h1>{body}'
            f'</div></div>')
    return _document(f"{title} · {PRODUCT}", page)
