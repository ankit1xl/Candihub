# featureos:scheduled-reports-module@1.0.10
"""The report as a real PDF (parts 25, 130-132, 153, 160, 186), laid out with PyMuPDF's Story engine in the bundled
Liberation Sans (never the server's fonts).

* A4 portrait, a header and a footer on every page — the product, the report, the period, the Covers line and
  "Page n of m".
* Real, selectable text: fonts embedded and subset; the text layer maps spaces, hyphens and the middle dot to their
  ordinary characters, so a copied figure pastes as typed.
* Tables are laid out a page at a time: each page's slice starts with the header row, no row is split across a page
  break, and a heading is never left alone at the foot of a page.
* Every section explains itself in print: the About block as a definition list, "With this report's numbers", "Same
  number elsewhere", a column guide under each table and the code guide. Login history prints its summary and a
  pointer to the Excel sheet (part 186).

Privacy: only the model's fields are printed — counts and rows per job, company or staff account.
"""

from __future__ import annotations

import html
import io
import re

from app.reports import charts
from app.reports.model import ReportModel, Section, Sheet, Table
from app.reports.palette import BOARD, FONT_BOLD, FONT_REGULAR, FONTS_DIR, PALETTE as P, TONE
from app.reports.xlsx import ABOUT_DASH

PAGE_W, PAGE_H = 595.28, 841.89          # A4 in points
MARGIN_X, TOP, BOTTOM = 40.0, 62.0, 790.0
CONTENT = (MARGIN_X, TOP, PAGE_W - MARGIN_X, BOTTOM)
KEEP_WITH_NEXT = 70.0                    # a heading needs this much room below it, or it moves to the next page
ELSEWHERE = ("The same figures are in this report's e-mail, its Excel file and its shared page, worked out the same "
             "way and frozen at the time of sending.")
EXCEL_POINTER = "Every row is in the “{title}” sheet of the Excel file."

CSS = f"""
@font-face {{font-family: LS; src: url({FONT_REGULAR.name});}}
@font-face {{font-family: LS; font-weight: bold; src: url({FONT_BOLD.name});}}
* {{font-family: LS;}}
body {{font-size: 9pt; color: {P['ink']}; line-height: 1.35;}}
h1 {{font-size: 18pt; color: {P['band']}; margin: 0 0 4pt 0; font-weight: bold;}}
h2 {{font-size: 13pt; color: {P['band']}; margin: 0 0 3pt 0; font-weight: bold;}}
h3 {{font-size: 10.5pt; color: {P['band']}; margin: 0 0 3pt 0; font-weight: bold;}}
p {{margin: 0 0 4pt 0;}}
.mut {{color: {P['mut']};}}
.sub {{color: {P['sub']}; font-size: 8pt;}}
.note {{background-color: {P['soft']}; padding: 5pt 7pt; margin: 4pt 0;}}
.cap {{color: {BOARD['amber_text']}; font-weight: bold;}}
.red {{color: {BOARD['red']}; font-weight: bold;}}
dl {{margin: 2pt 0 4pt 0;}}
dt {{font-weight: bold; color: {P['mut']}; margin-top: 3pt;}}
dd {{margin: 0 0 0 10pt;}}
table {{border-collapse: collapse; width: 100%; font-size: 8pt;}}
th {{background-color: {BOARD['navy']}; color: #ffffff; font-weight: bold; text-align: left; padding: 3pt 4pt;
     border: 0.5pt solid {BOARD['navy']};}}
td {{padding: 2.5pt 4pt; border: 0.5pt solid {P['line']}; vertical-align: top;}}
tr.z td {{background-color: {BOARD['band_row']};}}
td.n {{text-align: right;}}
td.dash {{color: {P['sub']};}}
ul {{margin: 2pt 0 4pt 12pt; padding: 0;}}
ul.kp {{list-style-type: none; margin-left: 0;}}
li {{margin: 0 0 2pt 0;}}
.rule {{border-top: 1.5pt solid {P['brand']}; margin: 0 0 6pt 0;}}
"""


def e(text: object) -> str:
    return html.escape(str(text if text is not None else ""), quote=False)


