# featureos:scheduled-reports-module@1.0.10
"""Scheduled reports, the Excel file (B2), read back with zipfile and the XML itself (no spreadsheet library):
the Summary board's fixed grid, its twelve pictures, real sheets with notes, filters, typed numbers and the
login-history outline."""

from __future__ import annotations

import io
import re
import zipfile

import pytest

from app.reports import charts, xlsx
from app.reports.xlsx import render_xlsx, sheet_titles
from tests.reports_samples import sample_model


class Book:
    """The parts of an .xlsx a test needs, by sheet name."""

    def __init__(self, data: bytes) -> None:
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        assert self.zip.testzip() is None
        wb = self.read("xl/workbook.xml")
        rel_xml = self.read("xl/_rels/workbook.xml.rels")
        rels: dict[str, str] = {}
        for tag in re.findall(r"<Relationship [^>]+>", rel_xml):
            rels[re.search(r'Id="([^"]+)"', tag).group(1)] = re.search(r'Target="([^"]+)"', tag).group(1)
        self.names = [self.unescape(n) for n in re.findall(r'<sheet name="([^"]+)"', wb)]
        ids = re.findall(r'<sheet name="[^"]+" sheetId="\d+" r:id="(rId\d+)"', wb)
        self.paths = {n: "xl/" + rels[i].lstrip("/").removeprefix("xl/") for n, i in zip(self.names, ids)}
        self.strings = [self.unescape(re.sub(r"<[^>]+>", "", si))
                        for si in re.findall(r"<si>(.*?)</si>", self.read("xl/sharedStrings.xml"), re.S)]

    @staticmethod
    def unescape(s: str) -> str:
        return s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&amp;", "&")

    def read(self, name: str) -> str:
        return self.zip.read(name).decode("utf-8")

    def sheet(self, name: str) -> str:
        return self.read(self.paths[name])

    def rels_of(self, name: str) -> str:
        path = self.paths[name]
        rel = path.replace("worksheets/", "worksheets/_rels/") + ".rels"
        return self.read(rel) if rel in self.zip.namelist() else ""

    def cell(self, name: str, ref: str) -> str | float | None:
        m = re.search(rf'<c r="{ref}"([^>]*?)(?:/>|>(.*?)</c>)', self.sheet(name), re.S)
        if not m or not m.group(2):
            return None
        v = re.search(r"<v>(.*?)</v>", m.group(2))
        if v is None:
            return None
        return self.strings[int(v.group(1))] if 't="s"' in m.group(1) else float(v.group(1))

    def comments(self, name: str) -> list[str]:
        rels = self.rels_of(name)
        target = re.search(r'Target="\.\./(comments\d+\.xml)"', rels)
        if not target:
            return []
        return re.findall(r'<comment ref="(\w+)"', self.read("xl/" + target.group(1)))


@pytest.fixture(scope="module")
def platform() -> Book:
    return Book(render_xlsx(sample_model("platform")))


@pytest.fixture(scope="module")
def company() -> Book:
    return Book(render_xlsx(sample_model("company_many")))


# ------------------------------------------------------------------------------------------------ the Summary board
def test_sheet_order_and_names(platform, company):
    assert platform.names == ["Summary", "CVs received", "Jobs", "Match quality", "Team activity", "By job"]
    assert company.names[0] == "Summary" and company.names[-3:] == ["By company", "By person", "Login history"]
    assert platform.names == sheet_titles(sample_model("platform"))


def test_summary_grid(platform):
    s = platform.sheet("Summary")
    assert '<tabColor rgb="FF0B2A27"/>' in s
    assert 'showGridLines="0"' in s
    assert '<pane ySplit="2" topLeftCell="A3" activePane="bottomLeft" state="frozen"/>' in s
    widths = re.findall(r'<col min="(\d+)" max="(\d+)" width="([\d.]+)"', s)
    as_cols = {(int(a), int(b)): round(float(w)) for a, b, w in widths}
    assert as_cols == {(1, 1): 47, (2, 2): 27, (3, 8): 19, (9, 16): 17}      # 46 · 26 · 18.43 · 16 plus Excel's padding
    heights = dict(re.findall(r'<row r="(\d+)"[^>]*? ht="([\d.]+)"', s))
    assert float(heights["1"]) == pytest.approx(34, abs=0.5) and float(heights["2"]) == pytest.approx(20, abs=0.5)
    assert platform.cell("Summary", "A1") == "Candihub platform — Weekly hiring summary"
    assert platform.cell("Summary", "G1") == "Oversight: Needs attention"
    assert platform.cell("Summary", "A2").startswith("Covers: all companies")
    assert '<pageSetup paperSize="9"' in s and 'orientation="landscape"' in s and 'fitToHeight="0"' in s
    assert '<pageMargins left="0.5" right="0.5" top="0.6" bottom="0.6"' in s
    footer = re.search(r"<oddFooter>(.*?)</oddFooter>", s).group(1)
    assert footer.startswith("&amp;LCandihub — Candihub platform · Weekly hiring summary · Weekly · 10–16 Nov 2026")
    assert footer.endswith("&amp;RPage &amp;P of &amp;N")


