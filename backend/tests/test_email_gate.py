# featureos:mail-summary@1.0.0
"""Email settings without a database: the gate's order (important first, reading nothing), the reset password
subject, the summary email (subject, dates, escaping, rows, empty), the retry error cleaning and the catch-up end."""

import logging
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.models import User
from app.services import email_delivery, email_gate, email_kinds, email_prefs, email_summary, mailer
from app.services.email_schedule import Schedule

UTC = timezone.utc


class Boom(Exception):
    pass


def _explode(*_a, **_k):
    raise Boom("the settings cannot be read")


@pytest.fixture
def sent(monkeypatch):
    """Every email that reaches the transport, without a mail server or a database."""
    box: list[tuple[str, str]] = []
    done = threading.Event()

    def deliver(to, subject, text, html):
        box.append((to, subject))
        done.set()
        return None

    monkeypatch.setattr(mailer, "deliver", deliver)
    box_done = SimpleNamespace(items=box, done=done)
    yield box_done


@pytest.fixture
def broken_settings(monkeypatch):
    """Any read of choices, the cache, or the database raises."""
    monkeypatch.setattr(email_gate, "session_scope", _explode)
    monkeypatch.setattr(email_gate, "_choice", _explode)
    monkeypatch.setattr(email_prefs, "effective", _explode)
    monkeypatch.setattr(email_prefs, "effective_all", _explode)
    email_gate.invalidate()


# ---------------------------------------------------------------- the gate
@pytest.mark.parametrize("kind", [k.key for k in email_kinds.CATALOGUE if k.important])
def test_important_first_reads_nothing(kind, sent, broken_settings, caplog):
    caplog.set_level(logging.WARNING, logger="ats.email")
    assert email_gate.route(kind, "alex@example.com", 7, None, False) == email_gate.SEND
    mailer.send_now("alex@example.com", "Your code", "t", "<p>h</p>", kind=kind, user_id=7)
    assert sent.items == [("alex@example.com", "Your code")]
    sent.done.clear()
    mailer.send_detached("alex@example.com", "Your code", "t", "<p>h</p>", kind=kind, user_id=7)
    assert sent.done.wait(5) and len(sent.items) == 2
    assert caplog.records == []  # not even an error line: nothing was read


def test_a_test_reads_nothing_either(sent, broken_settings, caplog):
    caplog.set_level(logging.WARNING, logger="ats.email")
    mailer.send_now("alex@example.com", "TEST · Summary", "t", "<p>h</p>", kind="perf.alert", user_id=7, test=True)
    assert sent.items == [("alex@example.com", "TEST · Summary")] and caplog.records == []


def test_the_catalogue_marks_what_is_important():
    assert {k.key for k in email_kinds.CATALOGUE if k.important} == {"auth.sign_in_code", "export.ready"}
    assert {k.key for k in email_kinds.CATALOGUE if not k.important} == {"auth.code_sign_in", "perf.alert"}


def test_no_kind_is_sent_now_with_one_warning(sent, broken_settings, caplog):
    caplog.set_level(logging.WARNING, logger="ats.email")
    mailer.send_now("alex@example.com", "Hello", "t", "<p>h</p>")
    assert sent.items == [("alex@example.com", "Hello")]
    [line] = caplog.records
    assert line.levelname == "WARNING" and "without a kind key" in line.getMessage()
    assert "test_email_gate.py" in line.getMessage()  # says where the send is


def test_an_unknown_kind_is_sent_now_with_one_warning(sent, broken_settings, caplog):
    caplog.set_level(logging.WARNING, logger="ats.email")
    mailer.send_now("alex@example.com", "Hello", "t", "<p>h</p>", kind="nope.never", user_id=3)
    assert len(sent.items) == 1 and len(caplog.records) == 1 and "not in the catalogue" in caplog.records[0].getMessage()


def test_no_recipient_account_is_sent_now_without_reading(sent, broken_settings, caplog):
    caplog.set_level(logging.WARNING, logger="ats.email")
    mailer.send_now("ops@example.com", "Slow", "t", "<p>h</p>", kind="perf.alert", user_id=None)
    assert sent.items == [("ops@example.com", "Slow")] and caplog.records == []


def test_a_broken_gate_sends_now_with_one_error_line(sent, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="ats.email")
    monkeypatch.setattr(email_gate, "session_scope", _explode)
    event = email_gate.EventIn("perf.alert:1:critical", datetime.now(UTC), {"alert": "Critical"})
    mailer.send_now("dev@example.com", "Slow", "t", "<p>h</p>", kind="perf.alert", user_id=3, event=event)
    assert sent.items == [("dev@example.com", "Slow")]
    [line] = caplog.records
    assert line.levelname == "ERROR" and "gate failed" in line.getMessage()


def test_the_cache_is_cleared_per_person_and_for_everyone():
    eff = email_prefs.Effective("IMMEDIATE", Schedule(), False, "mode")
    email_gate._cache[(1, "perf.alert")] = (0.0, eff)
    email_gate._cache[(2, "perf.alert")] = (0.0, eff)
    email_gate.invalidate(1)
    assert (1, "perf.alert") not in email_gate._cache and (2, "perf.alert") in email_gate._cache
    email_gate.invalidate()
    assert email_gate._cache == {}