def _dl(rows: list[tuple[str, str | None]]) -> str:
    items = "".join(f"<dt>{e(k)}</dt><dd>{'<br/>'.join(e(x) for x in str(v).splitlines())}</dd>" for k, v in rows if v)
    return f"<dl>{items}</dl>"


class _Layout:
    """Flows blocks down A4 pages with Story, a page at a time."""

    def __init__(self) -> None:
        import pymupdf

        self.pymupdf = pymupdf
        self.archive = pymupdf.Archive(str(FONTS_DIR))
        self.buf = io.BytesIO()
        self.writer = pymupdf.DocumentWriter(self.buf)
        self.device = None
        self.y = TOP
        self.pages = 0
        self.images = 0

    def _story(self, body: str):
        return self.pymupdf.Story(html=f"<body>{body}</body>", user_css=CSS, archive=self.archive)

    def new_page(self) -> None:
        if self.device is not None:
            self.writer.end_page()
        self.device = self.writer.begin_page(self.pymupdf.Rect(0, 0, PAGE_W, PAGE_H))
        self.pages += 1
        self.y = TOP

    def _try(self, body: str):
        story = self._story(body)
        more, filled = story.place(self.pymupdf.Rect(CONTENT[0], self.y, CONTENT[2], CONTENT[3]))
        return story, more, filled

    def block(self, body: str, *, keep: float = 0.0, gap: float = 6.0, flow: bool = False) -> None:
        """Place a block; when it does not fit where we are, start a new page (``flow``: carry on over the break
        instead, for guides and lists); a block taller than a page flows on."""
        if self.device is None:
            self.new_page()
        if keep and self.y + keep > BOTTOM and self.y > TOP:
            self.new_page()
        story, more, filled = self._try(body)
        if more and self.y > TOP and not flow:
            self.new_page()
            story, more, filled = self._try(body)
        story.draw(self.device)
        while more:                       # taller than a whole page: let it flow
            self.new_page()
            more, filled = story.place(self.pymupdf.Rect(*CONTENT))
            story.draw(self.device)
        self.y = filled[3] + gap

    def image(self, data: bytes, name: str) -> str:
        self.images += 1
        self.archive.add(data, name)
        return name

    def table(self, title: str, head: str, rows: list[str], *, after: str = "") -> None:
        """A table a page at a time: every slice starts with its header row, and no row is split."""
        if self.device is None:
            self.new_page()
        if self.y + KEEP_WITH_NEXT > BOTTOM:
            self.new_page()
        i, first = 0, True
        if not rows:
            self.block(f"<h3>{e(title)}</h3><table>{head}</table>{after}")
            return
        while i < len(rows):
            caption = f"<h3>{e(title)}{'' if first else ' (continued)'}</h3>"

            def body(j: int) -> str:
                return f"{caption}<table>{head}{''.join(rows[i:j])}</table>"

            def fits(j: int):
                story, more, filled = self._try(body(j))
                return (None if more else (story, filled))

            ok = fits(i + 1)
            if ok is None:
                if self.y > TOP:
                    self.new_page()
                    continue
                self.block(body(i + 1), gap=2)          # one row taller than a page: let it flow
                i, first = i + 1, False
                continue
            lo, best = i + 1, ok
            step = 8
            hi = None
            while True:                               # gallop, then halve
                j = min(len(rows), lo + step)
                if j == lo:
                    break
                got = fits(j)
                if got is None:
                    hi = j
                    break
                lo, best = j, got
                step *= 2
            if hi is not None:
                while hi - lo > 1:
                    mid = (lo + hi) // 2
                    got = fits(mid)
                    if got is None:
                        hi = mid
                    else:
                        lo, best = mid, got
            story, filled = best
            story.draw(self.device)
            self.y = filled[3] + 4
            i, first = lo, False
            if i < len(rows):
                self.new_page()
        if after:
            self.block(after, gap=8, keep=60, flow=True)
        else:
            self.y += 4

    def close(self) -> bytes:
        if self.device is None:
            self.new_page()
        self.writer.end_page()
        self.writer.close()
        return self.buf.getvalue()


