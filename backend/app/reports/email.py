# featureos:scheduled-reports-module@1.0.10
"""The report e-mail: the one fixed template of the specification, in Candihub's fourteen colours (parts 27,
100-112, 153, 160).

Thirteen blocks, in this order, nothing added between them: band · title · greeting · note · figure groups ·
standing bar · funnel · facts · files line · button · no-sign-in line · why line · footer. A block that does not
apply is absent, never empty. Table layout and inline styles throughout; the one ``<style>`` block carries only the
light lock and the phone rule (≤520 px). A plain-text twin carries the same blocks in the same order.

Each block is preceded by an HTML comment ``<!-- block:<name> -->`` so a test can check the order; clients that strip
comments lose nothing.

Privacy: only the model's own fields are printed — counts and their explanations, rows per job, company or staff
account. The recipient's first name is the only personal word, and it is their own.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import datetime

from app.reports.model import ReportModel, ScheduleDef, Section, StandingPart
from app.reports.palette import DISPLAY, PALETTE as P, SANS, TAGLINE, WORDMARK
from app.reports.subject import file_names
from app.reports.words import join_words, schedule_words

BLOCKS: tuple[str, ...] = ("band", "title", "greeting", "note", "figures", "standing", "funnel", "facts", "files",
                           "button", "nosignin", "why", "footer")
TEST_BAND = "TEST — ONLY YOU GOT THIS"
OPEN_REPORT = "Open this report"
NO_SIGN_IN = "Opens without signing in."
TILES_PER_ROW = 4
STANDING_TONE = {"ok": "ok", "warn": "warn", "grey": "grey", "alert": "alert", "brand": "brand", "slate": "grey"}


@dataclass(frozen=True)
class EmailLinks:
    page: str                    # the shared report page for this recipient (part 89)
    pdf: str | None              # file links, used when the files are not attached (TO DOWNLOAD)
    xlsx: str | None
    stop: str                    # the stop link (part 20)
    app: str                     # Candihub's front door: the quiet second way in, and a test's button (part 97)


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    html: str
    text: str


def e(text: object) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def _first_name(name: str | None) -> str:
    words = (name or "").strip().split()
    return words[0] if words else "there"


def _lower_first(text: str) -> str:
    """"Read by AI" → "read by AI"; an acronym ("CVs", "AI") keeps its case."""
    if len(text) > 1 and text[0].isupper() and text[1].islower():
        return text[0].lower() + text[1:]
    return text


def covers_words(model: ReportModel) -> str:
    """What the report covers, for the greeting: "All companies", one company, or "Acme, Beta and Gamma"."""
    names = [c.name for c in model.covers.companies]
    if model.mode == "companies" and names:
        if len(names) > 3:
            return f"{', '.join(names[:3])} and {len(names) - 3} more"
        return join_words(names)
    if model.single_company:
        return model.single_company
    if not names and "platform" in model.workspace.lower():
        return "All companies"
    return model.workspace


def schedule_line(model: ReportModel, schedule: ScheduleDef | None) -> str:
    """The schedule in words: the model's frozen line when it has one, else the definition's, else the cadence."""
    frozen = getattr(model, "schedule_line", None)
    if isinstance(frozen, str) and frozen:
        return frozen
    if schedule is not None:
        return schedule_words(schedule)
    return f"{model.cadence_word} report"


def _compares(model: ReportModel) -> str:
    return f"vs {model.previous.label}" if model.previous is not None else ""


def _delta_colour(delta: str) -> str:
    d = delta.strip().lower()
    if d.startswith("↑") or d.startswith("+"):
        return P["ok"]
    if d.startswith("↓") or d.startswith("-") or d.startswith("−"):
        return P["alert"]
    return P["sub"]


def _first_formula(s: Section) -> str:
    for f in s.figures:
        if f.explain.formula:
            return f.explain.formula.splitlines()[0]
    for f in s.figures:
        if f.explain.counts:
            return f"Counted directly: {_lower_first(f.explain.counts)}."
    return ""


def _standing(model: ReportModel) -> tuple[str, list[StandingPart]] | None:
    """The first standing whose total genuinely divides: at least two slices above zero (part 106)."""
    for s in model.sections:
        if s.standing and len([p for p in s.standing.parts if p.count > 0]) >= 2:
            return s.standing.label, [p for p in s.standing.parts if p.count > 0]
    return None


def _funnel(model: ReportModel):
    """The first funnel whose first step is above zero, with at least two steps (part 107)."""
    for s in model.sections:
        if s.funnel and len(s.funnel) >= 2 and s.funnel[0].count > 0:
            return s.funnel
    return None


def _drop(steps) -> str | None:
    best, at = 0, -1
    for i in range(1, len(steps)):
        fall = steps[i - 1].count - steps[i].count
        if fall > best:
            best, at = fall, i
    if at < 0:
        return None
    return (f"Biggest drop: {best:,} {_lower_first(steps[at - 1].label)} but not "
            f"{_lower_first(steps[at].label)}.")


def _groups(model: ReportModel) -> list[tuple[str, list[tuple[str, str, str, str]]]]:
    """Figure groups in the editor's order: (caption, [(figure, label, meaning, change)])."""
    out: list[tuple[str, list[tuple[str, str, str, str]]]] = []
    index: dict[str, int] = {}
    compares = _compares(model)
    for s in model.sections:
        tiles = []
        for f in s.figures:
            change = ""
            if f.delta_display and model.previous is not None:
                change = f"{f.delta_display} {compares}".strip()
            tiles.append((f.display or "—", f.label, f.explain.counts or "", change))
        if not tiles:
            continue
        if s.group not in index:
            index[s.group] = len(out)
            out.append((s.group, []))
        out[index[s.group]][1].extend(tiles)
    sheet_tiles = []
    for sh in model.sheets:
        if sh.login is not None:
            dates = sh.login.dates_label.split(": ", 1)[-1]
            sheet_tiles.append((f"{sh.login.total_rows:,}", "Logins", f"Logins in {sh.title} ({dates})", ""))
        elif sh.table is not None:
            sheet_tiles.append((f"{sh.table.total_rows:,}", sh.title, f"Rows in the {sh.title} sheet of the Excel file", ""))
    if sheet_tiles:
        out.append(("Excel breakdowns", sheet_tiles))
    return out