def test_event_details_stay_under_2_kb():
    out = email_gate.clean_details({"a": "x" * 5000, "b": "line\nbreak", "c": None})
    import json

    assert len(json.dumps(out).encode()) <= 2048 and out["b"] == "line break" and out["c"] == ""


# ---------------------------------------------------------------- reset password subject (§20)
def test_reset_subject_with_a_name():
    assert mailer.reset_subject("Forgot password link", "Northwind CRM", "Alex Morgan", "alex@example.com") == \
        "Forgot password link - Northwind CRM - Alex Morgan"


def test_reset_subject_without_a_name_uses_the_address():
    assert mailer.reset_subject("Reset your password", "Candihub", "", "maya@example.com") == \
        "Reset your password - Candihub - maya@example.com"
    assert mailer.reset_subject("Reset your password", "Candihub", None, "maya@example.com").endswith("maya@example.com")
    assert mailer.reset_subject("Reset", "Candihub", " \n\t ", "maya@example.com").endswith(" - maya@example.com")


def test_reset_subject_name_with_line_breaks_adds_no_header():
    s = mailer.reset_subject("Reset", "Candihub", "Alex\r\nBcc: evil@example.com Morgan\x00", "a@example.com")
    assert "\r" not in s and "\n" not in s and " " not in s and "\x00" not in s
    assert s == "Reset - Candihub - Alex Bcc: evil@example.com Morgan"


def test_reset_subject_cuts_a_very_long_name():
    s = mailer.reset_subject("Reset", "Candihub", "A" * 100, "a@example.com")
    name = s.split(" - ")[-1]
    assert len(name) == 60 and name.endswith("…") and name[:59] == "A" * 59


def test_reset_subject_keeps_a_non_english_name():
    assert mailer.reset_subject("Passwort zurücksetzen", "Candihub", "Jürgen Ångström 李雷", "j@example.com") == \
        "Passwort zurücksetzen - Candihub - Jürgen Ångström 李雷"
    msg = mailer.build_message(mailer.SmtpConfig("smtp.example.com", 587, "starttls", None, None, "no-reply@example.com",
                                                 "Candihub"), "j@example.com",
                               mailer.reset_subject("Reset", "Candihub", "李雷", "j@example.com"), "t", "<p>h</p>")
    assert "李雷" in str(msg["Subject"])  # the mail library encodes it


def test_reset_subject_is_not_added_twice():
    once = mailer.reset_subject("Forgot password link", "Northwind CRM", "Alex Morgan", "a@example.com")
    assert mailer.reset_subject(once, "Northwind CRM", "Alex Morgan", "a@example.com") == once
    # the project name in the existing words is kept and both parts are still added
    assert mailer.reset_subject("Candihub password reset", "Candihub", "Alex", "a@example.com") == \
        "Candihub password reset - Candihub - Alex"


# ---------------------------------------------------------------- the summary email (§7)
def _user(name="Alex Morgan"):
    return User(id=11, email="alex@example.com", full_name=name, role="developer", is_active=True)


def _event(i, at, **details):
    return SimpleNamespace(id=i, occurred_at=at, details=details, actor_user_id=None, unique_key=None,
                           subject_type="page", subject_id=f"/p{i}", link_path="/performance?tab=incidents")


PERF = email_kinds.get("perf.alert")
SIGN_INS = email_kinds.get("auth.code_sign_in")
END = datetime(2026, 11, 25, 12, 30, tzinfo=UTC)  # 6:00 PM in Asia/Kolkata


def test_subject_and_one_day():
    start = END - timedelta(days=1)
    subject, text, html = email_summary.render(PERF, _user(), [], period_start=start, period_end=END,
                                               tz="Asia/Kolkata", delivery_id=9, test=False)
    assert subject == "Candihub | Page speed Summary | 25 November 2026"
    assert "Total: 0" in text and email_summary.EMPTY in text and email_summary.EMPTY in html
    assert "View all" not in html  # nothing to view
    assert "24 Nov 2026, 6:00 PM – 25 Nov 2026, 6:00 PM (Asia/Kolkata)" in text


def test_subject_date_ranges():
    tz = "UTC"
    assert email_summary.date_label(datetime(2026, 11, 16, 9, tzinfo=UTC), datetime(2026, 11, 22, 18, tzinfo=UTC), tz) == \
        "16–22 November 2026"
    assert email_summary.date_label(datetime(2026, 11, 30, 9, tzinfo=UTC), datetime(2026, 12, 2, 18, tzinfo=UTC), tz) == \
        "30 November – 2 December 2026"
    assert email_summary.date_label(datetime(2026, 12, 30, 9, tzinfo=UTC), datetime(2027, 1, 2, 9, tzinfo=UTC), tz) == \
        "30 December 2026 – 2 January 2027"
    # every 4 hours, daily: one date; a daily summary at midnight is about the day before
    assert email_summary.date_label(datetime(2026, 11, 25, 8, tzinfo=UTC), datetime(2026, 11, 25, 12, tzinfo=UTC), tz) == \
        "25 November 2026"
    assert email_summary.date_label(datetime(2026, 11, 24, 0, tzinfo=UTC), datetime(2026, 11, 25, 0, tzinfo=UTC), tz) == \
        "24 November 2026"


