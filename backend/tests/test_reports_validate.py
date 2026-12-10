# featureos:scheduled-reports-module@1.0.10
"""The rules a scheduled report must pass (app/reports/validate.py): the four format sentences of part 57 word for
word, each on its field; recipients, schedule, company choice, login dates and caps; what normalising drops without
refusing; and the parts a developer cannot carry. No database (the checks that read rows run in the API tests)."""

import pytest

from app.reports import validate as v
from app.reports.model import Recipient, ReportDefinition
from app.reports.service import make_viewer

SUPER = make_viewer(1, "super_admin", None, "Sam Super")
DEV = make_viewer(2, "developer", 10, "Dee Dev")


def ok(**kw) -> ReportDefinition:
    d = ReportDefinition(name="Weekly hiring", parts=["cvs_received"],
                         recipients=[Recipient("ada@example.com")])
    for k, val in kw.items():
        setattr(d, k, val)
    return v.normalise(d)


def errors(d, viewer=SUPER, **kw):
    return v.validate(None, viewer, d, report_id=None, **kw)


def test_a_good_report_passes():
    assert errors(ok()) == {}


# ---------------------------------------------------------------- part 57, verbatim
def test_nothing_ticked():
    assert errors(ok(parts=[])) == {"parts": "Choose at least one part or one Excel breakdown."}


def test_no_format():
    d = ok()
    d.formats.pdf = d.formats.xlsx = False
    assert errors(d) == {"formats": "Choose PDF, Excel, or both."}


def test_breakdown_without_excel():
    d = ok(sheets=["by_job"])
    assert errors(d) == {"formats": "The breakdowns are Excel sheets — tick Excel."}


def test_pdf_without_parts():
    d = ok(parts=[], sheets=["by_job"])
    d.formats.xlsx = True
    assert errors(d) == {"formats": "The PDF needs at least one part. Tick a part in step 1, or untick PDF in step 4 "
                                    "to send Excel only."}
    d.formats.pdf = False
    assert errors(d) == {}  # Excel only is a good report


def test_one_error_in_one_place_when_nothing_at_all_is_ticked():
    assert errors(ok(parts=[], sheets=[])) == {"parts": v.NO_PARTS}


# ---------------------------------------------------------------- name, subject, note
@pytest.mark.parametrize("name,message", [("", v.NAME_MISSING), ("   ", v.NAME_MISSING), ("x" * 121, v.NAME_LONG)])
def test_name(name, message):
    assert errors(ok(name=name)) == {"name": message}


def test_subject_and_note_limits_and_one_line():
    assert errors(ok(subject="s" * 150)) == {}
    assert errors(ok(subject="s" * 151)) == {"subject": v.SUBJECT_LONG}
    assert errors(ok(subject="Weekly\r\nBcc: x@example.com")) == {"subject": v.ONE_LINE}
    assert errors(ok(note="n" * 501)) == {"note": v.NOTE_LONG}
    assert errors(ok(note="line one\nline two")) == {}


# ---------------------------------------------------------------- recipients
def test_recipients_duplicate_by_name_and_bad_named():
    d = ok(recipients=[Recipient("ada@acme.test"), Recipient("ADA@acme.test"), Recipient("not-an-address")])
    assert errors(d) == {"recipients.1": "ada@acme.test is already on the list.",
                         "recipients.2": "not-an-address is not an e-mail address. Check it for a typo."}


def test_recipients_needed_to_turn_on_only():
    assert errors(ok(recipients=[])) == {"recipients": v.RECIPIENTS_NONE}
    assert errors(ok(recipients=[]), require_recipients=False) == {}


def test_recipient_cap_is_stated():
    d = ok(recipients=[Recipient(f"p{i}@example.com") for i in range(51)])
    assert errors(d) == {"recipients": v.RECIPIENTS_MANY}
    assert "50" in v.RECIPIENTS_MANY


def test_addresses_are_lower_cased_and_trimmed():
    d = ok(recipients=[Recipient("  Ada@Example.COM ", name="  Ada \x07 ")])
    assert (d.recipients[0].address, d.recipients[0].name) == ("ada@example.com", "Ada")


# ---------------------------------------------------------------- schedule
def test_schedule_rules():
    d = ok()
    d.schedule.cadence, d.schedule.weekdays = "daily", []
    assert errors(d) == {"schedule.weekdays": v.DAILY_NO_DAY}
    d.schedule.cadence, d.schedule.weekdays = "weekly", [1, 3]
    assert errors(d) == {"schedule.weekdays": v.WEEKLY_ONE_DAY}
    d.schedule.weekdays = [8]
    assert errors(d) == {"schedule.weekdays": v.WEEKLY_ONE_DAY}
    d.schedule.cadence, d.schedule.weekdays, d.schedule.month_day = "monthly", [], 32
    assert errors(d) == {"schedule.month_day": v.MONTH_DAY_BAD}
    d.schedule.month_day = 31
    for bad in ("9:00", "09:10", "24:00", "noon"):
        d.schedule.time = bad
        assert errors(d) == {"schedule.time": v.TIME_BAD}
    d.schedule.time, d.schedule.zone = "09:15", "Mars/Olympus"
    assert errors(d) == {"schedule.zone": v.ZONE_BAD}