# ---------------------------------------------------------------- HTML pieces
def _caption(text: str) -> str:
    rule = (f'<td width="40%" valign="middle" style="width:40%"><div style="height:1px;line-height:1px;font-size:1px;'
            f'background:{P["line"]}">&nbsp;</div></td>')
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:18px 0 8px">'
            f'<tr>{rule}<td align="center" style="padding:0 10px;white-space:nowrap;font:700 10.5px/1.2 {SANS};'
            f'letter-spacing:1.6px;text-transform:uppercase;color:{P["mut"]}">{e(text)}</td>{rule}</tr></table>')


def _tile(figure: str, label: str, meaning: str, change: str) -> str:
    change_html = ""
    if change:
        change_html = (f'<div style="margin-top:3px;font:11px/1.4 {SANS};color:{_delta_colour(change)}">'
                       f'{e(change)}</div>')
    return (f'<td class="rm-tile" valign="top" height="96" style="height:96px;background:{P["soft"]};'
            f'border-top:3px solid {P["brand"]};padding:10px 6px;text-align:center;vertical-align:top">'
            f'<div class="rm-fig" style="font:600 26px/1.1 {DISPLAY};color:{P["band"]}">{e(figure)}</div>'
            f'<div style="margin-top:5px;font:700 9.5px/1.3 {SANS};letter-spacing:1px;text-transform:uppercase;'
            f'color:{P["mut"]}">{e(label)}</div>'
            f'<div style="margin-top:3px;font:11px/1.4 {SANS};color:{P["mut"]}">{e(meaning)}</div>'
            f'{change_html}</td>')


