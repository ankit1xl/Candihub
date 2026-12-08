"""Fetch older CVs: the parts that need no database (Gmail paging, the date filter, when an inbox can be read, the
dates in its notification)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx

from app.mail import fetch, gmail
from app.mail.poller import QUERY_FILTER
from app.services import notifications as n


def inbox(**kw):
    base = dict(status="connected", refresh_token_enc="enc", enabled=True, import_since=None, connected_at=None)
    return SimpleNamespace(**(base | kw))


def test_query_lists_older_emails_with_attachments_and_includes_the_boundary_second():
    at = datetime(2026, 3, 12, 9, 30, 15, 250000, tzinfo=timezone.utc)
    q = fetch.query_before(at)
    assert q.startswith(QUERY_FILTER) and "after:" not in q
    # before: excludes its own second, so the second the date falls in is still listed
    assert q.endswith(f"before:{int(at.timestamp()) + 1}")


def test_start_date_is_where_the_regular_check_begins():
    since, connected = datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 2, 1, tzinfo=timezone.utc)
    assert fetch.start_date(inbox(import_since=since, connected_at=connected)) == since
    assert fetch.start_date(inbox(connected_at=connected)) == connected
    assert abs(fetch.start_date(inbox()) - datetime.now(timezone.utc)) < timedelta(seconds=5)


def test_which_inboxes_can_be_read():
    assert fetch.unavailable_reason(inbox()) is None
    assert fetch.unavailable_reason(inbox(status="error")) is None  # a failed regular check is retried; reading works
    assert fetch.unavailable_reason(None) == "The inbox was removed"
    assert fetch.unavailable_reason(inbox(status="pending")) == "The inbox was removed"
    assert "not connected" in fetch.unavailable_reason(inbox(refresh_token_enc=None))
    assert "not connected" in fetch.unavailable_reason(inbox(status="reauth_required"))
    assert "switched off" in fetch.unavailable_reason(inbox(enabled=False))


def test_limits():
    assert fetch.MAX_REQUEST == 2000 and fetch.PAGE == 500 and fetch.BATCH <= 50
    assert fetch.ACTIVE == ("queued", "running")


def test_gmail_list_page_and_paging():
    calls = []

    def handle(r: httpx.Request) -> httpx.Response:
        calls.append(dict(r.url.params))
        token = r.url.params.get("pageToken")
        if token is None:
            return httpx.Response(200, json={"messages": [{"id": "a"}, {"id": "b"}], "nextPageToken": "p2"})
        return httpx.Response(200, json={"messages": [{"id": "c"}]})

    gmail.set_transport(httpx.MockTransport(handle))
    try:
        api = gmail.GmailClient(lambda force: "token")
        assert api.list_page("q", None, 2) == (["a", "b"], "p2")
        assert api.list_page("q", "p2", 2) == (["c"], None)
        assert calls[0] == {"q": "q", "maxResults": "2"} and calls[1]["pageToken"] == "p2"
        assert api.list_page("q", None, 5000)[0] == ["a", "b"] and calls[-1]["maxResults"] == "500"  # Gmail's maximum
        calls.clear()
        assert api.list_message_ids("q", 10) == ["a", "b", "c"] and len(calls) == 2
    finally:
        gmail.set_transport(None)


def test_empty_gmail_page():
    gmail.set_transport(httpx.MockTransport(lambda r: httpx.Response(200, json={"resultSizeEstimate": 0})))
    try:
        assert gmail.GmailClient(lambda force: "t").list_page("q") == ([], None)
    finally:
        gmail.set_transport(None)


def test_notification_dates():
    a, b = datetime(2026, 11, 21, 9, tzinfo=timezone.utc), datetime(2026, 11, 23, 22, 30, tzinfo=timezone.utc)
    assert n.date_part(a) == {"text": "21 Nov 2026", "date": a.isoformat()}
    assert n.date_part(a, b) == {"text": "21 Nov 2026 to 23 Nov 2026", "date": a.isoformat(), "until": b.isoformat()}
    assert n.date_part(a, a.replace(hour=23))["text"] == "21 Nov 2026"  # the same day: one date
    assert n.date_part(datetime(2026, 11, 1, 5))["date"] == "2026-11-01T05:00:00+00:00"  # a naive time is UTC
    assert n.date_part(a, bold=True)["bold"] is True

    # What is stored: a date and an end only when they read as dates; the text always stays.
    parts = n._clean_parts([n.part("from "), n.date_part(a, b), {"text": "x", "date": "not a date", "until": b.isoformat()},
                            {"text": "y", "date": "9" * 50}, {"text": "z", "date": a.isoformat(), "until": "nope"},
                            {"text": "w", "until": b.isoformat()}])
    assert parts == [{"text": "from "}, n.date_part(a, b), {"text": "x"}, {"text": "y"},
                     {"text": "z", "date": a.isoformat()}, {"text": "w"}]
