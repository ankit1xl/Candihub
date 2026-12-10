# featureos:scheduled-reports-module@1.0.10
"""Scheduled reports, the e-mail (B2): the thirteen blocks in order, absent blocks, the test band, tiles four to a
row, the light lock, the plain-text twin and escaping."""

from __future__ import annotations

import re

import pytest

from app.reports.email import BLOCKS, NO_SIGN_IN, OPEN_REPORT, TEST_BAND, EmailLinks, render_email
from app.reports.model import ScheduleDef
from tests.reports_samples import sample_model

LINKS = EmailLinks(page="https://app.example.test/r/page.1.sig", pdf="https://app.example.test/api/r/f/pdf.1.sig",
                   xlsx="https://app.example.test/api/r/f/xlsx.1.sig", stop="https://app.example.test/r/s/stop.1.sig",
                   app="https://app.example.test/")
SCHEDULE = ScheduleDef("weekly", [1], 1, "09:00", "Asia/Kolkata")


def _render(kind="platform", *, test=False, attached=True, links=LINKS, recipient="Dana Shah"):
    return render_email(sample_model(kind, test=test), subject="Subject line", recipient_name=recipient, links=links,
                        attached=attached, test=test, schedule=SCHEDULE)


def _blocks(html: str) -> list[str]:
    return re.findall(r"<!-- block:(\w+) -->", html)


def test_thirteen_blocks_in_order():
    html = _render().html
    assert _blocks(html) == list(BLOCKS)
    assert len(BLOCKS) == 13


def test_blocks_that_do_not_apply_are_absent_not_empty():
    blocks = _blocks(_render("empty").html)
    assert "note" not in blocks                                # no note was written
    assert "standing" not in blocks and "funnel" not in blocks
    assert blocks == [b for b in BLOCKS if b in blocks]        # what is left keeps the order
    assert {"band", "title", "greeting", "facts", "button", "why", "footer"} <= set(blocks)


def test_test_send():
    out = _render(test=True, links=EmailLinks("", None, None, "", "https://app.example.test/"))
    assert TEST_BAND in out.html and TEST_BAND in out.text
    assert "nosignin" not in _blocks(out.html)
    assert "Open reports in Candihub" in out.html and OPEN_REPORT not in out.html
    assert 'href="https://app.example.test/"' in out.html
    assert "Stop these emails" not in out.html
    assert "you sent yourself a test" in out.text


def test_real_send_button_and_links():
    out = _render()
    assert f'href="{LINKS.page}"' in out.html and OPEN_REPORT in out.html
    assert NO_SIGN_IN in out.html and f'href="{LINKS.stop}"' in out.html
    assert "Every Monday at 9:00 AM, Asia/Kolkata time" in out.html
    assert "Hi Dana · " in out.html


def test_files_attached_or_as_links():
    attached = _render(attached=True)
    assert "weekly-hiring-summary-2026-11-10.pdf" in attached.html and ">Attached<" in attached.html.replace(
        "ATTACHED", "Attached")
    linked = _render(attached=False)
    assert f'href="{LINKS.pdf}"' in linked.html and f'href="{LINKS.xlsx}"' in linked.html
    assert "TO DOWNLOAD:" in linked.text


def test_no_change_without_a_previous_period():
    html = _render("empty").html
    assert " vs " not in re.sub(r"<[^>]+>", " ", html)
    assert "vs 3–9 Nov 2026" in _render().html


def test_four_tiles_to_a_row_at_least_96px():
    html = _render().html
    for row in re.findall(r"<tr>((?:(?!</tr>).)*?rm-tile.*?)</tr>", html, re.S):
        assert row.count('class="rm-tile"') <= 4
    assert any(r.count('class="rm-tile"') == 4 for r in re.findall(r"<tr>(.*?)</tr>", html, re.S))
    assert all("height:96px" in t for t in re.findall(r'<td class="rm-tile"[^>]*>', html))


def test_light_lock_and_one_style_block():
    html = _render().html
    assert '<meta name="color-scheme" content="light">' in html
    assert '<meta name="supported-color-schemes" content="light">' in html
    assert html.count("<style") == 1 and "max-width:520px" in html
    assert "<script" not in html.lower()
    assert "prefers-color-scheme" not in html


def test_plain_text_twin_keeps_the_order():
    m = sample_model("platform")
    text = _render().text
    order = [m.product.upper(), m.report_name, "Hi Dana", "From Asha:", "— CV INTAKE —", "— WHERE THE CVS STAND —",
             "— FROM RECEIVED TO SHORTLISTED —", "COVERS:", "PERIOD:", "ATTACHED:", OPEN_REPORT, NO_SIGN_IN,
             "You get this because", m.product]
    at = -1
    for needle in order:
        nxt = text.find(needle, at + 1)
        assert nxt > at, needle
        at = nxt
    assert "<" not in re.sub(r"<https?://[^>]+>|<Talent>", "", text)


def test_escaping_and_company_mode():
    out = _render("company_many")
    assert "Beta &amp; Sons &lt;Talent&gt;" in out.html and "<Talent>" not in out.html
    assert "Left out: Gamma Corp" in out.text


def test_how_it_is_worked_out_column():
    html = _render().html
    assert "Read rate = CVs read (16) ÷ CVs received (28) = 57%" in html
    assert "Counted directly:" in html


@pytest.mark.parametrize("kind", ["platform", "company_one", "company_many", "empty", "long"])
def test_every_sample_renders(kind):
    out = _render(kind)
    assert out.subject == "Subject line"
    assert _blocks(out.html)[0] == "band" and _blocks(out.html)[-1] == "footer"
    assert out.html.startswith("<!doctype html>")


def test_preview_without_links():
    out = render_email(sample_model(), subject="s", recipient_name=None, links=None, attached=True, test=False)
    assert "href=" not in out.html                              # the builder's preview links nowhere
    assert "Hi there" in out.html or "Hi · " not in out.html