def _tiles(tiles: list[tuple[str, str, str, str]]) -> str:
    rows = []
    for i in range(0, len(tiles), TILES_PER_ROW):
        chunk = tiles[i:i + TILES_PER_ROW]
        cells = []
        for j, t in enumerate(chunk):
            if j:
                cells.append('<td width="4" style="width:4px;font-size:0;line-height:0">&nbsp;</td>')
            cells.append(_tile(*t).replace('<td class="rm-tile"', f'<td class="rm-tile" width="{100 // len(chunk)}%"', 1))
        gap = "margin-top:8px;" if i else ""
        rows.append(f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                    f'style="{gap}table-layout:fixed"><tr>{"".join(cells)}</tr></table>')
    return "".join(rows)


def _swatch(tone: str) -> str:
    return P.get(STANDING_TONE.get(tone, "grey"), P["grey"])


def _standing_html(label: str, parts: list[StandingPart]) -> str:
    total = sum(p.count for p in parts) or 1
    cells = "".join(f'<td width="{100 * p.count / total:.4f}%" height="12" style="height:12px;font-size:0;line-height:0;'
                    f'background:{_swatch(p.tone)}">&nbsp;</td>' for p in parts)
    legend = " ".join(f'<span style="white-space:nowrap"><span style="display:inline-block;width:9px;height:9px;'
                      f'margin:0 4px 0 10px;vertical-align:-1px;background:{_swatch(p.tone)}"></span>'
                      f'{e(p.label)} {p.count:,}</span>' for p in parts)
    return (_caption(label)
            + f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="table-layout:fixed">'
              f'<tr>{cells}</tr></table>'
            + f'<p style="margin:7px 0 0;text-align:center;font:11px/1.8 {SANS};color:{P["mut"]}">{legend}</p>')


def _funnel_html(steps) -> str:
    first = steps[0].count or 1
    rows = []
    for i, s in enumerate(steps):
        colour = P["band"] if i < len(steps) - 1 else P["brand"]
        width = max(0.0, min(100.0, 100 * s.count / first))
        bar = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="table-layout:fixed">'
               f'<tr><td height="11" style="height:11px;background:{P["line"]};font-size:0;line-height:0">'
               f'<div style="width:{width:.2f}%;height:11px;background:{colour};font-size:0;line-height:0">&nbsp;</div>'
               f'</td></tr></table>')
        rows.append(f'<tr><td style="padding:4px 0;font:12.5px/1.4 {SANS};color:{P["ink"]}">{e(s.label)}</td>'
                    f'<td width="52%" style="width:52%;padding:4px 10px">{bar}</td>'
                    f'<td align="right" style="padding:4px 0;font:12.5px/1.4 {SANS};color:{P["mut"]};white-space:nowrap">'
                    f'<b style="color:{P["band"]}">{s.count:,}</b></td></tr>')
    first_label, last_label = steps[0].label, steps[-1].label
    out = (_caption(f"From {_lower_first(first_label)} to {_lower_first(last_label)}")
           + f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(rows)}</table>')
    drop = _drop(steps)
    if drop:
        out += (f'<p style="margin:6px 0 0;text-align:center;font:700 11.5px/1.5 {SANS};color:{P["alert"]}">'
                f'{e(drop)}</p>')
    return out