def test_old_zone_names_are_kept_under_their_current_name():
    d = ok()
    d.schedule.zone = "Asia/Calcutta"
    assert v.normalise(d).schedule.zone == "Asia/Kolkata"


# ---------------------------------------------------------------- who it is about, sheets, login dates
def test_company_report_needs_a_company_and_respects_the_caps():
    from app.reports.model import CompanyChoice

    assert errors(ok(mode="companies")) == {"companies": v.COMPANIES_NONE}
    many = [CompanyChoice(i) for i in range(1, 52)]
    assert errors(ok(mode="companies", companies=many)) == {"companies": v.COMPANIES_MANY}
    twice = [CompanyChoice(1), CompanyChoice(1)]
    assert errors(ok(mode="companies", companies=twice)) == {"companies": v.COMPANIES_TWICE}
    picked = [CompanyChoice(1, list(range(1, 300))), CompanyChoice(2, list(range(300, 503)))]
    assert errors(ok(mode="companies", companies=picked)) == {"people": v.PEOPLE_MANY}


def test_a_developer_reports_on_its_own_company_only():
    from app.reports.model import CompanyChoice

    assert errors(ok(mode="companies", companies=[CompanyChoice(10)]), DEV) == {}
    assert errors(ok(mode="companies", companies=[CompanyChoice(11)]), DEV) == {"companies": v.OWN_COMPANY_ONLY}
    assert errors(ok(mode="companies", companies=[CompanyChoice(10), CompanyChoice(11)]), DEV) == {
        "companies": v.OWN_COMPANY_ONLY}


def test_company_only_sheets_are_refused_in_a_whole_business_report():
    d = ok(sheets=["login_history"])
    d.formats.xlsx = True
    assert errors(d) == {"sheets": "Login history is only for a report about chosen companies."}
    d = ok(sheets=["by_company", "by_person"])
    d.formats.xlsx = True
    assert errors(d) == {"sheets": "By company and By person are only for a report about chosen companies."}
    d = ok(sheets=["by_job"])
    d.formats.xlsx = True
    assert errors(d) == {}


def _login(**kw):
    from app.reports.model import CompanyChoice

    d = ok(mode="companies", companies=[CompanyChoice(10)], sheets=["login_history"])
    d.formats.xlsx = True
    d.login.dates = "custom"
    for k, val in kw.items():
        setattr(d.login, k, val)
    return d


def test_custom_login_dates():
    assert errors(_login(date_from="2026-01-01", date_to="2026-12-31")) == {}
    assert errors(_login()) == {"login.date_from": v.DATE_FROM_MISSING, "login.date_to": v.DATE_TO_MISSING}
    assert errors(_login(date_from="2026-02-30", date_to="2026-03-01")) == {"login.date_from": v.DATE_BAD}
    assert errors(_login(date_from="2026-03-02", date_to="2026-03-01")) == {"login.date_to": v.DATE_REVERSED}
    assert errors(_login(date_from="2025-01-01", date_to="2026-01-01")) == {}  # 366 days, inclusive
    assert errors(_login(date_from="2025-01-01", date_to="2026-01-02")) == {"login.date_to": v.DATE_LONG}
    assert errors(_login(date_from="2025-01-01", date_to="2026-01-02", dates="last_30")) == {}


# ---------------------------------------------------------------- normalising, and parts a role cannot carry
def test_a_part_that_no_longer_exists_is_dropped_not_refused():
    d = ok(parts=["cvs_received", "no_such_part", "cvs_received", "jobs"])
    assert d.parts == ["cvs_received", "jobs"]
    assert errors(d) == {}


def test_the_row_limit_falls_back_to_the_default():
    assert ok(row_limit=7).row_limit == 10
    assert ok(row_limit=0).row_limit == 0


def test_a_developer_cannot_carry_the_super_admins_parts():
    d = ok(parts=["cvs_received", "page_speed", "companies"])
    assert v.unavailable_parts(DEV, d) == ["Page speed", "Companies"]
    assert v.unavailable_parts(SUPER, d) == []
    assert v.unavailable_sentence(["Page speed", "Companies"]) == (
        "Page speed and Companies are only for the super admin, so this report cannot carry them.")
    assert v.unavailable_sentence(["Page speed"]) == (
        "Page speed is only for the super admin, so this report cannot carry it.")


def test_name_taken_is_its_own_answer():
    d = ok()
    assert v.is_name_taken_only({"name": v.NAME_TAKEN.format(name=d.name)}, d)
    assert v.NAME_TAKEN.format(name="Weekly") == "A report called “Weekly” already exists."
    assert not v.is_name_taken_only({"name": v.NAME_TAKEN.format(name=d.name), "parts": v.NO_PARTS}, d)


def test_parse_refuses_shapes_with_a_sentence():
    with pytest.raises(ValueError, match="could not be read"):
        v.parse({"parts": "cvs_received"})
    with pytest.raises(ValueError, match="could not be read"):
        v.parse(None)
    assert v.parse({"name": "x"}).name == "x"