def test_badge_only_on_track_board(company):
    assert company.cell("Summary", "G1") is None


def test_twelve_pictures_on_the_summary(platform):
    drawing = re.search(r'Target="\.\./drawings/(drawing\d+\.xml)"', platform.rels_of("Summary")).group(1)
    xml = platform.read("xl/drawings/" + drawing)
    assert xml.count("<xdr:pic>") == 12
    media = [n for n in platform.zip.namelist() if n.startswith("xl/media/")]
    assert len(media) == 12 and all(platform.zip.read(n)[:8] == b"\x89PNG\r\n\x1a\n" for n in media)
    # the six tiles sit on row 4 (zero-based 3); the charts on rows 11 and 27 (zero-based 10 and 26)
    rows = [int(r) for r in re.findall(r"<xdr:from><xdr:col>\d+</xdr:col><xdr:colOff>\d+</xdr:colOff><xdr:row>(\d+)", xml)]
    assert rows.count(3) == 6 and rows.count(10) == 3 and rows.count(26) == 3


def test_board_falls_back_to_cells_when_pictures_fail(monkeypatch):
    monkeypatch.setattr(charts, "png", lambda svg: None)
    monkeypatch.setattr(xlsx.charts, "png", lambda svg: None, raising=False)
    book = Book(render_xlsx(sample_model("platform")))
    assert not [n for n in book.zip.namelist() if n.startswith("xl/media/")]
    labels = {t.label for t in sample_model("platform").board.tiles}
    texts = [v for v in book.strings]
    assert labels <= {t.strip() for t in texts} or all(any(lbl in t for t in texts) for lbl in labels)


def test_summary_tables_start_below_the_picture_area(platform):
    s = platform.sheet("Summary")
    used = sorted({int(r) for r in re.findall(r'<c r="[A-Z]+(\d+)"[^>]*>(?:<v>|<is>)', s)})
    assert [r for r in used if 3 <= r <= 43] == []          # rows 3-43 belong to the pictures and the gap
    assert used[-1] > 44


# ------------------------------------------------------------------------------------------------ detail sheets
def test_detail_sheet_is_a_real_table(platform):
    s = platform.sheet("Jobs")
    assert "<pane" not in s                                    # no frozen pane on detail sheets
    assert re.search(r'<autoFilter ref="A\d+:H\d+"/>', s)
    assert platform.cell("Jobs", "A1") == "Jobs"
    # numbers are typed: counts and rates are numeric cells, dates are serials with a date format
    typed = re.findall(r'<c r="([A-Z])(\d+)" s="\d+"><v>([\d.]+)</v></c>', s)
    assert {c for c, _, _ in typed} >= {"C", "D", "E", "F", "H"}
    styles = platform.read("xl/styles.xml")
    for code in ("0%", "#,##0", "ddd d mmm yyyy", "[h]&quot; h &quot;mm&quot; min&quot;"):
        assert f'formatCode="{code}"' in styles
    assert "—" in platform.strings                             # an unknown value is a dash, never zero


def test_headings_carry_notes(platform):
    refs = platform.comments("Jobs")
    header_row = re.search(r'<autoFilter ref="A(\d+):', platform.sheet("Jobs")).group(1)
    assert {f"{c}{header_row}" for c in "ABCDEFGH"} <= set(refs)
    authors = re.findall(r"<author>(.*?)</author>", platform.read("xl/comments1.xml"))
    assert authors == ["Candihub"]


def test_sheet_names_are_safe_and_unique():
    taken: set[str] = set()
    names = [xlsx._sheet_name(t, taken) for t in ("By job", "By job", "a/b:c*d?[e]\\f", "x" * 60)]
    assert names[0] == "By job" and names[1] == "By job (2)"
    assert not re.search(r"[\[\]:*?/\\]", names[2])
    assert all(len(n) <= 31 for n in names) and len(set(names)) == 4


def test_login_history_outline(company):
    s = company.sheet("Login history")
    assert 'outlineLevelRow="1"' in s
    hidden = [r for r in re.findall(r'<row [^>]*>', s) if 'outlineLevel="1"' in r and 'hidden="1"' in r]
    assert hidden                                               # logins fold under their person
    assert re.search(r'<row [^>]*collapsed="1"', s)              # and the summary row below says so
    assert re.search(r"<autoFilter ", s)
    assert "<pane" not in s
    assert any(t.startswith("Total — ") and t.endswith("logins (all products)") for t in company.strings)


def test_large_workbook_has_every_row():
    m = sample_model("large", big=1200)
    book = Book(render_xlsx(m))
    rows = re.findall(r'<row r="(\d+)"', book.sheet("By job"))
    assert len(rows) >= 1200
    assert len(book.zip.read(book.paths["By job"])) > 100_000


def test_escaping_and_no_formulas():
    book = Book(render_xlsx(sample_model("company_many")))
    assert any("Beta & Sons <Talent>" in t for t in book.strings)
    for name in book.names:
        assert "<f>" not in book.sheet(name)                    # text that starts with "=" stays text