def _fact_row(label: str, value_html: str, how: str, last: bool) -> str:
    bottom = f"border-bottom:1px solid {P['line']};" if last else ""
    td = f"border-top:1px solid {P['line']};{bottom}padding:10px;vertical-align:top;"
    return (f'<tr><th align="left" width="36%" style="{td}width:36%;padding-left:0;text-align:left;'
            f'font:700 10px/1.5 {SANS};letter-spacing:1px;text-transform:uppercase;color:{P["mut"]}">{e(label)}</th>'
            f'<td width="32%" style="{td}width:32%;font:12.5px/1.55 {SANS};color:{P["ink"]};word-break:break-word">'
            f'{value_html}</td>'
            f'<td class="rm-how" width="32%" style="{td}width:32%;padding-right:0;font:11px/1.5 {SANS};'
            f'color:{P["mut"]};word-break:break-word">{e(how)}</td></tr>')


def _files(model: ReportModel) -> list[tuple[str, str]]:
    pdf, xlsx = file_names(model)
    out = []
    if model.formats.pdf:
        out.append(("pdf", pdf))
    if model.formats.xlsx:
        out.append(("xlsx", xlsx))
    return out


def _files_line(model: ReportModel) -> str:
    parts = []
    if model.formats.pdf:
        parts.append("The PDF opens on a one-page summary, then every part in full.")
    if model.formats.xlsx:
        parts.append("The Excel file opens on its Summary board, then one sheet per part and breakdown.")
    return " ".join(parts)


def _covers_value(model: ReportModel) -> str:
    lines = [model.covers.line] + [f"Left out: {x}" for x in model.covers.left_out]
    return "<br>".join(e(x) for x in lines)


def _sent_line(model: ReportModel) -> str:
    return f"Sent: {model.made_at_display} ({model.period.zone})"


def _year(model: ReportModel) -> str:
    try:
        return str(datetime.fromisoformat(model.made_at.replace("Z", "+00:00")).year)
    except ValueError:
        return model.made_at[:4]


def _why(model: ReportModel, schedule: str, test: bool) -> str:
    if test:
        return f"You get this because you sent yourself a test of “{model.report_name}” · {schedule}."
    return f"You get this because {model.owner_name or 'An admin'} added you to “{model.report_name}” · {schedule}."


def _link(href: str | None, words: str) -> str:
    if not href:
        return f'<span style="color:{P["brand"]};text-decoration:underline">{e(words)}</span>'
    return f'<a href="{e(href)}" style="color:{P["brand"]};text-decoration:underline">{e(words)}</a>'


