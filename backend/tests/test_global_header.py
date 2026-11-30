# featureos:global-header@1.0.0
"""Global header, the parts that need no database: search matching and ranking, the results page's parameters,
the visibility rule, and the notify() helper's checks."""

from datetime import date

import pytest

from app.services import notifications
from app.services.search import (
    SCORE_EXACT, SCORE_PREFIX, SCORE_SUB, SCORE_TITLE, SCORE_WORDS, SearchInputError, can_open, clean_query, normalize,
    parse_filters, score,
)


def s(q, ref, title, sub=""):
    return score(normalize(q), normalize(ref.lstrip("#")), normalize(title), normalize(sub))


def test_normalize_lower_cases_trims_and_removes_accents():
    assert normalize("  José   Fernández ") == "jose fernandez"
    assert normalize("ÅNGSTRÖM") == "angstrom"
    assert normalize(None) == ""


def test_ranking_order_is_fixed():
    assert s("asha rao", "#7", "Asha Rao") == SCORE_EXACT          # query equals the title
    assert s("#12", "#12", "Export invoices to Excel") == SCORE_EXACT  # query equals the reference
    assert s("12", "#12", "Export invoices to Excel") == SCORE_EXACT   # with or without the "#"
    assert s("ash", "#7", "Asha Rao") == SCORE_PREFIX               # title starts with it
    assert s("1", "#12", "Someone") == SCORE_PREFIX                 # reference starts with it
    assert s("rao", "#7", "Asha Rao") == SCORE_TITLE                # title contains it
    assert s("london", "#7", "Asha Rao", "Data engineer · London") == SCORE_SUB
    assert s("asha london", "#7", "Asha Rao", "Data engineer · London") == SCORE_WORDS  # every word somewhere
    assert s("asha paris", "#7", "Asha Rao", "Data engineer · London") == 0
    assert s("", "#7", "Asha Rao") == 0
    assert SCORE_EXACT > SCORE_PREFIX > SCORE_TITLE > SCORE_SUB > SCORE_WORDS > 0


def test_exact_reference_beats_a_title_match():
    by_ref = s("42", "#42", "Export invoices to Excel")
    by_title = s("42", "#7", "42 Wall Street office")
    assert by_ref == SCORE_EXACT and by_title == SCORE_PREFIX and by_ref > by_title


def test_accents_do_not_stop_a_match():
    assert s("jose", "#3", "José Fernández") == SCORE_PREFIX
    assert s("FERNANDEZ", "#3", "José Fernández") == SCORE_TITLE


def test_the_query_is_trimmed_and_limited():
    assert clean_query("  asha ") == "asha"
    for bad in ("", "   ", None, "x" * 201):
        with pytest.raises(SearchInputError):
            clean_query(bad)
    assert clean_query("x" * 200) == "x" * 200


TODAY = date(2026, 11, 30)


def pf(**kw):
    args = {"module": [], "type_": [], "status": [], "date_range": "", "date_from": None, "date_to": None,
            "sort": "relevance", "page": 1, "today": TODAY} | kw
    return parse_filters(**args)


def test_results_page_parameters():
    f = pf(module=["candidates", "candidates", " jobs "], sort="newest", page=3)
    assert f.module == ["candidates", "jobs"] and f.sort == "newest" and f.page == 3
    assert pf(date_range="45").date == ""          # unknown range: any time
    assert pf(date_range="30").date == "30"
    assert pf(sort=None).sort == "relevance"
    with pytest.raises(SearchInputError):
        pf(sort="random")
    with pytest.raises(SearchInputError):
        pf(page=0)


def test_custom_dates_are_checked():
    f = pf(date_range="custom", date_from="2026-11-01", date_to="2026-11-30")
    assert (f.date_from, f.date_to) == (date(2026, 11, 1), date(2026, 11, 30))
    for frm, to in (("2026-11-10", "2026-11-01"), ("2026-11-01", "2026-12-01"), ("nope", "2026-11-01"), (None, "2026-11-01")):
        with pytest.raises(SearchInputError):
            pf(date_range="custom", date_from=frm, date_to=to)
    # From and To are ignored unless the range is custom
    assert pf(date_range="7", date_from="nope").date_from is None


class U:
    def __init__(self, uid, role):
        self.id, self.role = uid, role


def test_visibility_rule():
    admin, rec, viewer = U(1, "super_admin"), U(2, "recruiter"), U(3, "viewer")
    assert can_open(viewer, [], None)                              # empty roles: everyone
    assert can_open(admin, ["super_admin"], None) and not can_open(rec, ["super_admin"], None)
    assert can_open(rec, [], 2) and not can_open(viewer, [], 2)   # owner only...
    assert can_open(admin, [], 2)                                 # ...or the super admin


class FakeDB:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)


def test_notify_writes_one_row_per_recipient_and_skips_the_actor():
    db = FakeDB()
    n = notifications.notify(db, [1, 2, 2, 3, None], "cvs_received",
                             [notifications.part("3 new CVs", True), {"text": " arrived"}, {"text": ""}], "/pipeline",
                             actor_id=3)
    assert n == 2 and sorted(x.user_id for x in db.added) == [1, 2]
    assert db.added[0].parts == [{"text": "3 new CVs", "bold": True}, {"text": " arrived"}]


@pytest.mark.parametrize("kind,parts,href", [
    ("party", [{"text": "x"}], "/pipeline"),                  # unknown kind
    ("cvs_received", [{"text": ""}], "/pipeline"),            # no text
    ("cvs_received", [{"text": "x"}], "https://evil.example"),  # links stay inside the app
    ("cvs_received", [{"text": "x"}], "//evil.example"),
])
def test_notify_refuses_bad_input(kind, parts, href):
    with pytest.raises(ValueError):
        notifications.notify(FakeDB(), [1], kind, parts, href)


def test_notification_text_is_capped():
    db = FakeDB()
    notifications.notify(db, [1], "cv_failed", [{"text": "x" * 1000, "bold": True}], "/processing")
    assert len(db.added[0].parts[0]["text"]) == notifications.MAX_TEXT