def test_a_test_subject_and_no_control_characters():
    s = email_summary.subject_for(PERF, END - timedelta(days=1), END, "UTC", test=True)
    assert s == "TEST · Candihub | Page speed Summary | 25 November 2026"
    assert email_summary.clean_subject("a\r\nb\tc d") == "a b c d"


def test_rows_newest_first_escaped_with_and_n_more():
    events = [_event(i, END - timedelta(minutes=i), alert="Critical", page=f"<Page {i}>", company="A & B",
                     p95="4.6 s") for i in range(1, 56)]
    subject, text, html = email_summary.render(PERF, _user(), events, period_start=END - timedelta(days=1),
                                               period_end=END, tz="UTC", delivery_id=42)
    assert "<Page 1>" not in html and "&lt;Page 1&gt;" in html and "A &amp; B" in html
    assert html.index("&lt;Page 1&gt;") < html.index("&lt;Page 2&gt;")  # newest first
    assert "&lt;Page 50&gt;" in html and "&lt;Page 51&gt;" not in html
    assert "And 5 more." in html and "And 5 more." in text
    assert "View all 55 in Candihub" in html and "/email-settings/sent/42" in html
    assert "Hello Alex," in text and "Here is your “Page speed alerts” summary." in text
    assert "Total: 55" in text and "Unique pages: 55" not in text  # same as the total: not shown
    assert "You get this because “Page speed alerts” is set to Summary." in html
    assert 'href="http://localhost:5173/email-settings"' in html.replace(email_summary._base_url(), "http://localhost:5173")
    assert text.count("\n- ") == 50 and "Page: <Page 1>" in text


def test_unique_count_shown_when_it_differs():
    events = [SimpleNamespace(id=i, occurred_at=END - timedelta(hours=i), details={}, actor_user_id=11, unique_key=None,
                              subject_type=None, subject_id=None, link_path=None) for i in range(1, 6)]
    _s, text, html = email_summary.render(SIGN_INS, _user(""), events, period_start=END - timedelta(days=1),
                                          period_end=END, tz="UTC", delivery_id=1)
    assert "Hello," in text and "Total: 5" in text and "Unique people: 1" in text
    assert "Signed in: 25 Nov 2026, 11:30 AM" in text


def test_the_example_rows_are_marked():
    events = email_summary._examples(PERF, _user(), END)
    _s, text, _h = email_summary.render(PERF, _user(), events, period_start=END - timedelta(days=1), period_end=END,
                                        tz="UTC", example=True)
    assert text.count("Alert: Example") == 3 and "examples" in text


# ---------------------------------------------------------------- schedules and errors
def test_one_catch_up_after_downtime():
    hourly = Schedule("HOURLY")
    due = datetime(2026, 11, 20, 10, tzinfo=UTC)
    now = datetime(2026, 11, 25, 15, 42, tzinfo=UTC)
    assert email_summary.period_end(hourly, "UTC", now, due) == datetime(2026, 11, 25, 15, tzinfo=UTC)
    daily = Schedule("DAILY", time_of_day="18:00")
    assert email_summary.period_end(daily, "Asia/Kolkata", now, datetime(2026, 11, 1, 12, 30, tzinfo=UTC)) == \
        datetime(2026, 11, 25, 12, 30, tzinfo=UTC)
    assert email_summary.previous_run(daily, "UTC", datetime(2026, 11, 25, 18, tzinfo=UTC)) == \
        datetime(2026, 11, 24, 18, tzinfo=UTC)


def test_last_error_is_cleaned(monkeypatch):
    monkeypatch.setattr(mailer, "servers", lambda: [mailer.SmtpConfig("smtp.example.com", 587, "starttls", "relay-user",
                                                                     "hunter2-secret", "no-reply@example.com", "C")])
    out = email_delivery.clean_error(mailer.SendFailure("535 bad login relay-user hunter2-secret for alex@example.com "
                                                        "password=abc123\n" + "x" * 800))
    assert "hunter2-secret" not in out and "relay-user" not in out and "alex@example.com" not in out
    assert "abc123" not in out and "\n" not in out and len(out) <= 500


def test_status_for_the_api():
    assert email_delivery.status_for_api("SENDING") == "PENDING" and email_delivery.status_for_api("SENT") == "SENT"


def test_a_name_without_letters_is_no_name():
    assert email_summary._first_name(_user("...")) == ""
    assert email_summary._first_name(_user("- Priya Rao")) == "Priya"
    assert email_summary._first_name(_user("  José\nGarcía ")) == "José"
    assert email_summary._first_name(_user("")) == ""
