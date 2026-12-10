# featureos:scheduled-reports-module@1.0.10
"""Scheduled reports, the shared page and the stop page (B2): server-rendered, no script, noindex, light only;
the three faces; radio-button sheet tabs; scrolling that hands back to the page; the login-history cap."""

from __future__ import annotations

import re

import pytest

from app.reports.model import LOGIN_PAGE_ROWS
from app.reports.page import (PageLinks, mask_address, render_page, render_stop_page, render_workbook_html,
                              workbook_fragment)
from tests.reports_samples import sample_model

LINKS = PageLinks(pdf="https://app.example.test/api/r/f/pdf.1.sig", xlsx="https://app.example.test/api/r/f/xlsx.1.sig",
                  stop="https://app.example.test/r/s/stop.1.sig", sign_in="https://app.example.test/")


def _live(kind="platform", **kw):
    m = sample_model(kind, **kw)
    return render_page(m, face="live", recipient="dana.shah@acme.test", sent_at_display="Mon 17 Nov 2026, 9:00 AM",
                       expires_on_display="Wed 17 Dec 2026", owner_name=m.owner_name, links=LINKS)


def _dead(face, model=None):
    return render_page(model, face=face, recipient="dana.shah@acme.test", sent_at_display="Mon 17 Nov 2026",
                       expires_on_display=None, owner_name="Asha Verma", links=LINKS)


def _is_safe_document(page: str) -> None:
    assert page.startswith("<!doctype html>")
    assert "<script" not in page.lower()
    assert re.search(r"\son\w+\s*=", page) is None                      # no inline handlers either
    assert '<meta name="robots" content="noindex, nofollow">' in page
    assert '<meta name="color-scheme" content="light">' in page
    assert "prefers-color-scheme" not in page
    assert "http://" not in page and "//fonts." not in page               # nothing loaded from elsewhere


@pytest.mark.parametrize("kind", ["platform", "company_one", "company_many", "empty", "long"])
def test_live_page_is_a_safe_document(kind):
    page = _live(kind)
    _is_safe_document(page)
    assert '<meta name="referrer" content="no-referrer">' in page


def test_live_page_content():
    page = _live()
    assert "<h1>Weekly hiring summary</h1>" in page
    assert "Shared with da…@acme.test" in page and "dana.shah@acme.test" not in page
    assert "It stops working on Wed 17 Dec 2026." in page
    assert f'href="{LINKS.pdf}"' in page and f'href="{LINKS.xlsx}"' in page
    assert f'href="{LINKS.stop}"' in page and "Stop these emails" in page
    assert "Every Monday" not in page or "Asia/Kolkata time" in page
    assert re.search(r'<img [^>]*src="data:image/svg\+xml;base64,', page)  # pictures inline (CSP img-src data:)


@pytest.mark.parametrize("face", ["expired", "stopped"])
def test_dead_faces_show_nothing_of_the_report(face):
    m = sample_model("platform")
    page = _dead(face, m)                      # even when a model is passed by mistake
    _is_safe_document(page)
    page = page.split("<body>", 1)[1]
    for leak in ("28", "57%", "Covers:", "Download", LINKS.pdf, LINKS.xlsx, "wb-sheet", "<img"):
        assert leak not in page, leak
    assert f'href="{LINKS.sign_in}"' in page
    assert ("expired" if face == "expired" else "stopped") in page


def test_expired_face_without_model():
    page = _dead("expired")
    assert "This link has expired." in page and "30 days" in page and "Asha Verma" in page


def test_sheet_tabs_are_radio_buttons_not_targets():
    m = sample_model("company_many")
    html = workbook_fragment(m)
    radios = re.findall(r'<input type="radio" class="tab-input" name="wb-tab" id="wb-t(\d+)"', html)
    labels = re.findall(r'<label for="wb-t(\d+)"', html)
    sheets = re.findall(r'<div class="wb-sheet" data-sheet="(\d+)"', html)
    assert radios == labels == sheets and len(radios) == 8
    assert ":target" not in html and 'href="#' not in html
    assert html.count(" checked") == 1


def test_scrolling_hands_back_to_the_page():
    page = _live()
    css = "".join(re.findall(r"<style>(.*?)</style>", page, re.S))
    assert "overscroll-behavior:contain" not in css.replace(" ", "")
    assert "overscroll-behavior-y" not in css
    assert "overscroll-behavior-x:contain" in css               # only the tab strip keeps sideways swipes
    sheet = re.search(r"\.wb-sheet\{([^}]*)\}", css).group(1)
    assert "height:min(34rem,70svh)" in sheet and "overflow:auto" in sheet and "scrollbar-gutter:stable" in sheet
    assert "position:sticky" in css                             # header rows stay in view inside the window


def test_login_history_is_capped_on_the_page():
    m = sample_model("company_many", big=LOGIN_PAGE_ROWS * 3)
    login = m.sheets[-1].login
    assert sum(len(g.rows) for g in login.groups) > LOGIN_PAGE_ROWS
    html = workbook_fragment(m)
    assert "The first 2,000 are kept here; the file has them all." in html
    body = html.split('<div class="wb-sheet" data-sheet="7"', 1)[1]
    plain = len(re.findall(r"<tr>", body.split("<tbody>", 1)[1]))
    assert plain == LOGIN_PAGE_ROWS                             # the kept rows; company, product and total rows aside


def test_escaping():
    page = _live("company_many")
    assert "Beta &amp; Sons &lt;Talent&gt;" in page and "<Talent>" not in page


def test_workbook_preview_document():
    html = render_workbook_html(sample_model("platform"))
    _is_safe_document(html)
    assert "Download the Excel file" not in html
    html = render_workbook_html(sample_model("platform"), download_url="https://app.example.test/x")
    assert 'href="https://app.example.test/x"' in html


def test_large_page_renders_every_job_in_its_sheet():
    page = _live("large", big=1200)
    assert page.count("Job 1199 —") >= 1


@pytest.mark.parametrize("state, needle", [("confirm", "Stop getting “Weekly hiring summary”?"),
                                           ("stopped", "Done: you will not get this report any more."),
                                           ("invalid", "This link does not work.")])
def test_stop_page_states(state, needle):
    page = render_stop_page(state=state, report_name="Weekly hiring summary", action_url="/r/s/stop.1.sig")
    _is_safe_document(page)
    assert needle in page
    has_form = '<form method="post" action="/r/s/stop.1.sig">' in page
    assert has_form is (state == "confirm")                     # nothing is stopped by opening the link


def test_mask_address():
    assert mask_address("ada.lovelace@acme.test") == "ad…@acme.test"
    assert mask_address(None) == "" and mask_address("") == ""
