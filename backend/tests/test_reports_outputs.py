# featureos:scheduled-reports-module@1.0.10
"""Scheduled reports, outputs (B2): words, subjects, file names, the chart pictures and the PDF read back with
PyMuPDF — pages, text, fonts, the header and footer on every page, repeated table headers, and privacy."""

from __future__ import annotations

import re
from datetime import datetime, timezone

import pymupdf
import pytest

from app.reports import charts
from app.reports.email import EmailLinks, render_email
from app.reports.model import Formats, ReportDefinition, ScheduleDef
from app.reports.page import PageLinks, render_page, render_workbook_html
from app.reports.pdf import render_pdf
from app.reports.subject import cadence_notice, file_names, follow_cadence, slug, subject_for
from app.reports.words import clock, formats_words, ordinal, schedule_words, summary_line
from app.reports.xlsx import render_xlsx
from tests.reports_samples import WEEK, sample_model

SEND_AT = datetime(2026, 11, 17, 3, 30, tzinfo=timezone.utc)          # 9:00 AM in Asia/Kolkata
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


# ------------------------------------------------------------------------------------------------ words
def test_clock_and_ordinals():
    assert [clock(x) for x in ("09:00", "00:15", "12:30", "23:45")] == ["9:00 AM", "12:15 AM", "12:30 PM", "11:45 PM"]
    assert [ordinal(n) for n in (1, 2, 3, 11, 12, 13, 21, 22, 31)] == [
        "1st", "2nd", "3rd", "11th", "12th", "13th", "21st", "22nd", "31st"]


@pytest.mark.parametrize("schedule, words", [
    (ScheduleDef("daily", [1, 2, 3, 4, 5], 1, "09:00", "Asia/Kolkata"), "Every weekday at 9:00 AM, Asia/Kolkata time"),
    (ScheduleDef("daily", [1, 2, 3, 4, 5, 6, 7], 1, "18:30", "UTC"), "Every day at 6:30 PM, UTC time"),
    (ScheduleDef("daily", [1, 3], 1, "09:00", "UTC"), "Every Monday and Wednesday at 9:00 AM, UTC time"),
    (ScheduleDef("weekly", [1], 1, "09:00", "Asia/Kolkata"), "Every Monday at 9:00 AM, Asia/Kolkata time"),
    (ScheduleDef("monthly", [1], 31, "08:00", "Europe/London"),
     "Every month on the 31st (the last day in shorter months) at 8:00 AM, Europe/London time"),
    (ScheduleDef("monthly", [1], 5, "08:00", "Europe/London"), "Every month on the 5th at 8:00 AM, Europe/London time"),
])
def test_schedule_words(schedule, words):
    assert schedule_words(schedule) == words


def test_formats_and_summary_line():
    assert formats_words(True, True) == "PDF + Excel"
    assert formats_words(True, False) == "PDF"
    d = ReportDefinition(name="x", parts=["a", "b"], mode="companies", formats=Formats(True, True, True))
    line = summary_line(d, owner_name="Asha Verma", by_you=True, companies=2, people_picked=3)
    assert line.startswith("2 parts") and "2 companies" in line and "3 people picked" in line
    assert line.endswith("PDF + Excel attached · by you")
    line = summary_line(ReportDefinition(name="x", formats=Formats(True, False, False)), owner_name="Asha Verma",
                        by_you=False, companies=0, people_picked=0)
    assert line == "No parts · PDF as a link · by Asha Verma"


# ------------------------------------------------------------------------------------------------ subject and file names
def _definition(**kw) -> ReportDefinition:
    return ReportDefinition(schedule=ScheduleDef("weekly", [1], 1, "09:00", "Asia/Kolkata"), **kw)


def test_subject_carries_period_and_local_time():
    s = subject_for(_definition(name="Weekly hiring summary"), period=WEEK, send_at=SEND_AT, single_company=None,
                    test=False)
    assert s.text == "Weekly hiring summary – 10–16 Nov 2026 – 9:00 AM"
    assert s.people_will_see == s.text and s.notes == [] and s.cadence_notice is None


def test_subject_typed_subject_wins_and_test_prefix():
    s = subject_for(_definition(name="Team", subject="  Hiring\nnumbers "), period=WEEK, send_at=SEND_AT,
                    single_company=None, test=True)
    assert s.text == "[Test] Hiring numbers – 10–16 Nov 2026 – 9:00 AM"
    assert s.people_will_see == "Hiring numbers – 10–16 Nov 2026 – 9:00 AM"