def _rows(t: Table) -> tuple[str, list[str]]:
    head = "<tr>" + "".join(f"<th>{e(c.label)}</th>" for c in t.columns) + "</tr>"
    rows = []
    display = t.display or [["—" if v is None else str(v) for v in r] for r in t.rows]
    for i, row in enumerate(display):
        cells = []
        for j, col in enumerate(t.columns):
            v = row[j] if j < len(row) else "—"
            cls = []
            if col.kind in ("count", "rate", "duration"):
                cls.append("n")
            if v in ("", "—"):
                cls.append("dash")
                v = "—"
            cells.append(f'<td{" class=" + chr(34) + " ".join(cls) + chr(34) if cls else ""}>{e(v)}</td>')
        rows.append(f'<tr{" class=" + chr(34) + "z" + chr(34) if i % 2 else ""}>{"".join(cells)}</tr>')
    return head, rows


def _guides(t: Table) -> str:
    out = "<h3>Column guide</h3>" + _dl([(c.label, c.note or "—") for c in t.columns])
    if t.codes:
        out += "<h3>Code guide</h3>" + _dl([(c.code, c.meaning) for c in t.codes])
    return out


def _cover(m: ReportModel) -> str:
    lines = [f"<h1>{e(m.report_name)}</h1>", '<div class="rule"></div>',
             f'<p class="mut">{e(m.workspace)} · {e(m.cadence_word)} report · {e(m.period.label)}, {e(m.period.zone_label)}</p>',
             f'<p class="mut">Made {e(m.made_at_display)} · Set up by {e(m.owner_name or "An admin")}</p>',
             f"<p><b>{e(m.covers.line)}</b></p>"]
    lines += [f'<p class="cap">Left out: {e(x)}</p>' for x in m.covers.left_out]
    if m.kind == "test":
        lines.append('<p class="red">Test send: only the person who pressed Send a test got this.</p>')
    if m.note.strip():
        owner = (m.owner_name or "An admin").split()[0] if m.owner_name and m.owner_name != "An admin" else "An admin"
        lines.append(f'<div class="note"><b>From {e(owner)}:</b> ' + "<br/>".join(e(x) for x in m.note.strip().splitlines())
                     + "</div>")
    return "".join(lines)


HOW_TO_READ = [
    ("The summary", "The first pages: the board's figures, how each is worked out, the key points and the charts."),
    ("Each part", "Opens with its About block, then its figures, then its table with a column guide under it."),
    ("Formulas", "Written as Name = words (number) ÷ words (number) = result, with this report's own numbers."),
    ("Changes", "Shown only against a real period before of the same length; nothing is shown otherwise."),
    ("A dash", ABOUT_DASH),
]


def _section(lay: _Layout, s: Section, m: ReportModel) -> None:
    sentence = s.empty_line if s.empty and s.empty_line else (s.summary or s.line)
    formulas = "\n".join(f.explain.formula for f in s.figures if f.explain.formula)
    about = _dl([("What it shows", s.about.what), ("Where the data comes from", s.about.source),
                 ("One row is", s.about.one_row), ("How it is worked out", s.about.measured),
                 ("With this report's numbers", formulas or "No formula: the figures here are plain counts."),
                 ("Same number elsewhere in the app", ELSEWHERE), ("What “—” means", ABOUT_DASH)])
    lay.block(f'<h2>{e(s.label)}</h2><p class="mut">{e(s.line)}</p><p>{e(sentence)}</p><h3>About this part</h3>{about}',
              keep=260)
    if s.figures:
        head = "<tr><th>Figure</th><th>Value</th><th>Change</th><th>What it counts</th><th>Why</th></tr>"
        rows = []
        for i, f in enumerate(s.figures):
            change = f"{f.delta_display} vs {m.previous.label}" if f.delta_display and m.previous else "—"
            rows.append(f'<tr{" class=" + chr(34) + "z" + chr(34) if i % 2 else ""}><td>{e(f.label)}</td>'
                        f'<td class="n">{e(f.display or "—")}</td><td>{e(change)}</td><td>{e(f.explain.counts)}</td>'
                        f'<td>{e(f.explain.why or "")}</td></tr>')
        lay.table("Figures", head, rows)
    extra = []
    if s.standing and s.standing.parts:
        extra.append(f"<h3>{e(s.standing.label)}</h3><p>" + " · ".join(f"{e(p.label)} {p.count:,}" for p in s.standing.parts)
                     + "</p>")
    if s.funnel:
        extra.append("<h3>Step by step</h3><p>" + " → ".join(f"{e(x.label)} {x.count:,}" for x in s.funnel) + "</p>")
    if extra:
        lay.block("".join(extra))
    if s.table is not None and s.table.columns:
        head, rows = _rows(s.table)
        note = f'<p class="sub">{e(s.table.note)}</p>' if s.table.note else ""
        if note:
            lay.block(note, gap=2)
        if not rows:
            rows = [f'<tr><td class="dash" colspan="{len(s.table.columns)}">{e(s.empty_line or "Nothing in this period.")}</td></tr>']
        lay.table(s.table.title, head, rows, after=_guides(s.table))
    if s.notes:
        lay.block("<ul>" + "".join(f"<li>{e(n)}</li>" for n in s.notes) + "</ul>")