def render_email(model: ReportModel, *, subject: str, recipient_name: str | None, links: EmailLinks | None,
                 attached: bool, test: bool, schedule: ScheduleDef | None = None) -> RenderedEmail:
    """The e-mail as HTML and plain text. ``links`` is None for the builder's preview; a test has no page link and its
    button goes to Candihub (part 97). ``schedule`` words the why line when the model carries none."""
    sched = schedule_line(model, schedule)
    files = _files(model)
    hi = f"Hi {_first_name(recipient_name)} · {covers_words(model)}, {model.period.label}."
    groups = _groups(model)
    standing = _standing(model)
    funnel = _funnel(model)
    files_line = _files_line(model) if files else ""
    why = _why(model, sched, test)
    owner_first = _first_name(model.owner_name) if model.owner_name and model.owner_name != "An admin" else "An admin"

    # ------------------------------------------------------------ HTML
    h: list[str] = []
    band_right = (f'<td align="right" style="font:700 10.5px/1 {SANS};letter-spacing:1px;color:#ffffff">{e(TEST_BAND)}</td>'
                  if test else "")
    h.append("<!-- block:band -->")
    h.append(f'<tr><td style="background:{P["band"]};padding:16px 24px;border-radius:8px 8px 0 0">'
             f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
             f'<td style="font:600 16px/1 {DISPLAY};color:#ffffff">{e(WORDMARK[0])}'
             f'<span style="color:{P["brandOnDark"]}">{e(WORDMARK[1])}</span></td>{band_right}</tr></table></td></tr>')
    h.append(f'<tr><td class="rm-body" style="background:{P["card"]};padding:26px 28px 22px;border-radius:0 0 8px 8px">')
    h.append("<!-- block:title -->")
    h.append(f'<h1 style="margin:0;text-align:center;font:600 23px/1.25 {DISPLAY};color:{P["band"]}">'
             f'{e(model.report_name)}</h1>')
    h.append("<!-- block:greeting -->")
    h.append(f'<p style="margin:6px 0 0;text-align:center;font:12.5px/1.5 {SANS};color:{P["mut"]}">{e(hi)}</p>')
    if model.note.strip():
        h.append("<!-- block:note -->")
        body = "<br>".join(e(line) for line in model.note.strip().splitlines())
        h.append(f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:16px">'
                 f'<tr><td style="background:{P["soft"]};border-left:3px solid {P["brand"]};padding:10px 12px;'
                 f'font:12.5px/1.55 {SANS};color:{P["ink"]}"><b>From {e(owner_first)}:</b> {body}</td></tr></table>')
    if groups:
        h.append("<!-- block:figures -->")
        for caption, tiles in groups:
            h.append(_caption(caption))
            h.append(_tiles(tiles))
    if standing:
        h.append("<!-- block:standing -->")
        h.append(_standing_html(*standing))
    if funnel:
        h.append("<!-- block:funnel -->")
        h.append(_funnel_html(funnel))
    h.append("<!-- block:facts -->")
    rows = [("Covers", _covers_value(model), ""),
            ("Period", e(f"{model.period.label}, {model.period.zone_label}"), "")]
    for s in model.sections:
        sentence = s.empty_line if s.empty and s.empty_line else s.summary
        rows.append((s.label, e(sentence), _first_formula(s)))
    if files:
        if attached or links is None:
            rows.append(("Attached", "<br>".join(e(name) for _, name in files), ""))
        else:
            got = []
            for kind, name in files:
                href = links.pdf if kind == "pdf" else links.xlsx
                got.append(_link(href, name))
            rows.append(("To download", "<br>".join(got), "The files were too big to attach, so they are links."))
    h.append('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
             'style="margin-top:20px;border-collapse:collapse;table-layout:fixed">'
             + "".join(_fact_row(lbl, val, how, i == len(rows) - 1) for i, (lbl, val, how) in enumerate(rows))
             + "</table>")
    if files_line:
        h.append("<!-- block:files -->")
        h.append(f'<p style="margin:18px 6px 0;text-align:center;font:12px/1.6 {SANS};color:{P["mut"]}">'
                 f'{e(files_line)}</p>')
    h.append("<!-- block:button -->")
    if test:
        button, href = f"Open reports in {model.product}", (links.app if links else None)
    else:
        button, href = OPEN_REPORT, (links.page if links else None)
    href_attr = f' href="{e(href)}"' if href else ""
    h.append(f'<table role="presentation" align="center" cellpadding="0" cellspacing="0" style="margin:16px auto 0">'
             f'<tr><td align="center" style="background:{P["brand"]};border-radius:8px">'
             f'<a{href_attr} style="display:inline-block;padding:12px 24px;font:600 13px/1 {SANS};color:#ffffff;'
             f'text-decoration:none;border-radius:8px">{e(button)}</a></td></tr></table>')
    if not test:
        h.append("<!-- block:nosignin -->")
        h.append(f'<p style="margin:10px 0 0;text-align:center;font:11.5px/1.6 {SANS};color:{P["sub"]}">'
                 f'{e(NO_SIGN_IN)} {_link(links.app if links else None, f"Have an account? Open {model.product}")}</p>')
    h.append("<!-- block:why -->")
    stop = "" if test else " " + _link(links.stop if links else None, "Stop these emails")
    h.append(f'<p style="margin:16px 0 0;text-align:center;font:11px/1.6 {SANS};color:{P["sub"]}">{e(why)}{stop}</p>')
    h.append("</td></tr>")
    h.append("<!-- block:footer -->")
    h.append(f'<tr><td style="padding:16px 10px 4px;text-align:center;font:10.5px/1.7 {SANS};color:{P["sub"]}">'
             f'<b style="color:{P["mut"]}">{e(model.product)}</b> · {e(TAGLINE)}<br>'
             f'© {_year(model)} {e(model.product)}. All rights reserved.<br>{e(_sent_line(model))}</td></tr>')

    style = ("<style>:root{color-scheme:light;supported-color-schemes:light}"
             "@media only screen and (max-width:520px){.rm-body{padding:18px 14px !important}"
             ".rm-fig{font-size:21px !important;line-height:1.1 !important}"
             ".rm-how{display:block !important;width:auto !important;border-top:0 !important;padding:0 0 10px 0 !important}}"
             "</style>")
    doc = (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">'
           f'<title>{e(subject)}</title>{style}</head>'
           f'<body style="margin:0;padding:0;background:{P["ground"]};color:{P["ink"]};font-family:{SANS}">'
           f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{P["ground"]}" '
           f'style="background:{P["ground"]}"><tr><td align="center" style="padding:24px 10px">'
           f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%">'
           + "\n".join(h)
           + "</table></td></tr></table></body></html>")

    # ------------------------------------------------------------ plain text, the same blocks in the same order
    t: list[str] = []
    t.append(f"{model.product.upper()}" + (f"   {TEST_BAND}" if test else ""))
    t.append("")
    t.append(model.report_name)
    t.append(hi)
    if model.note.strip():
        t.append("")
        t.append(f"From {owner_first}: " + " ".join(model.note.strip().splitlines()))
    for caption, tiles in groups:
        t.append("")
        t.append(f"— {caption.upper()} —")
        for figure, tile_label, meaning, change in tiles:
            t.append(f"{tile_label}: {figure}" + (f" — {meaning}" if meaning else "") + (f" ({change})" if change else ""))
    if standing:
        t.append("")
        t.append(f"— {standing[0].upper()} —")
        t.append(" · ".join(f"{p.label} {p.count:,}" for p in standing[1]))
    if funnel:
        t.append("")
        t.append(f"— FROM {funnel[0].label.upper()} TO {funnel[-1].label.upper()} —")
        for s in funnel:
            t.append(f"{s.label}: {s.count:,}")
        drop = _drop(funnel)
        if drop:
            t.append(drop)
    t.append("")
    t.append(f"COVERS: {model.covers.line}")
    for x in model.covers.left_out:
        t.append(f"  Left out: {x}")
    t.append(f"PERIOD: {model.period.label}, {model.period.zone_label}")
    for s in model.sections:
        sentence = s.empty_line if s.empty and s.empty_line else s.summary
        t.append(f"{s.label.upper()}: {sentence}")
        how = _first_formula(s)
        if how:
            t.append(f"  How it is worked out: {how}")
    if files:
        if attached or links is None:
            t.append("ATTACHED: " + ", ".join(name for _, name in files))
        else:
            t.append("TO DOWNLOAD: " + ", ".join(
                f"{name} <{(links.pdf if kind == 'pdf' else links.xlsx) or ''}>" for kind, name in files))
    if files_line:
        t.append("")
        t.append(files_line)
    t.append("")
    t.append(f"{button}: {href or '(link in the sent e-mail)'}")
    if not test:
        t.append(f"{NO_SIGN_IN} Have an account? Open {model.product}: {(links.app if links else '') or ''}".rstrip(": "))
    t.append("")
    t.append(why)
    if not test:
        t.append(f"Stop these emails: {(links.stop if links else '') or '(link in the sent e-mail)'}")
    t.append("")
    t.append("--")
    t.append(f"{model.product} · {TAGLINE}")
    t.append(f"© {_year(model)} {model.product}. All rights reserved.")
    t.append(_sent_line(model))
    return RenderedEmail(subject=subject, html=doc, text="\n".join(t) + "\n")
