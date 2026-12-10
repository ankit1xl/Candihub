# featureos:scheduled-reports-module@1.0.10
"""The Summary board's twelve pictures: six tiles and six charts, drawn as SVG by this module and rasterised to PNG
at 2× by PyMuPDF (parts 77-79, 162).

* The SVG names ``Helvetica``: MuPDF draws it with its built-in Helvetica-metric face (inside the pinned wheel, never
  the server's fonts). Labels are fitted with the bundled Liberation Sans, which has the same metrics, so a label
  that does not fit ends in "…" and never runs over its neighbour.
* Every label is escaped. No number is invented: an empty payload draws its calm ``empty_text`` (or a pale ring for
  the donut), never NaN and never a blank frame.
* ``png`` returns None when a picture cannot be drawn; the workbook then writes the same figures as cells
  (``chart_cells`` / ``tile_cells``) — a picture never fails the workbook.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any
from xml.sax.saxutils import escape as _xml_escape

from app.reports.model import BoardChart, BoardTile
from app.reports.palette import BOARD, FONT_BOLD, FONT_REGULAR, FUNNEL_STEPS, TONE

TILE_W, TILE_H = 204, 112
CHART_W, CHART_H = 414, 300
FACE = "Helvetica, Arial, sans-serif"
ELLIPSIS = "…"


# ---------------------------------------------------------------- text
@lru_cache(maxsize=2)
def _font(bold: bool):
    import pymupdf

    return pymupdf.Font(fontfile=str(FONT_BOLD if bold else FONT_REGULAR))


def text_width(text: str, size: float, bold: bool = False) -> float:
    try:
        return _font(bold).text_length(text, fontsize=size)
    except Exception:  # noqa: BLE001 - a metric failure must not stop a picture; estimate instead
        return len(text) * size * 0.55


def fit(text: str, size: float, width: float, bold: bool = False) -> str:
    """The text, or as many whole words as fit followed by "…"; a single long word is cut with "…" after it."""
    text = " ".join(str(text if text is not None else "").split())
    if text_width(text, size, bold) <= width:
        return text
    words = text.split(" ")
    while len(words) > 1:
        words.pop()
        candidate = " ".join(words).rstrip(" ,;:·–—-") + ELLIPSIS
        if text_width(candidate, size, bold) <= width:
            return candidate
    word = words[0] if words else ""
    while word and text_width(word + ELLIPSIS, size, bold) > width:
        word = word[:-1]
    return (word + ELLIPSIS) if word else ELLIPSIS


def esc(text: Any) -> str:
    return _xml_escape(str(text if text is not None else ""), {'"': "&quot;"})


def _t(x: float, y: float, text: str, size: float, colour: str, *, bold: bool = False, anchor: str = "start",
       width: float | None = None) -> str:
    if width is not None:
        text = fit(text, size, width, bold)
    weight = ' font-weight="bold"' if bold else ""
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FACE}" font-size="{size}"{weight} fill="{colour}" '
            f'text-anchor="{anchor}">{esc(text)}</text>')


def _rect(x: float, y: float, w: float, h: float, fill: str, *, stroke: str | None = None, rx: float = 0) -> str:
    s = f' stroke="{stroke}" stroke-width="1"' if stroke else ""
    r = f' rx="{rx}"' if rx else ""
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 0):.1f}" height="{max(h, 0):.1f}" fill="{fill}"{s}{r}/>'


def _line(x1: float, y1: float, x2: float, y2: float, colour: str, width: float = 1) -> str:
    return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{colour}" stroke-width="{width}"/>'


def _dashed_v(x: float, y1: float, y2: float, colour: str) -> str:
    """A dashed vertical rule drawn as short segments (MuPDF's SVG reader ignores stroke-dasharray)."""
    out, y = [], y1
    while y < y2:
        out.append(_line(x, y, x, min(y + 4, y2), colour, 1.5))
        y += 7
    return "".join(out)


def _svg(w: int, h: int, body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'{body}</svg>')


def _num(v: Any) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return f if math.isfinite(f) else 0.0


def _count(v: Any) -> str:
    return f"{int(round(_num(v))):,}"


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{round(_num(v) * 100)}%"


# ---------------------------------------------------------------- tiles
def tile_svg(t: BoardTile) -> str:
    """204 × 112: card ground and line, a 4 px accent bar in the tile's tone, label, figure, two lines (part 77)."""
    accent, _fill, _text = TONE.get(t.tone, TONE["slate"])
    figure_colour = BOARD["navy"] if t.tone in ("slate", "grey", "brand") else accent
    line2 = BOARD["red"] if t.line2_warning else BOARD["sub"]
    w = TILE_W - 17 - 8
    body = (_rect(0.5, 0.5, TILE_W - 1, TILE_H - 1, BOARD["card"], stroke=BOARD["card_line"])
            + _rect(0.5, 0.5, 4, TILE_H - 1, accent)
            + _t(17, 23, (t.label or "").upper(), 10, BOARD["ink2"], bold=True, width=w)
            + _t(17, 57, t.display or "—", 27, figure_colour, bold=True, width=w)
            + _t(17, 78, t.line1, 10.5, BOARD["ink2"], width=w)
            + _t(17, 98, t.line2, 10, line2, width=w))
    return _svg(TILE_W, TILE_H, body)


def tile_cells(t: BoardTile) -> list[str]:
    """The same figures as cells, for a tile whose picture could not be drawn."""
    return [t.label, t.display or "—", t.line1, t.line2]


# ---------------------------------------------------------------- charts
def _frame(c: BoardChart, right: float = 0) -> str:
    """The white frame, the title and the subtitle; ``right`` keeps room for the values written top-right."""
    return (_rect(0.5, 0.5, CHART_W - 1, CHART_H - 1, BOARD["white"], stroke=BOARD["card_line"])
            + _t(16, 29, c.title, 14, BOARD["navy"], bold=True, width=CHART_W - 32 - right)
            + _t(16, 46, c.subtitle, 10.5, BOARD["sub"], width=CHART_W - 32 - right))


def _calm(text: str | None, y: float = 172) -> str:
    return _t(CHART_W / 2, y, text or "Nothing in this period yet.", 12, BOARD["sub"], anchor="middle",
              width=CHART_W - 40)


def _tone(tone: str | None) -> str:
    return TONE.get(tone or "slate", TONE["slate"])[0] if tone != "grey" else BOARD["light"]


def _arc(cx: float, cy: float, r1: float, r2: float, a0: float, a1: float) -> str:
    """A ring slice from angle a0 to a1 (radians, clockwise from twelve)."""
    if a1 - a0 >= 2 * math.pi - 1e-6:
        a1 = a0 + 2 * math.pi - 1e-4
    large = 1 if a1 - a0 > math.pi else 0

    def pt(r: float, a: float) -> tuple[float, float]:
        return cx + r * math.sin(a), cy - r * math.cos(a)

    x0, y0 = pt(r1, a0)
    x1, y1 = pt(r1, a1)
    x2, y2 = pt(r2, a1)
    x3, y3 = pt(r2, a0)
    return (f'M{x0:.2f} {y0:.2f} A{r1} {r1} 0 {large} 1 {x1:.2f} {y1:.2f} L{x2:.2f} {y2:.2f} '
            f'A{r2} {r2} 0 {large} 0 {x3:.2f} {y3:.2f} Z')


def _donut(slices: list[dict], centre: dict | None, overdue: dict | None, empty_text: str | None) -> str:
    cx, cy, r1, r2 = 110, 172, 90, 62
    total = sum(_num(s.get("count")) for s in slices)
    out = []
    ring = (r1 + r2) / 2
    if total <= 0:
        out.append(f'<circle cx="{cx}" cy="{cy}" r="{ring}" fill="none" stroke="{BOARD["pale"]}" stroke-width="{r1 - r2}"/>')
        out.append(_t(cx, cy + 6, "—", 22, BOARD["navy"], bold=True, anchor="middle"))
        out.append(_t(218 + 80, 172, empty_text or "Nothing in this period yet.", 11.5, BOARD["sub"], anchor="middle",
                      width=180))
        return "".join(out)
    a = 0.0
    for s in slices:
        n = _num(s.get("count"))
        if n <= 0:
            continue
        b = a + 2 * math.pi * n / total
        if n >= total:   # one slice is the whole ring
            out.append(f'<circle cx="{cx}" cy="{cy}" r="{ring}" fill="none" stroke="{_tone(s.get("tone"))}" '
                       f'stroke-width="{r1 - r2}"/>')
        else:
            out.append(f'<path d="{_arc(cx, cy, r1, r2, a, b)}" fill="{_tone(s.get("tone"))}"/>')
        a = b
    if centre:
        out.append(_t(cx, cy + 4, centre.get("display") or "—", 24, BOARD["navy"], bold=True, anchor="middle", width=110))
        out.append(_t(cx, cy + 22, centre.get("word") or "", 11, BOARD["ink2"], anchor="middle", width=110))
    legend = [(s.get("label"), _num(s.get("count")), _tone(s.get("tone"))) for s in slices]
    if overdue:
        legend.append((overdue.get("label") or "Overdue, any status", _num(overdue.get("count")), BOARD["red"]))
    for i, (label, n, colour) in enumerate(legend[:5]):
        y = 106 + 40 * i
        out.append(_rect(218, y - 9, 10, 10, colour))
        out.append(_t(234, y, label, 11.5, BOARD["ink"], width=CHART_W - 234 - 12))
        share = f" · {round(100 * n / total)}%" if total else ""
        out.append(_t(234, y + 16, f"{_count(n)}{share}", 10.5, BOARD["sub"], width=CHART_W - 234 - 12))
    return "".join(out)


def _funnel(steps: list[dict], drop: dict | None, empty_text: str | None) -> str:
    first = _num(steps[0].get("count")) if steps else 0
    if not steps or first <= 0:
        return _calm(empty_text)
    out = []
    for i, s in enumerate(steps[:5]):
        y = 80 + 40 * i
        n = _num(s.get("count"))
        out.append(_t(16, y + 15, s.get("label"), 11, BOARD["ink"], width=102))
        out.append(_rect(122, y, 158, 21, BOARD["track"]))
        out.append(_rect(122, y, 158 * min(n / first, 1.0), 21, FUNNEL_STEPS[min(i, len(FUNNEL_STEPS) - 1)]))
        out.append(_t(288, y + 15, _count(n), 12, BOARD["navy"], bold=True))
        share = s.get("share_display")
        if share:
            out.append(_t(288 + text_width(_count(n), 12, True) + 6, y + 15, share, 10.5, BOARD["sub"], width=60))
    if drop and isinstance(drop.get("index"), int) and 0 <= drop["index"] < min(len(steps), 5):
        y = 80 + 40 * drop["index"]
        out.append(f'<path d="M392 {y + 4} L404 {y + 4} L398 {y + 16} Z" fill="{BOARD["red"]}"/>')
        out.append(_t(16, 287, drop.get("text") or "", 11, BOARD["red"], bold=True, width=CHART_W - 32))
    return "".join(out)


def _by_group(groups: list[dict], target: float | None, labels: list[str] | None, empty_text: str | None) -> str:
    if not groups:
        return _calm(empty_text or "Nothing to compare yet.")
    axis, scale = 126, 230
    out = [_line(axis, 62, axis, 252, BOARD["light"])]
    tx = axis + scale * (_num(target) if target is not None else 0.88)
    out.append(_dashed_v(tx, 62, 252, BOARD["green"]))
    out.append(_t(tx, 59, f"Target {_pct(target if target is not None else 0.88)}", 9.5, BOARD["green"], anchor="middle"))
    rows = groups[:6]
    step = 190 / max(len(rows), 1)
    for i, g in enumerate(rows):
        y = 66 + step * i + (step - 24) / 2
        out.append(_t(16, y + 15, g.get("label"), 10.5, BOARD["ink"], width=104))
        for j, (key, note, colour) in enumerate((("rate_a", "note_a", BOARD["navy"]), ("rate_b", "note_b", BOARD["gold"]))):
            v = g.get(key)
            by = y + j * 12
            if v is None:
                out.append(_t(axis + 4, by + 9, g.get(note) or "nothing to divide yet", 9, BOARD["sub"], width=scale - 8))
            else:
                out.append(_rect(axis, by, scale * max(0.0, min(_num(v), 1.0)), 10, colour))
        od = g.get("overdue")
        if od is not None:
            red = _num(od) > 0
            out.append(_t(400, y + 15, _count(od), 11, BOARD["red"] if red else BOARD["sub"], bold=red, anchor="end"))
    if labels and len(labels) >= 2:
        out.append(_rect(16, 272, 9, 9, BOARD["navy"]) + _t(30, 280, labels[0], 10, BOARD["ink2"], width=150))
        out.append(_rect(190, 272, 9, 9, BOARD["gold"]) + _t(204, 280, labels[1], 10, BOARD["ink2"], width=120))
    out.append(_t(400, 280, "overdue", 9.5, BOARD["sub"], anchor="end"))
    return "".join(out)


def _weeks(weeks: list[dict], bar_labels: list[str], line_labels: list[str], last: dict | None,
           empty_text: str | None, bars: tuple[str, str] = (BOARD["gold_light"], BOARD["gold"])) -> str:
    if not weeks:
        return _calm(empty_text)
    x0, x1, y0, y1 = 40, 370, 62, 246
    top = max([_num(w.get("bar1")) for w in weeks] + [_num(w.get("bar2")) for w in weeks] + [0])
    out = [_line(x0, y1, x1, y1, BOARD["light"])]
    if top <= 0 and all(w.get("line_a") is None and w.get("line_b") is None for w in weeks):
        out.append(_calm(empty_text or "Nothing in the last 8 weeks.", 150))
    scale_top = top if top > 0 else 1
    if top > 0:
        out.append(_t(x0 - 4, y0 + 4, _count(top), 9, BOARD["sub"], anchor="end"))
    out.append(_t(x0 - 4, y1, "0", 9, BOARD["sub"], anchor="end"))
    if any(w.get("line_a") is not None or w.get("line_b") is not None for w in weeks):
        out.append(_t(x1 + 4, y0 + 4, "100%", 9, BOARD["sub"]))
    slot = (x1 - x0) / len(weeks)
    pts_a, pts_b = [], []
    for i, w in enumerate(weeks):
        cx = x0 + slot * i + slot / 2
        for j, (key, colour) in enumerate((("bar1", bars[0]), ("bar2", bars[1]))):
            h = (y1 - y0) * _num(w.get(key)) / scale_top
            out.append(_rect(cx - 13 + j * 13, y1 - h, 13, h, colour))
        out.append(_t(cx, y1 + 14, w.get("label"), 9, BOARD["ink2"], anchor="middle", width=slot))
        for key, pts in (("line_a", pts_a), ("line_b", pts_b)):
            v = w.get(key)
            if v is not None:
                pts.append(f"{cx:.1f},{y1 - (y1 - y0) * max(0.0, min(_num(v), 1.0)):.1f}")
    for pts, colour in ((pts_a, BOARD["navy"]), (pts_b, BOARD["green"])):
        if len(pts) >= 2:
            out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{colour}" stroke-width="2"/>')
        for p in pts:
            x, y = p.split(",")
            out.append(f'<circle cx="{x}" cy="{y}" r="2.5" fill="{colour}"/>')
    if last and (last.get("a") or last.get("b")):
        out.append(_t(CHART_W - 16, 29, last.get("a") or "", 10.5, BOARD["navy"], bold=True, anchor="end", width=150))
        out.append(_t(CHART_W - 16, 46, last.get("b") or "", 10.5, BOARD["green"], bold=True, anchor="end", width=150))
    legend = [(bar_labels[0] if bar_labels else "", bars[0]), (bar_labels[1] if len(bar_labels) > 1 else "", bars[1]),
              (line_labels[0] if line_labels else "", BOARD["navy"]), (line_labels[1] if len(line_labels) > 1 else "", BOARD["green"])]
    x = 16
    for label, colour in legend:
        if not label:
            continue
        out.append(_rect(x, 279, 9, 9, colour))
        label = fit(label, 10, 80)
        out.append(_t(x + 13, 287, label, 10, BOARD["ink2"]))
        x += 13 + text_width(label, 10) + 14
    return "".join(out)


def _how_late(buckets: list[str], a: list | None, b: list | None, labels: list[str] | None) -> str:
    buckets = buckets or ["1–7 days", "8–30 days", "31–60 days", "Over 60 days"]
    series = [(s, colour) for s, colour in ((a, BOARD["red"]), (b, BOARD["amber"])) if s is not None]
    if not series:
        series = [([0] * len(buckets), BOARD["amber"])]
    top = max([_num(v) for s, _ in series for v in s] + [0]) or 1
    base, height = 246, 160
    out = [_line(24, base, CHART_W - 24, base, BOARD["light"])]
    slot = (CHART_W - 48) / len(buckets)
    for i, label in enumerate(buckets):
        cx = 24 + slot * i + slot / 2
        width_all = 28 * len(series) + 4 * (len(series) - 1)
        for j, (s, colour) in enumerate(series):
            v = _num(s[i]) if i < len(s) else 0
            h = height * v / top
            x = cx - width_all / 2 + j * 32
            if v > 0:
                out.append(_rect(x, base - h, 28, h, colour))
                out.append(_t(x + 14, base - h - 5, _count(v), 11, colour, bold=True, anchor="middle"))
            else:
                out.append(_t(x + 14, base - 5, "0", 11, BOARD["sub"], anchor="middle"))
        out.append(_t(cx, base + 16, label, 10, BOARD["ink2"], anchor="middle", width=slot - 4))
    if labels:
        x = 16
        for label, (_s, colour) in zip(labels, series):
            out.append(_rect(x, 279, 9, 9, colour) + _t(x + 13, 287, label, 10, BOARD["ink2"], width=150))
            x += 180
    return "".join(out)


def _by_type(types: list[dict], legend: list[str], empty_text: str | None) -> str:
    if not types:
        return _calm(empty_text or "Nothing in this period yet.")
    keys = (("passed", BOARD["green"]), ("unchecked", BOARD["bluegrey"]), ("failed", BOARD["amber"]),
            ("not_started", BOARD["pale"]))
    largest = max(sum(_num(t.get(k)) for k, _ in keys) for t in types) or 1
    rows = types[:6]
    step = min(36, 190 / max(len(rows), 1))
    out = []
    for i, t in enumerate(rows):
        y = 66 + step * i
        out.append(_t(16, y + 14, t.get("label"), 11, BOARD["ink"], width=146))
        x = 166
        for k, colour in keys:
            w = 160 * _num(t.get(k)) / largest
            if w > 0:
                out.append(_rect(x, y + 2, w, 16, colour))
                x += w
        od = _num(t.get("overdue"))
        out.append(_t(400, y + 14, f"{_count(od)} overdue", 10, BOARD["red"] if od > 0 else BOARD["sub"],
                      bold=od > 0, anchor="end"))
    x, y = 16, 266
    for label, (_k, colour) in zip(legend or [], keys):
        label = fit(label, 10, 150)
        wdt = 13 + text_width(label, 10) + 14
        if x + wdt > CHART_W - 16:
            x, y = 16, y + 16
        out.append(_rect(x, y - 8, 9, 9, colour) + _t(x + 13, y, label, 10, BOARD["ink2"]))
        x += wdt
    return "".join(out)


def _rows_bars(rows: list[dict], *, value: str, total: str | None, colour: str, empty_text: str | None,
               suffix: str = "") -> str:
    """One horizontal bar per row (company charts): the value, against a total track where there is one."""
    shown = [r for r in rows if _num(r.get(value)) > 0 or (total and _num(r.get(total)) > 0)]
    if not shown:
        return _calm(empty_text)
    rows = sorted(shown, key=lambda r: -_num(r.get(total or value)))[:7]
    top = max(_num(r.get(total or value)) for r in rows) or 1
    step = min(30, 200 / len(rows))
    out = []
    for i, r in enumerate(rows):
        y = 64 + step * i
        out.append(_t(16, y + 13, r.get("label"), 10.5, BOARD["ink"], width=128))
        if total:
            out.append(_rect(150, y + 2, 190 * _num(r.get(total)) / top, 14, BOARD["track"], stroke=BOARD["card_line"]))
        out.append(_rect(150, y + 2, 190 * _num(r.get(value)) / top, 14, colour))
        label = f"{_count(r.get(value))} of {_count(r.get(total))}" if total else f"{_count(r.get(value))}{suffix}"
        out.append(_t(400, y + 13, label, 10.5, BOARD["navy"], bold=True, anchor="end", width=58))
    if len(shown) > len(rows):
        out.append(_t(16, 287, f"Top {len(rows)} of {len(shown)}", 10, BOARD["sub"]))
    return "".join(out)


def _paired_weeks(weeks: list[dict], empty_text: str | None) -> str:
    if not weeks or all(_num(w.get("joined")) <= 0 and _num(w.get("left")) <= 0 for w in weeks):
        return _calm(empty_text or "Nobody joined or was switched off in these weeks.")
    return _weeks([{"label": w.get("label"), "bar1": w.get("joined"), "bar2": w.get("left")} for w in weeks],
                  ["Joined", "Switched off"], [], None, empty_text, bars=(BOARD["green"], BOARD["red"]))


def chart_svg(c: BoardChart) -> str:
    """414 × 300: frame, title, subtitle, then the kind's drawing (part 78; company kinds part 162)."""
    d = c.data or {}
    e = d.get("empty_text")
    kind = c.kind
    if kind == "donut":
        body = _donut(d.get("slices") or [], d.get("centre"), d.get("overdue"), e)
    elif kind == "people_standing":
        parts = d.get("parts") or []
        total = sum(_num(p.get("count")) for p in parts)
        centre = {"display": _count(total), "word": "people"} if total else None
        body = _donut(parts, centre, None, e)
    elif kind == "funnel":
        body = _funnel(d.get("steps") or [], d.get("drop"), e)
    elif kind == "by_group":
        body = _by_group(d.get("groups") or [], d.get("target"), d.get("labels"), e)
    elif kind == "weeks":
        body = _weeks(d.get("weeks") or [], d.get("bar_labels") or [], d.get("line_labels") or [], d.get("last"), e)
    elif kind == "how_late":
        body = _how_late(d.get("buckets") or [], d.get("track_a"), d.get("track_b"), d.get("labels"))
    elif kind == "by_type":
        body = _by_type(d.get("types") or [], d.get("legend") or [], e)
    elif kind == "activity_by_company":
        body = _rows_bars(d.get("rows") or [], value="active", total="total", colour=BOARD["green"], empty_text=e)
    elif kind == "joined_left":
        body = _paired_weeks(d.get("weeks") or [], e)
    elif kind == "quiet_by_company":
        body = _rows_bars(d.get("rows") or [], value="count", total=None, colour=BOARD["amber"], empty_text=e)
    elif kind in ("cvs_by_source", "products"):
        body = _rows_bars(d.get("rows") or [], value="count", total=None, colour=BOARD["gold"], empty_text=e)
    else:   # jobs_open, coming_up and any kind added later: one bar per row
        body = _rows_bars(d.get("rows") or [], value="count", total=None, colour=BOARD["navy"], empty_text=e)
    right = 0.0
    if kind == "weeks" and d.get("last"):
        right = max(text_width(str(d["last"].get(k) or ""), 10.5, True) for k in ("a", "b")) + 12
    return _svg(CHART_W, CHART_H, _frame(c, min(right, 170)) + body)


def chart_cells(c: BoardChart) -> list[list[Any]]:
    """The chart's figures as rows of cells (label, numbers…), for when its picture cannot be drawn (part 79), and
    as the alt text of the page's picture."""
    d = c.data or {}
    rows: list[list[Any]] = []
    if c.kind in ("donut", "people_standing"):
        rows = [[s.get("label"), s.get("count")] for s in (d.get("slices") or d.get("parts") or [])]
        if d.get("overdue"):
            rows.append([d["overdue"].get("label"), d["overdue"].get("count")])
    elif c.kind == "funnel":
        rows = [[s.get("label"), s.get("count"), s.get("share_display")] for s in d.get("steps") or []]
        if d.get("drop"):
            rows.append([d["drop"].get("text")])
    elif c.kind == "by_group":
        rows = [[g.get("label"), _pct(g.get("rate_a")) if g.get("rate_a") is not None else (g.get("note_a") or "—"),
                 _pct(g.get("rate_b")) if g.get("rate_b") is not None else (g.get("note_b") or "—"), g.get("overdue")]
                for g in d.get("groups") or []]
    elif c.kind == "weeks":
        rows = [[w.get("label"), w.get("bar1"), w.get("bar2"), _pct(w.get("line_a")), _pct(w.get("line_b"))]
                for w in d.get("weeks") or []]
    elif c.kind == "how_late":
        a, b = d.get("track_a"), d.get("track_b")
        rows = [[bucket, *([a[i]] if a else []), *([b[i]] if b else [])] for i, bucket in enumerate(d.get("buckets") or [])]
    elif c.kind == "by_type":
        rows = [[t.get("label"), t.get("passed"), t.get("unchecked"), t.get("failed"), t.get("not_started"),
                 t.get("overdue")] for t in d.get("types") or []]
    elif c.kind == "joined_left":
        rows = [[w.get("label"), w.get("joined"), w.get("left")] for w in d.get("weeks") or []]
    elif c.kind == "activity_by_company":
        rows = [[r.get("label"), r.get("active"), r.get("total")] for r in d.get("rows") or []]
    else:
        rows = [[r.get("label"), r.get("count")] for r in d.get("rows") or []]
    if not rows:
        rows = [[d.get("empty_text") or "Nothing in this period yet."]]
    return rows


def png(svg: str) -> bytes | None:
    """The SVG as a PNG at 2×, or None when it cannot be drawn (the caller writes the figures as cells instead)."""
    try:
        import pymupdf

        doc = pymupdf.open(stream=svg.encode("utf-8"), filetype="svg")
        try:
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
            data = pix.tobytes("png")
        finally:
            doc.close()
        return data if data else None
    except Exception:  # noqa: BLE001 - part 79: a picture never fails the workbook
        return None