def test_subject_follows_cadence_and_says_so():
    d = _definition(name="Monthly DAILY report", subject="")
    s = subject_for(d, period=WEEK, send_at=SEND_AT, single_company=None, test=False)
    assert s.text.startswith("Weekly WEEKLY report – ")
    assert s.cadence_notice == 'Changed to "Weekly" in the name to match the schedule.'
    assert follow_cadence("dailyness daily", "monthly") == "dailyness monthly"     # whole words only
    assert cadence_notice("Weekly report", "", "weekly") is None


def test_subject_single_company_in_front_once():
    s = subject_for(_definition(name="Weekly team activity"), period=WEEK, send_at=SEND_AT,
                    single_company="Acme Hiring Pvt Ltd", test=False)
    assert s.text.startswith("Acme Hiring Pvt Ltd · Weekly team activity – ")
    assert s.notes and "exactly one company" in s.notes[0]
    s = subject_for(_definition(name="Acme Hiring Pvt Ltd weekly"), period=WEEK, send_at=SEND_AT,
                    single_company="acme hiring pvt ltd", test=False)
    assert s.text.count("Acme Hiring") == 1 and "already" in s.notes[0]


def test_file_names():
    assert file_names(sample_model("platform")) == ("weekly-hiring-summary-2026-11-10.pdf",
                                                    "weekly-hiring-summary-2026-11-10.xlsx")
    pdf, xlsx = file_names(sample_model("company_one"))
    assert pdf == "acme-hiring-pvt-ltd-weekly-team-activity-2026-11-10.pdf" and xlsx.endswith(".xlsx")
    assert slug("Beta & Sons <Talent> — Café") == "beta-sons-talent-cafe"
    pdf, _ = file_names(sample_model("long"))
    assert " " not in pdf and len(pdf) < 90


# ------------------------------------------------------------------------------------------------ charts
def test_fit_trims_to_width_with_ellipsis():
    text = "Senior Platform Reliability Engineer for the Distributed Payments Group"
    out = charts.fit(text, 11, 120)
    assert out.endswith("…") and charts.text_width(out, 11) <= 120
    assert charts.fit("Short", 11, 120) == "Short"


@pytest.mark.parametrize("kind", ["platform", "company_one", "company_many", "empty", "long"])
def test_every_chart_and_tile_draws(kind):
    b = sample_model(kind).board
    assert len(b.tiles) == 6 and len(b.charts) == 6
    for item, svg in [(t, charts.tile_svg(t)) for t in b.tiles] + [(c, charts.chart_svg(c)) for c in b.charts]:
        assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>"), item
        assert "nan" not in svg.lower().replace("nanc", "") and "inf" not in re.sub(r"[A-Za-z]inf|inf[a-z]", "", svg)
        assert "<script" not in svg
        assert "<Talent>" not in svg                       # names are escaped
        data = charts.png(svg)
        assert data and data[:8] == b"\x89PNG\r\n\x1a\n"
    for c in b.charts:
        assert charts.chart_cells(c), c.kind


def test_png_falls_back_to_none():
    assert charts.png("<svg this is not svg") is None


# ------------------------------------------------------------------------------------------------ the PDF
@pytest.fixture(scope="module")
def platform_pdf():
    return pymupdf.open("pdf", render_pdf(sample_model("platform")))


@pytest.fixture(scope="module")
def large_pdf():
    return pymupdf.open("pdf", render_pdf(sample_model("large", big=1200)))


def test_pdf_opens_with_bundled_fonts_only(platform_pdf):
    doc = platform_pdf
    assert doc.page_count >= 3
    fonts = {f[3].split("+")[-1] for p in doc for f in p.get_fonts()}
    assert fonts == {"Liberation Sans Regular", "Liberation Sans Bold"}
    assert all(doc.extract_font(f[0])[3] for p in doc for f in p.get_fonts())        # embedded, not referenced
    for p in doc:
        assert p.rect.width == pytest.approx(595.28, abs=1) and p.rect.height == pytest.approx(841.89, abs=1)
    assert doc.metadata["title"].startswith("Weekly hiring summary")


def test_pdf_header_and_footer_on_every_page(platform_pdf):
    n = platform_pdf.page_count
    for i, page in enumerate(platform_pdf):
        text = page.get_text()
        assert "Candihub — Weekly hiring summary" in text
        assert "10–16 Nov 2026" in text
        assert f"Page {i + 1} of {n}" in text
        assert "Covers: all companies · Products: all" in text