def _sheet(lay: _Layout, sh: Sheet) -> None:
    if sh.login is not None:
        lh = sh.login
        summary = (f"{lh.total_rows:,} logins of {len(lh.groups):,} team members, {lh.dates_label}. {lh.kinds_label}.")
        rows = [(str(k), f"{v:,}" if isinstance(v, int) else str(v)) for k, v in lh.summary]
        body = (f"<h3>{e(sh.title)}</h3><p>{e(summary)}</p>" + (f'<p class="sub">{e(lh.note)}</p>' if lh.note else "")
                + _dl(rows) + "<p>Every login is listed in the Login history sheet of the Excel file.</p>")
    else:
        count = f" {sh.table.total_rows:,} rows." if sh.table is not None else ""
        body = (f"<h3>{e(sh.title)}</h3><p>{e(sh.about.what)}{e(count)}</p>"
                f"<p class=\"mut\">{e(EXCEL_POINTER.format(title=sh.title))}</p>")
    lay.block(body, keep=50)


def render_pdf(model: ReportModel) -> bytes:
    """The PDF as bytes. Every page carries the header and footer with "Page n of m"."""
    m = model
    lay = _Layout()
    lay.block(_cover(m), gap=10)
    lay.block("<h2>How to read this report</h2>" + _dl(HOW_TO_READ), keep=120)

    b = m.board
    glance_head = "<tr><th>Card</th><th>Figure</th><th>What it counts</th><th>Formula with numbers</th></tr>"
    glance = [f'<tr{" class=" + chr(34) + "z" + chr(34) if i % 2 else ""}>'
              + "".join(f"<td>{e(x)}</td>" for x in (list(r) + ['', '', '', ''])[:4]) + "</tr>"
              for i, r in enumerate(b.at_a_glance)]
    lay.block("<h2>Summary</h2>" + (f'<p class="mut">{e(b.subtitle)}</p>' if b.subtitle else "")
              + (f"<p><b>Oversight: {e(b.badge or 'Not counted')}</b></p>" if b.mode == "track" else ""), keep=120, gap=2)
    lay.table("At a glance — how each number is worked out", glance_head, glance)
    if b.key_points:
        marks = {"dot": "●", "up": "▲", "square": "■"}
        items = "".join(f'<li><span style="color:{TONE.get(p.tone, TONE["slate"])[0]}">{marks.get(p.mark, "●")}</span> '
                        f"{e(p.text)}</li>" for p in b.key_points)
        lay.block(f'<h3>Key points</h3><ul class="kp">{items}</ul>', keep=60)
    pictures = []
    for c in sorted(b.charts, key=lambda c: c.slot):
        data = charts.png(charts.chart_svg(c))
        if data:
            pictures.append(f'<img src="{lay.image(data, f"chart{c.slot}.png")}" width="240"/>')
    if pictures:
        cells = ["<tr>" + "".join(f"<td style=\"border:none;padding:2pt\">{p}</td>" for p in pictures[k:k + 2]) + "</tr>"
                 for k in range(0, len(pictures), 2)]
        lay.table("The charts", "", cells)

    for s in m.sections:
        lay.y += 10
        _section(lay, s, m)

    if m.sheets:
        lay.block("<h2>Excel breakdowns</h2><p class=\"mut\">These are sheets of the Excel file; the PDF says what each "
                  "holds.</p>", keep=90)
        for sh in m.sheets:
            _sheet(lay, sh)
    tail = [("Note", n) for n in m.notes]
    if m.excluded:
        tail.append(("Never in a report", "; ".join(m.excluded)))
    if tail:
        lay.block("<h2>Notes</h2>" + _dl(tail), keep=90)
    return _furnish(lay.close(), m)


