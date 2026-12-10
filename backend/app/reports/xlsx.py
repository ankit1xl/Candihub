# featureos:scheduled-reports-module@1.0.10
"""The report as a real workbook (parts 26, 75-88, 131, 153, 159, 181-185), written with XlsxWriter.

Sheet order: the Summary board first, one sheet per section in the report's order, then the extra sheets (By job,
By company, By person, Login history). Every sheet opens with its title, its sentence and its About block, then its
table — a bold header row with a cell note on every heading and an autofilter, numbers stored as numbers, rates as
0-1 with a ``0%`` format, durations as time values that still sum, dates as dates — then its column guide and code
guide. No frozen pane sits over an About block; only the Summary freezes its two short title rows (part 76).

The Summary is the one fixed board: exact column widths and row heights, thin black boxes, navy headers, banded rows,
twelve PNG pictures (six tiles, six charts) placed at fixed pixel offsets, then At a glance · Key points · Chase first
· Oversight · the measure tables · the breakdown · About this report · Notes. A picture that cannot be drawn is written
as cells with the same figures; the workbook is never refused because of a picture (part 79).

Privacy: the writer prints only what the model carries — counts, rows per job, company or staff account (full name
only). It has no field for a candidate's name, e-mail, phone, address or CV text, and no staff e-mail column.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from typing import Any

import xlsxwriter

from app.reports import charts
from app.reports.model import (Board, BoardChart, Cell, Column, LoginHistory, ReportModel, Section, Sheet, Table)
from app.reports.palette import BOARD, TONE, VERDICT
from app.reports.subject import zone_of

# ---------------------------------------------------------------- the fixed grid (spec "The grid")
WIDTHS: tuple[tuple[int, int, float], ...] = ((0, 0, 46), (1, 1, 26), (2, 7, 18.43), (8, 15, 16))
TILE_X: tuple[int, ...] = (0, 218, 436, 654, 872, 1090)
CHART_X: tuple[int, ...] = (0, 440, 880)
TILE_ROW, CHART_ROWS = 3, (10, 26)
TABLES_FROM = 43                        # zero-based: row 44, one blank row after the picture area (rows 3-42)
TARGET, WATCH_FROM = 0.88, 0.78
ABOUT_DASH = "Unknown: never recorded, not entered, or nothing to divide. A dash is never zero."
NOTE_AUTHOR = "Candihub"
ILLEGAL_SHEET = re.compile(r"[\[\]:*?/\\]")
_NUMBER = re.compile(r"^-?[\d,]+(\.\d+)?$")
_PERCENT = re.compile(r"^-?\d+(\.\d+)?%$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:\d{2}|Z)?)?$")
MAX_STATUS_NOTES = 500                  # notes on status cells; the "Why" column carries the rest


class _Formats:
    """One XlsxWriter format per combination of properties (formats are workbook-wide and must be reused)."""

    def __init__(self, wb: xlsxwriter.Workbook) -> None:
        self.wb = wb
        self.cache: dict[tuple, Any] = {}

    def __call__(self, **props: Any):
        key = tuple(sorted(props.items()))
        if key not in self.cache:
            self.cache[key] = self.wb.add_format(props)
        return self.cache[key]


def _box(**extra: Any) -> dict[str, Any]:
    base = {"font_name": "Calibri", "font_size": 11, "align": "center", "valign": "vcenter", "border": 1,
            "border_color": "#000000", "font_color": BOARD["ink"], "text_wrap": True}
    base.update(extra)
    return base


NUM_FMT = {"count": "#,##0", "float": "#,##0.##", "rate": "0%", "duration": '[h]" h "mm" min"',
           "date": "ddd d mmm yyyy", "datetime": 'ddd d mmm yyyy", "h:mm AM/PM'}


# ---------------------------------------------------------------- values
def _wall_clock(iso: str, zone: str) -> datetime | None:
    """An ISO date or instant as the report zone's wall-clock time (Excel dates carry no zone)."""
    if not isinstance(iso, str) or not _ISO.match(iso.strip()):
        return None
    try:
        dt = datetime.fromisoformat(iso.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(zone_of(zone)).replace(tzinfo=None)
    return dt


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v not in (float("inf"), float("-inf"))


def _sheet_name(title: str, taken: set[str]) -> str:
    """Excel's rules: 31 characters at most, none of []:*?/\\, never blank, unique (case ignored)."""
    base = ILLEGAL_SHEET.sub(" ", title or "").strip().strip("'") or "Sheet"
    base = re.sub(r"\s+", " ", base)[:31].strip() or "Sheet"
    name, n = base, 2
    while name.casefold() in taken:
        suffix = f" ({n})"
        name = base[:31 - len(suffix)].rstrip() + suffix
        n += 1
    taken.add(name.casefold())
    return name


class _Writer:
    def __init__(self, model: ReportModel) -> None:
        self.model = model
        self.buf = io.BytesIO()
        self.wb = xlsxwriter.Workbook(self.buf, {"in_memory": True, "strings_to_numbers": False,
                                                 "strings_to_formulas": False, "strings_to_urls": False,
                                                 "default_date_format": NUM_FMT["date"]})
        self.wb.set_properties({"title": f"{model.report_name} — {model.period.label}", "author": model.product,
                                "company": model.product, "comments": model.covers.line})
        self.f = _Formats(self.wb)
        self.names: set[str] = set()
        self.zone = model.period.zone

    # ------------------------------------------------------------ typed cells
    def cell(self, ws, r: int, c: int, raw: Cell, display: str | None, kind: str, base: dict[str, Any],
             *, rate_fill: bool = False, alarm: bool = False) -> None:
        """Write one value with its real type: numbers sum, rates are 0-1 with 0%, durations are time, dates are
        dates; an unknown value is "—" (never 0)."""
        props = dict(base)
        if raw is None or (isinstance(raw, str) and raw.strip() in ("", "—")):
            text = display if display not in (None, "") else "—"
            props["font_color"] = BOARD["sub"] if text == "—" else props.get("font_color", BOARD["ink"])
            ws.write_string(r, c, text, self.f(**props))
            return
        if _is_num(raw):
            if kind == "duration":
                props["num_format"] = NUM_FMT["duration"]
                ws.write_number(r, c, float(raw) / 86400.0, self.f(**props))
                return
            if kind == "rate" or (display or "").strip().endswith("%"):
                props["num_format"] = NUM_FMT["rate"]
                if rate_fill:
                    tone = "ok" if raw >= TARGET else ("warn" if raw >= WATCH_FROM else "alert")
                    props["bg_color"], props["font_color"] = TONE[tone][1], TONE[tone][2]
                ws.write_number(r, c, float(raw), self.f(**props))
                return
            props["num_format"] = NUM_FMT["count"] if float(raw).is_integer() else NUM_FMT["float"]
            if alarm and raw > 0:
                props.update(bold=True, font_color=BOARD["red"])
            ws.write_number(r, c, raw, self.f(**props))
            return
        if kind in ("date", "datetime") and isinstance(raw, str):
            dt = _wall_clock(raw, self.zone)
            if dt is not None:
                props["num_format"] = NUM_FMT["datetime" if kind == "datetime" or "T" in raw else "date"]
                ws.write_datetime(r, c, dt, self.f(**props))
                return
        ws.write_string(r, c, str(display if display not in (None, "") else raw), self.f(**props))

    def note(self, ws, r: int, c: int, text: str) -> None:
        if text:
            ws.write_comment(r, c, text, {"author": NOTE_AUTHOR, "x_scale": 2.2, "y_scale": 1.4})

    # ------------------------------------------------------------ the Summary board
    def summary(self) -> None:
        m, b = self.model, self.model.board
        ws = self.wb.add_worksheet(_sheet_name("Summary", self.names))
        ws.set_tab_color(BOARD["navy"])
        ws.hide_gridlines(2)
        for first, last, width in WIDTHS:
            ws.set_column(first, last, width)
        ws.set_row(0, 34)
        ws.set_row(1, 20)
        for r in range(2, 42):
            ws.set_row(r, 15)
        ws.freeze_panes(2, 0)
        ws.set_landscape()
        ws.set_paper(9)
        ws.fit_to_pages(1, 0)
        ws.set_margins(left=0.5, right=0.5, top=0.6, bottom=0.6)
        footer = f"{m.product} — {m.workspace} · {m.report_name} · {m.cadence_word} · {m.period.label}".replace("&", "&&")
        ws.set_footer(f"&L{footer[:180]}&RPage &P of &N")

        title_fmt = self.f(font_name="Calibri", font_size=18, bold=True, font_color=BOARD["navy"], align="left",
                           valign="vcenter")
        ws.merge_range(0, 0, 0, 5, b.title or f"{m.workspace} — {m.report_name}", title_fmt)
        if b.mode == "track":
            verdict = b.badge or "Not counted"
            fill, ink = VERDICT.get(verdict, VERDICT["Not counted"])
            props = dict(font_name="Calibri", font_size=11, bold=True, align="center", valign="vcenter", font_color=ink)
            if fill:
                props["bg_color"] = fill
            ws.merge_range(0, 6, 0, 7, f"Oversight: {verdict}", self.f(**props))
        ws.merge_range(1, 0, 1, 7, b.subtitle or m.covers.line,
                       self.f(font_name="Calibri", font_size=11, font_color=BOARD["sub"], align="left", valign="vcenter"))

        self.pictures(ws, b)
        r = TABLES_FROM
        r = self.glance(ws, r, b)
        r = self.key_points(ws, r, b)
        if b.mode == "track":
            r = self.chase_first(ws, r, b)
            r = self.oversight(ws, r, b)
        for t in b.measure_tables:
            r = self.board_table(ws, r, t.title, t)
        if b.breakdown is not None:
            r = self.board_table(ws, r, b.breakdown.title, b.breakdown, max_cols=16)
        r = self.about_report(ws, r, b)
        self.board_notes(ws, r, b)

    def pictures(self, ws, b: Board) -> None:
        tiles = [(t, charts.png(charts.tile_svg(t))) for t in sorted(b.tiles, key=lambda t: t.slot)[:6]]
        if tiles and all(p for _, p in tiles):
            for i, (t, data) in enumerate(tiles):
                ws.insert_image(TILE_ROW, 0, f"tile{i + 1}.png", {
                    "image_data": io.BytesIO(data), "x_scale": 0.5, "y_scale": 0.5, "x_offset": TILE_X[i],
                    "object_position": 2, "description": f"{t.label}: {t.display}. {t.line1}. {t.line2}"})
        else:
            for i, (t, _) in enumerate(tiles):
                for j, v in enumerate(charts.tile_cells(t)):
                    ws.write_string(TILE_ROW + j, i, str(v or ""), self.f(
                        font_name="Calibri", font_size=11 if j != 1 else 16, bold=j < 2, align="left",
                        font_color=BOARD["navy"] if j < 2 else BOARD["ink2"]))
        shown = [(c, charts.png(charts.chart_svg(c))) for c in sorted(b.charts, key=lambda c: c.slot)[:6]]
        if shown and all(p for _, p in shown):
            for i, (c, data) in enumerate(shown):
                ws.insert_image(CHART_ROWS[i // 3], 0, f"chart{i + 1}.png", {
                    "image_data": io.BytesIO(data), "x_scale": 0.5, "y_scale": 0.5, "x_offset": CHART_X[i % 3],
                    "object_position": 2, "description": f"{c.title}. {c.subtitle}"})
        else:
            for i, c in enumerate(c for c, _ in shown):
                self.chart_as_cells(ws, CHART_ROWS[i // 3], (i % 3) * 2, c)

    def chart_as_cells(self, ws, r: int, c: int, chart: BoardChart) -> None:
        ws.write_string(r, c, chart.title, self.f(font_name="Calibri", bold=True, font_color=BOARD["navy"], align="left"))
        ws.write_string(r + 1, c, chart.subtitle, self.f(font_name="Calibri", font_color=BOARD["sub"], align="left"))
        for k, row in enumerate(charts.chart_cells(chart)[:13]):
            label, *values = row + [None]
            ws.write_string(r + 2 + k, c, str(label if label is not None else ""),
                            self.f(font_name="Calibri", align="left", font_color=BOARD["ink2"]))
            values = [v for v in values if v is not None]
            if len(values) == 1 and _is_num(values[0]):
                ws.write_number(r + 2 + k, c + 1, values[0], self.f(font_name="Calibri", num_format="#,##0", align="left"))
            elif values:
                ws.write_string(r + 2 + k, c + 1, " · ".join(str(v) for v in values),
                                self.f(font_name="Calibri", align="left"))

    def _title(self, ws, r: int, text: str, last_col: int) -> int:
        ws.set_row(r, 26)
        fmt = self.f(**_box(font_size=14, bold=True, font_color=BOARD["navy"]))
        if last_col > 0:
            ws.merge_range(r, 0, r, last_col, text, fmt)
        else:
            ws.write_string(r, 0, text, fmt)
        return r + 1

    def _head(self, ws, r: int, spans: list[tuple[int, int, str, str]]) -> int:
        """A header row: navy fill, white bold, centred, wrapped; a cell note on every heading (part 131)."""
        ws.set_row(r, 30)
        fmt = self.f(**_box(bg_color=BOARD["navy"], font_color="#ffffff", bold=True))
        for c0, c1, text, note in spans:
            if c1 > c0:
                ws.merge_range(r, c0, r, c1, text, fmt)
            else:
                ws.write_string(r, c0, text, fmt)
            self.note(ws, r, c0, note)
        return r + 1

    def _band(self, i: int, **extra: Any) -> dict[str, Any]:
        props = _box(**extra)
        if i % 2 == 1:
            props.setdefault("bg_color", BOARD["band_row"])
        return props

    def _span_text(self, ws, r: int, c0: int, c1: int, text: str, props: dict[str, Any]) -> None:
        if c1 > c0:
            ws.merge_range(r, c0, r, c1, text, self.f(**props))
        else:
            ws.write_string(r, c0, text, self.f(**props))

    def glance(self, ws, r: int, b: Board) -> int:
        r = self._title(ws, r, "At a glance — how each number is worked out", 7)
        r = self._head(ws, r, [(0, 0, "Card", "The tile on this board"),
                               (1, 1, "Figure", "The tile's figure, as printed on it"),
                               (2, 4, "What it counts", "What the figure counts, in one line (part 127)"),
                               (5, 7, "Formula with numbers", "How it is worked out, with this report's numbers; "
                                                               "— when there is nothing to divide")])
        tiles = {t.label: t for t in b.tiles}
        for i, row in enumerate(b.at_a_glance):
            card, figure, counts, formula = (list(row) + ["", "", "", ""])[:4]
            ws.set_row(r, 30)
            ws.write_string(r, 0, card, self.f(**self._band(i, align="left")))
            t = tiles.get(card)
            if t is not None and _is_num(t.value) and (_NUMBER.match(figure or "") or _PERCENT.match(figure or "")):
                self.cell(ws, r, 1, t.value, figure, "rate" if figure.endswith("%") else "count", self._band(i),
                          rate_fill=figure.endswith("%"))
            else:
                ws.write_string(r, 1, figure or "—", self.f(**self._band(i)))
            self._span_text(ws, r, 2, 4, counts or "", self._band(i, align="left"))
            self._span_text(ws, r, 5, 7, formula or "—", self._band(i, align="left"))
            r += 1
        return r + 1

    def key_points(self, ws, r: int, b: Board) -> int:
        r = self._title(ws, r, "Key points", 7)
        r = self._head(ws, r, [(0, 7, "What to look at", "The few sentences to read first, each with its numbers")])
        marks = {"dot": "●", "up": "▲", "square": "■"}
        points = b.key_points or []
        for i, p in enumerate(points):
            ws.set_row(r, 32)
            props = self._band(i, align="left")
            ws.merge_range(r, 0, r, 7, "", self.f(**props))
            colour = BOARD["green"] if p.mark == "up" else (BOARD["navy"] if p.mark == "square" and p.tone == "slate"
                                                             else TONE.get(p.tone, TONE["slate"])[0])
            ws.write_rich_string(r, 0, self.f(bold=True, font_color=colour, font_name="Calibri", font_size=11),
                                 marks.get(p.mark, "●") + "  ", self.f(font_color=BOARD["ink"], font_name="Calibri",
                                                                       font_size=11), p.text or "—", self.f(**props))
            r += 1
        if not points:
            ws.merge_range(r, 0, r, 7, "Nothing to point out in this period.", self.f(**self._band(0, align="left")))
            r += 1
        return r + 1

    def chase_first(self, ws, r: int, b: Board) -> int:
        tiles = {t.slot: t for t in b.tiles}
        a_label = tiles[2].label if 2 in tiles else "Track A overdue"
        b_label = tiles[4].label if 4 in tiles else "Track B overdue"
        group = b.breakdown.columns[0].label if b.breakdown is not None and b.breakdown.columns else "Group"
        r = self._title(ws, r, "Chase first", 7)
        r = self._head(ws, r, [(0, 0, "Team member", "Who to chase; Deleted member when the account is gone"),
                               (1, 1, group, "Where the overdue items sit"),
                               (2, 3, a_label, f"{a_label}: count, with a ten-block bar against the most in this column"),
                               (4, 5, b_label, f"{b_label}: count, with a ten-block bar against the most in this column"),
                               (6, 7, "What to chase", "What to ask about, in words")])
        rows = (b.chase_first or [])[:10]
        if not rows:
            ws.merge_range(r, 0, r, 7, "No one to chase: nothing is overdue.", self.f(**self._band(0)))
            return r + 2
        max_a = max((_num_or0(x[2]) for x in rows), default=0) or 1
        max_b = max((_num_or0(x[3]) for x in rows), default=0) or 1
        for i, row in enumerate(rows):
            person, grp, a, bb, what = (list(row) + [None] * 5)[:5]
            ws.set_row(r, 20)
            props = self._band(i)
            ws.write_string(r, 0, str(person or "Deleted member"), self.f(**self._band(i, align="left")))
            ws.write_string(r, 1, str(grp or "—"), self.f(**self._band(i, align="left")))
            for c0, n, top, colour in ((2, a, max_a, BOARD["red"]), (4, bb, max_b, BOARD["amber"])):
                ws.merge_range(r, c0, r, c0 + 1, "", self.f(**props))
                self.ten_blocks(ws, r, c0, n, top, colour, props)
            ws.merge_range(r, 6, r, 7, str(what or ""), self.f(**self._band(i, align="left")))
            r += 1
        return r + 1

    def ten_blocks(self, ws, r: int, c: int, n: Any, top: float, colour: str, props: dict[str, Any]) -> None:
        value = _num_or0(n)
        filled = max(0, min(10, round(value / top * 10))) if top else 0
        parts: list[Any] = []
        if filled:
            parts += [self.f(font_name="Calibri", font_color=colour), "█" * filled]
        if 10 - filled:
            parts += [self.f(font_name="Calibri", font_color=BOARD["empty_block"]), "█" * (10 - filled)]
        count = f"{int(value):,}" if n is not None else "—"
        parts += [self.f(font_name="Calibri", bold=value > 0, font_color=colour if value > 0 else BOARD["sub"]),
                  f"  {count}"]
        ws.write_rich_string(r, c, *parts, self.f(**props))

    def oversight(self, ws, r: int, b: Board) -> int:
        scope = self.model.scope_word
        r = self._title(ws, r, "Oversight", 5)
        r = self._head(ws, r, [(0, 0, "Check", "What is checked"),
                               (1, 1, f"This {scope}", "This report's value for the check"),
                               (2, 2, "Needs attention", "The red band of the check"),
                               (3, 3, "Watch", "The amber band of the check"),
                               (4, 4, "On track", "The green band of the check"),
                               (5, 5, "Result", "Where this report's value falls; Not counted when there is nothing "
                                                "to divide")])
        for i, o in enumerate(b.oversight):
            ws.set_row(r, 20)
            share = "overdue" in (o.check or "").lower()
            bands = ("10% or more", "Under 10%", "None") if share else ("Under 78%", "78% to 87%", "88% or more")
            fill, ink = VERDICT.get(o.result, VERDICT["Not counted"])
            verdict = self._band(i, bold=o.result != "Not counted", font_color=ink)
            if fill:
                verdict["bg_color"] = fill
            ws.write_string(r, 0, o.check, self.f(**self._band(i, align="left")))
            if o.rate is not None and not share and _is_num(o.rate):
                props = dict(verdict, num_format=NUM_FMT["rate"])
                ws.write_number(r, 1, float(o.rate), self.f(**props))
            else:
                ws.write_string(r, 1, o.value or "—", self.f(**verdict))
            for j, words in enumerate(bands):
                ws.write_string(r, 2 + j, words, self.f(**self._band(i)))
            ws.write_string(r, 5, o.result, self.f(**verdict))
            r += 1
        worst = b.oversight_worst or "Not counted"
        fill, ink = VERDICT.get(worst, VERDICT["Not counted"])
        props = _box(bold=True, font_color=ink)
        if fill:
            props["bg_color"] = fill
        ws.merge_range(r, 0, r, 4, f"Oversight — the worst of the {len(b.oversight)}", self.f(**_box(bold=True, align="left")))
        ws.write_string(r, 5, worst, self.f(**props))
        return r + 2

    def board_table(self, ws, r: int, title: str, t: Table, max_cols: int = 8) -> int:
        cols = t.columns[:max_cols]
        if not cols:
            return r
        r = self._title(ws, r, title, len(cols) - 1)
        r = self._head(ws, r, [(i, i, c.label, c.note or c.label) for i, c in enumerate(cols)])
        if not t.rows:
            self._span_text(ws, r, 0, len(cols) - 1, t.note or "Nothing in this period yet.", self._band(0))
            return r + 2
        for i, row in enumerate(t.rows):
            ws.set_row(r, 20)
            disp = t.display[i] if i < len(t.display) else []
            for j, col in enumerate(cols):
                raw = row[j] if j < len(row) else None
                text = disp[j] if j < len(disp) else None
                alarm = any(w in (col.label + col.key).lower() for w in ("overdue", "failed"))
                self.cell(ws, r, j, raw, text, col.kind, self._band(i, align="left" if col.kind == "text" else "center"),
                          rate_fill=True, alarm=alarm)
            r += 1
        if t.note:
            ws.write_string(r, 0, t.note, self.f(font_name="Calibri", italic=True, font_color=BOARD["sub"], align="left"))
            r += 1
        return r + 1

    def about_report(self, ws, r: int, b: Board) -> int:
        r = self._title(ws, r, "About this report", 7)
        r = self._head(ws, r, [(1, 1, "Setting", "What the row is about"), (2, 7, "Value", "Its value for this send")])
        rows = b.about or []
        for i, row in enumerate(rows):
            key, value = (list(row) + ["", ""])[:2]
            ws.set_row(r, 20)
            ws.write_string(r, 1, key, self.f(**self._band(i, bold=True, font_color=BOARD["navy"], align="left")))
            dt = _wall_clock(value, self.zone) if isinstance(value, str) else None
            props = self._band(i, align="left")
            if dt is not None:
                props["num_format"] = NUM_FMT["datetime"]
                ws.merge_range(r, 2, r, 7, "", self.f(**props))
                ws.write_datetime(r, 2, dt, self.f(**props))
            else:
                ws.merge_range(r, 2, r, 7, str(value), self.f(**props))
            r += 1
        return r + 1

    def board_notes(self, ws, r: int, b: Board) -> int:
        m = self.model
        r = self._title(ws, r, "Notes", 7)
        r = self._head(ws, r, [(1, 1, "Topic", "The word or the tile"), (2, 7, "What it means", "In plain words")])
        rows: list[tuple[str, str]] = [(str(k), str(v)) for k, v in ((list(x) + ["", ""])[:2] for x in (b.notes or []))]
        for t in sorted(b.tiles, key=lambda t: t.slot):
            words = t.explain.formula or t.explain.why or t.explain.counts or "—"
            rows.append((f"Tile {t.slot} · {t.label}", f"{t.display} — {words}"))
        for s in m.sections:
            for code in (s.table.codes if s.table else []):
                rows.append((f"Code {code.code} ({s.label})", code.meaning))
        rows.append(("How to read this report", HOW_TO_READ))
        rows.append(("What “—” means", ABOUT_DASH))
        for n in m.notes:
            rows.append(("Size and limits" if "cap" in n.lower() or "row" in n.lower() else "Note", n))
        if m.excluded:
            rows.append(("Never in a report", "; ".join(m.excluded)))
        for i, (topic, text) in enumerate(rows):
            ws.set_row(r, max(20, 15 * (1 + len(text) // 110)))
            ws.write_string(r, 1, topic, self.f(**self._band(i, font_size=10, bold=True, font_color=BOARD["navy"],
                                                            align="left")))
            ws.merge_range(r, 2, r, 7, text, self.f(**self._band(i, font_size=10, font_color=BOARD["ink2"], align="left")))
            r += 1
        return r

    # ------------------------------------------------------------ the detail sheets
    def detail_head(self, ws, title: str, sentence: str, about) -> int:
        ws.set_column(0, 0, 30)
        ws.write_string(0, 0, title, self.f(font_name="Calibri", font_size=16, bold=True, font_color=BOARD["navy"]))
        ws.write_string(1, 0, sentence or "", self.f(font_name="Calibri", font_color=BOARD["ink2"]))
        ws.write_string(2, 0, self.model.covers.line, self.f(font_name="Calibri", font_color=BOARD["sub"], italic=True))
        r = 4
        ws.write_string(r, 0, "About this sheet", self.f(font_name="Calibri", bold=True, font_color=BOARD["navy"]))
        r += 1
        rows = [("What it shows", about.what), ("Where the data comes from", about.source), ("One row is", about.one_row),
                ("How it is worked out", about.measured), ("Period", f"{self.model.period.label}, "
                                                                     f"{self.model.period.zone_label}"),
                ("What “—” means", ABOUT_DASH)]
        for k, v in rows:
            ws.write_string(r, 0, k, self.f(font_name="Calibri", bold=True, font_color=BOARD["ink2"], valign="top"))
            ws.write_string(r, 1, v or "—", self.f(font_name="Calibri", font_color=BOARD["ink"], valign="top"))
            r += 1
        return r + 1

    def figures_block(self, ws, r: int, s: Section) -> int:
        if not s.figures:
            return r
        ws.write_string(r, 0, "Figures", self.f(font_name="Calibri", bold=True, font_color=BOARD["navy"]))
        r += 1
        heads = [("Figure", "The figure's name: what and of what"), ("Value", "The figure; — when unknown"),
                 ("Change", "Against the period before, when there is a fair one"),
                 ("What it counts", "In one line"), ("With this report's numbers", "The formula, filled in"),
                 ("Why", "Why a zero is zero, or why the figure is —")]
        fmt = self.f(**_box(bg_color=BOARD["navy"], font_color="#ffffff", bold=True))
        for j, (h, n) in enumerate(heads):
            ws.write_string(r, j, h, fmt)
            self.note(ws, r, j, n)
        r += 1
        for i, fig in enumerate(s.figures):
            props = self._band(i, align="left")
            ws.write_string(r, 0, fig.label, self.f(**props))
            self.cell(ws, r, 1, fig.value, fig.display, fig.unit, self._band(i))
            change = fig.delta_display or ""
            if change and self.model.previous is not None:
                change = f"{change} vs {self.model.previous.label}"
            ws.write_string(r, 2, change or "—", self.f(**props))
            ws.write_string(r, 3, fig.explain.counts or "", self.f(**props))
            ws.write_string(r, 4, fig.explain.formula or "—", self.f(**props))
            ws.write_string(r, 5, fig.explain.why or "", self.f(**props))
            r += 1
        return r + 1

    def table_block(self, ws, r: int, t: Table | None, *, empty_line: str | None = None) -> int:
        if t is None or not t.columns:
            if empty_line:
                ws.write_string(r, 0, empty_line, self.f(font_name="Calibri", italic=True, font_color=BOARD["sub"]))
                r += 2
            return r
        ws.write_string(r, 0, t.title, self.f(font_name="Calibri", bold=True, font_color=BOARD["navy"]))
        r += 1
        if t.note:
            ws.write_string(r, 0, t.note, self.f(font_name="Calibri", italic=True, font_color=BOARD["sub"]))
            r += 1
        head = r
        fmt = self.f(**_box(bg_color=BOARD["navy"], font_color="#ffffff", bold=True))
        for j, col in enumerate(t.columns):
            ws.write_string(r, j, col.label, fmt)
            self.note(ws, r, j, col.note or col.label)
        r += 1
        codes = {c.code: c.meaning for c in t.codes}
        status_cols = [j for j, c in enumerate(t.columns) if c.key in ("status", "result") or c.label.lower() in
                       ("status", "result", "verdict")]
        notes_left = MAX_STATUS_NOTES
        if not t.rows:
            ws.write_string(r, 0, empty_line or "Nothing in this period.",
                            self.f(font_name="Calibri", italic=True, font_color=BOARD["sub"]))
            r += 1
        for i, row in enumerate(t.rows):
            disp = t.display[i] if i < len(t.display) else []
            for j, col in enumerate(t.columns):
                raw = row[j] if j < len(row) else None
                text = disp[j] if j < len(disp) else None
                self.cell(ws, r, j, raw, text, col.kind,
                          self._band(i, align="left" if col.kind == "text" else "right", text_wrap=False))
                if j in status_cols and notes_left > 0 and isinstance(raw, str) and raw in codes:
                    self.note(ws, r, j, codes[raw])
                    notes_left -= 1
            r += 1
        if t.rows:
            ws.autofilter(head, 0, r - 1, len(t.columns) - 1)
        self.size_columns(ws, t)
        r += 1
        if t.total_rows and t.total_rows > len(t.rows) and not t.note:
            ws.write_string(r, 0, f"Showing {len(t.rows):,} of {t.total_rows:,} rows.",
                            self.f(font_name="Calibri", italic=True, font_color=BOARD["sub"]))
            r += 2
        return self.guides(ws, r, t.columns, t.codes)

    def size_columns(self, ws, t: Table) -> None:
        for j, col in enumerate(t.columns):
            sample = [len(col.label)] + [len(str(d[j])) for d in t.display[:300] if j < len(d)]
            if col.kind in ("date", "datetime"):
                sample.append(26 if col.kind == "datetime" else 16)
            if col.kind == "duration":
                sample.append(14)
            ws.set_column(j, j, max(10, min(60, max(sample) + 3)))

    def guides(self, ws, r: int, columns: list[Column], codes) -> int:
        ws.write_string(r, 0, "Column guide", self.f(font_name="Calibri", bold=True, font_color=BOARD["navy"]))
        r += 1
        for col in columns:
            ws.write_string(r, 0, col.label, self.f(font_name="Calibri", bold=True, font_color=BOARD["ink2"]))
            ws.write_string(r, 1, col.note or "—", self.f(font_name="Calibri", font_color=BOARD["ink"]))
            r += 1
        if codes:
            r += 1
            ws.write_string(r, 0, "Code guide", self.f(font_name="Calibri", bold=True, font_color=BOARD["navy"]))
            r += 1
            for code in codes:
                ws.write_string(r, 0, code.code, self.f(font_name="Calibri", bold=True, font_color=BOARD["ink2"]))
                ws.write_string(r, 1, code.meaning, self.f(font_name="Calibri", font_color=BOARD["ink"]))
                r += 1
        return r + 1

    def section_sheet(self, s: Section) -> None:
        ws = self.wb.add_worksheet(_sheet_name(s.label, self.names))
        ws.set_tab_color(BOARD["gold"])
        r = self.detail_head(ws, s.label, s.empty_line if s.empty and s.empty_line else (s.summary or s.line), s.about)
        r = self.figures_block(ws, r, s)
        if s.standing and s.standing.parts:
            ws.write_string(r, 0, s.standing.label, self.f(font_name="Calibri", bold=True, font_color=BOARD["navy"]))
            r += 1
            for p in s.standing.parts:
                ws.write_string(r, 0, p.label, self.f(font_name="Calibri", font_color=BOARD["ink2"]))
                ws.write_number(r, 1, p.count, self.f(font_name="Calibri", num_format="#,##0", align="left"))
                r += 1
            r += 1
        if s.funnel:
            ws.write_string(r, 0, "Step by step (each a part of the one before)",
                            self.f(font_name="Calibri", bold=True, font_color=BOARD["navy"]))
            r += 1
            for step in s.funnel:
                ws.write_string(r, 0, step.label, self.f(font_name="Calibri", font_color=BOARD["ink2"]))
                ws.write_number(r, 1, step.count, self.f(font_name="Calibri", num_format="#,##0", align="left"))
                r += 1
            r += 1
        r = self.table_block(ws, r, s.table, empty_line=s.empty_line)
        for n in s.notes:
            ws.write_string(r, 0, n, self.f(font_name="Calibri", italic=True, font_color=BOARD["sub"]))
            r += 1
        ws.set_landscape()
        ws.set_paper(9)
        ws.fit_to_pages(1, 0)

    def extra_sheet(self, sh: Sheet) -> None:
        ws = self.wb.add_worksheet(_sheet_name(sh.title, self.names))
        ws.set_tab_color(BOARD["amber"] if sh.key in ("by_person", "login_history") else BOARD["navy"])
        if sh.login is not None:
            self.login_sheet(ws, sh)
        else:
            sentence = sh.about.what
            if sh.table is not None and sh.table.total_rows:
                sentence = f"{sh.about.what} {sh.table.total_rows:,} rows."
            r = self.detail_head(ws, sh.title, sentence, sh.about)
            self.table_block(ws, r, sh.table, empty_line="Nothing in this period.")
        ws.set_landscape()
        ws.set_paper(9)
        ws.fit_to_pages(1, 0)

    def login_sheet(self, ws, sh: Sheet) -> None:
        lh: LoginHistory = sh.login
        people = len(lh.groups)
        sentence = (f"{lh.total_rows:,} logins of {people:,} team members, {lh.dates_label}. {lh.kinds_label}.")
        r = self.detail_head(ws, sh.title, sentence, sh.about)
        if lh.note:
            ws.write_string(r, 0, lh.note, self.f(font_name="Calibri", italic=True, font_color=BOARD["sub"]))
            r += 1
        if lh.capped:
            ws.write_string(r, 0, f"Only the first {sum(len(g.rows) for g in lh.groups):,} login rows are listed; the "
                                  f"totals under each person still count all {lh.total_rows:,}.",
                            self.f(font_name="Calibri", bold=True, font_color=BOARD["amber_text"]))
            r += 1
        ws.write_string(r, 0, "Press + / − at the left to open or fold a person's logins.",
                        self.f(font_name="Calibri", italic=True, font_color=BOARD["sub"]))
        r += 2
        for k, v in lh.summary:
            ws.write_string(r, 0, str(k), self.f(font_name="Calibri", bold=True, font_color=BOARD["ink2"]))
            self.cell(ws, r, 1, v, None, "count", {"font_name": "Calibri", "align": "left"})
            r += 1
        r += 1
        cols = [Column("company", "Company", "text", "The company the person belongs to"),
                Column("person", "Team member", "text", "Full name; Deleted member when the account is gone"),
                Column("role", "Role", "text", "Candihub role"), *lh.columns]
        width = len(cols)
        head = r
        fmt = self.f(**_box(bg_color=BOARD["navy"], font_color="#ffffff", bold=True))
        for j, col in enumerate(cols):
            ws.write_string(r, j, col.label, fmt)
            self.note(ws, r, j, col.note or col.label)
        r += 1
        ws.outline_settings(True, True, True, False)
        company_fmt = self.f(**_box(bg_color=TONE["brand"][1], font_color=BOARD["navy"], bold=True, align="left"))
        product_fmt = self.f(**_box(font_color=BOARD["ink2"], align="left", italic=True))
        total_fmt = self.f(**_box(bg_color=BOARD["green_fill"], font_color=BOARD["green_text"], bold=True, align="left",
                                  bottom=2))
        none_fmt = self.f(**_box(font_color=BOARD["sub"], italic=True, align="left"))
        by_company: dict[str, list] = {}
        for g in lh.groups:
            by_company.setdefault(g.company, []).append(g)
        for company in sorted(by_company, key=str.casefold):
            groups = by_company[company]
            n = sum(g.total for g in groups)
            ws.merge_range(r, 0, r, width - 1, f"{company} · {len(groups):,} team members · {n:,} logins", company_fmt)
            r += 1
            for g in groups:
                for row in g.rows:
                    ws.set_row(r, None, None, {"level": 1, "hidden": True})
                    for j, v in enumerate([g.company, g.person, g.role]):
                        ws.write_string(r, j, v, self.f(**_box(align="left", text_wrap=False)))
                    for j, col in enumerate(lh.columns):
                        v = row[j] if j < len(row) else None
                        self.cell(ws, r, 3 + j, v, None, col.kind, _box(align="left", text_wrap=False))
                    r += 1
                first_summary = True
                if not g.rows and g.total == 0:
                    ws.merge_range(r, 0, r, width - 1, f"{g.person} · No logins in this period", none_fmt)
                    r += 1
                    continue
                for product, count in g.per_product:
                    opts = {"collapsed": True} if first_summary and g.rows else None
                    ws.set_row(r, None, None, opts)
                    first_summary = False
                    ws.write_string(r, 0, g.company, product_fmt)
                    ws.write_string(r, 1, g.person, product_fmt)
                    ws.merge_range(r, 2, r, width - 1, f"{product} — {_num_or0(count):,.0f} logins", product_fmt)
                    r += 1
                opts = {"collapsed": True} if first_summary and g.rows else None
                ws.set_row(r, None, None, opts)
                ws.write_string(r, 0, g.company, total_fmt)
                ws.write_string(r, 1, g.person, total_fmt)
                ws.merge_range(r, 2, r, width - 1, f"Total — {g.total:,} logins (all products)", total_fmt)
                r += 1
        if r > head + 1:
            ws.autofilter(head, 0, r - 1, width - 1)
        ws.set_column(0, 0, 30)
        ws.set_column(1, 1, 28)
        ws.set_column(2, 2, 14)
        for j, col in enumerate(lh.columns):
            ws.set_column(3 + j, 3 + j, 28 if col.kind == "datetime" else 18)
        r += 1
        self.guides(ws, r, cols, [])

    def close(self) -> bytes:
        self.wb.close()
        return self.buf.getvalue()


HOW_TO_READ = ("The Summary is the board: six tiles, six charts, then the tables that carry every figure. Each other "
               "sheet is one part of the report or one Excel breakdown, and opens with its About block. Every heading "
               "has a note (hover the red corner). Rates are shares of a whole, worked out as written in At a glance. "
               "A change is shown only against a real period before of the same length.")


def _num_or0(v: Any) -> float:
    return float(v) if _is_num(v) else 0.0


def render_xlsx(model: ReportModel) -> bytes:
    """The workbook as bytes: Summary, one sheet per section, then the extra sheets."""
    w = _Writer(model)
    w.summary()
    for s in model.sections:
        w.section_sheet(s)
    for sh in model.sheets:
        w.extra_sheet(sh)
    return w.close()


def sheet_titles(model: ReportModel) -> list[str]:
    """The tab names render_xlsx gives, in order (the page and the preview name their tabs the same way)."""
    taken: set[str] = set()
    names = [_sheet_name("Summary", taken)]
    names += [_sheet_name(s.label, taken) for s in model.sections]
    names += [_sheet_name(sh.title, taken) for sh in model.sheets]
    return names


__all__ = ["render_xlsx", "sheet_titles"]