def test_pdf_text_is_plain_and_complete(platform_pdf):
    text = "".join(p.get_text() for p in platform_pdf)
    assert " " not in text and "­" not in text and "∙" not in text
    for needle in ("Weekly hiring summary", "How to read this report", "At a glance", "Key points",
                   "CVs received", "About this part", "With this report's numbers", "Same number elsewhere in the app",
                   "Column guide", "Code guide", "Read rate = CVs read (16) ÷ CVs received (28) = 57%",
                   "Every row is in the “By job” sheet of the Excel file.", "Never in a report",
                   "Deleted member"):
        assert needle in text, needle
    for glyph in ("✓", "✗", "ⓘ"):
        assert glyph not in text


def test_pdf_long_table_repeats_header_and_keeps_rows_whole(large_pdf):
    doc = large_pdf
    assert doc.page_count > 20
    continued = [p for p in doc if "Jobs (continued)" in p.get_text()]
    assert len(continued) > 10
    for page in continued:
        words = page.get_text()
        assert "Added by" in words and "Candidates" in words           # the header row is on the page
    # every job row that starts on a page ends on it: its title and its status are on the same page
    for page in continued[:5]:
        text = page.get_text()
        jobs = re.findall(r"Job (\d{4}) —", text)
        assert jobs
        assert len(jobs) == len(set(jobs))
    total_jobs = {j for p in doc for j in re.findall(r"Job (\d{4}) —", p.get_text())}
    assert len(total_jobs) >= 1000


def test_pdf_empty_and_company_reports_render():
    doc = pymupdf.open("pdf", render_pdf(sample_model("empty")))
    text = "".join(p.get_text() for p in doc)
    assert "No CVs arrived in this period." in text
    doc = pymupdf.open("pdf", render_pdf(sample_model("company_many")))
    text = "".join(p.get_text() for p in doc)
    assert "Every login is listed in the Login history sheet of the Excel file." in text
    assert "Beta & Sons <Talent>" in text and "Left out: Gamma Corp" in text


# ------------------------------------------------------------------------------------------------ privacy and formulas
@pytest.mark.parametrize("kind", ["platform", "company_one", "company_many", "empty"])
def test_no_e_mail_address_in_any_output(kind):
    """Counts only: no candidate or staff address is printed. The page masks its own recipient."""
    m = sample_model(kind)
    links = EmailLinks("https://app.example.test/r/p", None, None, "https://app.example.test/r/s",
                       "https://app.example.test/")
    em = render_email(m, subject="s", recipient_name="Dana Shah", links=links, attached=True, test=False)
    page = render_page(m, face="live", recipient="dana.shah@acme.test", sent_at_display="Mon", expires_on_display="Wed",
                       owner_name=m.owner_name, links=PageLinks(None, None, "/s", "/"))
    pdf_text = "".join(p.get_text() for p in pymupdf.open("pdf", render_pdf(m)))
    xlsx = render_xlsx(m)
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(xlsx)) as z:
        xml = "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith(".xml"))
    for out in (em.html, em.text, render_workbook_html(m), pdf_text, xml):
        assert not EMAIL.findall(out), EMAIL.findall(out)[:3]
    assert "dana.shah@acme.test" not in page and "Shared with da…@acme.test" in page


def test_formulas_are_written_with_numbers():
    """Name = words (number) ÷ words (number) = result: the shape every output prints."""
    shape = re.compile(r"^[^=]+ = .*\(\d[\d,]*\).* = \S+")
    m = sample_model("platform")
    formulas = [f.explain.formula for s in m.sections for f in s.figures if f.explain.formula]
    formulas += [row[3] for row in m.board.at_a_glance if len(row) > 3 and "=" in row[3]]
    assert formulas
    for f in formulas:
        assert shape.match(f) or "middle of" in f, f


@pytest.mark.parametrize("kind", ["platform", "company_many", "empty"])
def test_a_stored_model_renders_the_same(kind):
    """Downloads re-render from the frozen JSON: the round trip must give the same files' text."""
    import json

    from app.reports.model import ReportModel, to_json

    m = sample_model(kind)
    back = ReportModel.from_json(json.loads(json.dumps(to_json(m))))
    first = "".join(p.get_text() for p in pymupdf.open("pdf", render_pdf(m)))
    again = "".join(p.get_text() for p in pymupdf.open("pdf", render_pdf(back)))
    assert first == again
    assert render_workbook_html(m) == render_workbook_html(back)