# ---------------------------------------------------------------- page furniture and the text layer
_TOUNICODE_FIX = {"00a0": "0020", "00ad": "002d", "2219": "00b7"}
_BFCHAR = re.compile(rb"<([0-9a-fA-F]{4})>\s*<([0-9a-fA-F]{4})>")


def _fix_text_layer(doc) -> None:
    """Liberation Sans shares one glyph between the space and the no-break space (and the hyphen and the soft hyphen,
    the middle dot and the bullet operator); MuPDF's ToUnicode picks the rarer one. Map them back."""
    for xref in range(1, doc.xref_length()):
        try:
            obj = doc.xref_object(xref)
        except Exception:  # noqa: BLE001
            continue
        if "/ToUnicode" not in obj:
            continue
        m = re.search(r"/ToUnicode (\d+) 0 R", obj)
        if not m:
            continue
        tu = int(m.group(1))
        data = doc.xref_stream(tu)
        fixed = _BFCHAR.sub(lambda g: b"<" + g.group(1) + b"> <" + _TOUNICODE_FIX.get(
            g.group(2).decode().lower(), g.group(2).decode()).encode() + b">", data)
        if fixed != data:
            doc.update_stream(tu, fixed)


def _furnish(raw: bytes, m: ReportModel) -> bytes:
    import pymupdf

    doc = pymupdf.open("pdf", raw)
    n = doc.page_count
    left = f"{m.product} — {m.report_name}"
    right = m.period.label
    covers = charts.fit(m.covers.line, 7.5, PAGE_W - 2 * MARGIN_X - 80)
    for i, page in enumerate(doc):
        page.insert_font(fontname="LSR", fontfile=str(FONT_REGULAR))
        page.insert_font(fontname="LSB", fontfile=str(FONT_BOLD))
        head = charts.fit(left, 8.5, PAGE_W - 2 * MARGIN_X - 130, bold=True)
        page.insert_text((MARGIN_X, 34), head, fontname="LSB", fontsize=8.5, color=_rgb(P["band"]))
        w = charts.text_width(right, 8.5)
        page.insert_text((PAGE_W - MARGIN_X - w, 34), right, fontname="LSR", fontsize=8.5, color=_rgb(P["mut"]))
        page.draw_line((MARGIN_X, 41), (PAGE_W - MARGIN_X, 41), color=_rgb(P["brand"]), width=0.8)
        page.draw_line((MARGIN_X, 806), (PAGE_W - MARGIN_X, 806), color=_rgb(P["line"]), width=0.6)
        page.insert_text((MARGIN_X, 820), covers, fontname="LSR", fontsize=7.5, color=_rgb(P["sub"]))
        label = f"Page {i + 1} of {n}"
        w = charts.text_width(label, 8)
        page.insert_text((PAGE_W - MARGIN_X - w, 820), label, fontname="LSR", fontsize=8, color=_rgb(P["mut"]))
    doc.set_metadata({"title": f"{m.report_name} — {m.period.label}", "author": m.product, "creator": m.product,
                      "producer": m.product, "subject": m.covers.line})
    doc.subset_fonts()
    _fix_text_layer(doc)
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out


def _rgb(hex_colour: str) -> tuple[float, float, float]:
    h = hex_colour.lstrip("#")
    return tuple(int(h[k:k + 2], 16) / 255 for k in (0, 2, 4))  # type: ignore[return-value]
