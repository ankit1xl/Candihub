# featureos:mail-summary@1.0.0
"""Generate frontend/src/lib/emailSchedule.vectors.json from backend/app/services/email_schedule.py.
Run from backend/: PYTHONPATH=. .venv/Scripts/python scripts/gen_email_schedule_vectors.py ../frontend/src/lib/emailSchedule.vectors.json"""
import json
import sys
from datetime import datetime, timezone

import tzdata
from app.services import email_schedule as es


def iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def at(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def sched(frequency="DAILY", every_hours=4, time="18:00", weekdays=(1, 2, 3, 4, 5), send_when_empty=False):
    return {"frequency": frequency, "everyHours": every_hours, "timeOfDay": time, "weekdays": list(weekdays),
            "sendWhenEmpty": send_when_empty}


CASES = []


def case(name, s, zone, after, count=3):
    CASES.append((name, s, zone, after, count))


# Daily, India (no daylight saving) and the old name of the same zone
case("daily 6 PM Kolkata, before the time", sched(), "Asia/Kolkata", "2026-12-09T10:12:00Z")
case("daily 6 PM Kolkata, after the time", sched(), "Asia/Kolkata", "2026-12-09T13:00:00Z")
case("daily 6 PM Kolkata, exactly at the time (strictly after)", sched(), "Asia/Kolkata", "2026-12-09T12:30:00Z")
case("daily 6 PM Asia/Calcutta (old name)", sched(), "Asia/Calcutta", "2026-12-09T10:12:00Z")
case("daily 12 AM Kolkata", sched(time="00:00"), "Asia/Kolkata", "2026-12-09T10:12:00Z", 4)
case("daily 11:45 PM Kolkata", sched(time="23:45"), "Asia/Kolkata", "2026-12-31T20:00:00Z", 3)
case("daily 9:15 AM UTC", sched(time="09:15"), "UTC", "2026-12-09T09:15:00Z")
case("daily 6 PM Etc/UTC alias", sched(), "Etc/UTC", "2026-12-09T09:15:00Z")
# Every N hours
for n in (2, 3, 4, 6, 8, 12):
    case(f"every {n} hours Kolkata", sched("EVERY_N_HOURS", n), "Asia/Kolkata", "2026-12-09T10:12:00Z", 5)
for n in (2, 3, 4, 6, 8, 12):
    case(f"every {n} hours New York", sched("EVERY_N_HOURS", n), "America/New_York", "2026-12-09T10:12:00Z", 4)
# Hourly
case("hourly Kolkata", sched("HOURLY"), "Asia/Kolkata", "2026-12-09T10:12:00Z", 5)
case("hourly Kolkata at the hour", sched("HOURLY"), "Asia/Kolkata", "2026-12-09T10:30:00Z", 3)
case("hourly UTC", sched("HOURLY"), "UTC", "2026-12-09T23:59:00Z", 3)
# Weekly
case("weekly Mon+Fri 9 AM Kolkata", sched("WEEKLY", time="09:00", weekdays=(1, 5)), "Asia/Kolkata", "2026-12-09T10:12:00Z", 4)
case("weekly Wed 9 AM Kolkata, on the day before the time", sched("WEEKLY", time="09:00", weekdays=(3,)), "Asia/Kolkata", "2026-12-09T03:00:00Z", 3)
case("weekly Sun only 6 PM London", sched("WEEKLY", time="18:00", weekdays=(7,)), "Europe/London", "2026-12-09T10:12:00Z", 3)
case("weekly weekdays 9 AM New York", sched("WEEKLY", time="09:00", weekdays=(1, 2, 3, 4, 5)), "America/New_York", "2026-12-11T15:00:00Z", 3)
case("weekly weekends 10:30 AM", sched("WEEKLY", time="10:30", weekdays=(6, 7)), "Asia/Kolkata", "2026-12-09T10:12:00Z", 3)
case("weekly every day 7:45 PM", sched("WEEKLY", time="19:45", weekdays=(1, 2, 3, 4, 5, 6, 7)), "Asia/Kolkata", "2026-12-09T10:12:00Z", 3)
case("weekly Mon, Wed, Sat 8 AM", sched("WEEKLY", time="08:00", weekdays=(1, 3, 6)), "Europe/London", "2026-12-09T10:12:00Z", 3)
case("weekly with no day", sched("WEEKLY", time="09:00", weekdays=()), "Asia/Kolkata", "2026-12-09T10:12:00Z", 3)
case("weekly Mon 9 AM, many", sched("WEEKLY", time="09:00", weekdays=(1,)), "Asia/Kolkata", "2026-12-09T10:12:00Z", 6)
# New York, clocks forward on 8 March 2026 (2:00 AM does not exist) and back on 1 November 2026 (1:00 AM twice)
case("New York daily 2:30 AM over the skipped hour", sched(time="02:30"), "America/New_York", "2026-03-07T12:00:00Z")
case("New York daily 2:00 AM over the skipped hour", sched(time="02:00"), "America/New_York", "2026-03-07T12:00:00Z")
case("New York daily 3:00 AM on the forward day", sched(time="03:00"), "America/New_York", "2026-03-07T12:00:00Z")
case("New York hourly over the skipped hour", sched("HOURLY"), "America/New_York", "2026-03-08T05:30:00Z", 5)
case("New York every 2 hours over the skipped hour", sched("EVERY_N_HOURS", 2), "America/New_York", "2026-03-08T04:30:00Z", 4)
case("New York daily 1:30 AM on the doubled hour", sched(time="01:30"), "America/New_York", "2026-10-31T12:00:00Z")
case("New York daily 1:00 AM on the doubled hour", sched(time="01:00"), "America/New_York", "2026-10-31T12:00:00Z")
case("New York hourly over the doubled hour", sched("HOURLY"), "America/New_York", "2026-11-01T04:30:00Z", 5)
case("New York hourly inside the second 1 AM", sched("HOURLY"), "America/New_York", "2026-11-01T06:10:00Z", 3)
case("New York every 3 hours over the doubled hour", sched("EVERY_N_HOURS", 3), "America/New_York", "2026-10-31T22:00:00Z", 4)
case("New York weekly Sun 2:15 AM on the forward day", sched("WEEKLY", time="02:15", weekdays=(7,)), "America/New_York", "2026-03-01T12:00:00Z", 3)
# London, forward 29 March 2026 at 1:00 AM, back 25 October 2026 at 2:00 AM
case("London daily 1:15 AM over the skipped hour", sched(time="01:15"), "Europe/London", "2026-03-28T12:00:00Z")
case("London daily 1:30 AM on the doubled hour", sched(time="01:30"), "Europe/London", "2026-10-24T12:00:00Z")
case("London daily 6 PM across the change", sched(), "Europe/London", "2026-03-27T12:00:00Z", 4)
case("London hourly over the skipped hour", sched("HOURLY"), "Europe/London", "2026-03-29T00:10:00Z", 3)
# Lord Howe: a 30-minute change (forward 4 October 2026 2:00 → 2:30, back 5 April 2026 2:00 → 1:30)
case("Lord Howe daily 2:15 AM over the skipped half hour", sched(time="02:15"), "Australia/Lord_Howe", "2026-10-03T00:00:00Z")
case("Lord Howe daily 2:00 AM over the skipped half hour", sched(time="02:00"), "Australia/Lord_Howe", "2026-10-03T00:00:00Z")
case("Lord Howe daily 1:45 AM on the doubled half hour", sched(time="01:45"), "Australia/Lord_Howe", "2026-04-04T00:00:00Z")
case("Lord Howe hourly over the skipped half hour", sched("HOURLY"), "Australia/Lord_Howe", "2026-10-03T14:10:00Z", 4)
case("Lord Howe hourly over the doubled half hour", sched("HOURLY"), "Australia/Lord_Howe", "2026-04-04T13:10:00Z", 4)
# Other places
case("Sydney daily 6 PM (southern summer)", sched(), "Australia/Sydney", "2026-12-09T10:12:00Z")
case("Kathmandu every 4 hours (UTC+5:45)", sched("EVERY_N_HOURS", 4), "Asia/Kathmandu", "2026-12-09T10:12:00Z", 4)
case("Kathmandu old name Asia/Katmandu", sched(), "Asia/Katmandu", "2026-12-09T10:12:00Z")
case("Kyiv old name Europe/Kiev", sched(time="09:00"), "Europe/Kiev", "2026-12-09T10:12:00Z")
case("Chatham daily 6 PM (UTC+13:45)", sched(), "Pacific/Chatham", "2026-12-09T10:12:00Z")
case("Kiribati daily 12 AM (UTC+14)", sched(time="00:00"), "Pacific/Kiritimati", "2026-12-09T10:12:00Z")
case("Honolulu daily 11:45 PM (UTC-10)", sched(time="23:45"), "Pacific/Honolulu", "2026-12-09T10:12:00Z")
case("New York daily over the new year", sched(time="09:00"), "America/New_York", "2026-12-30T20:00:00Z")

out = []
for name, s, zone, after, count in CASES:
    schedule = es.Schedule(s["frequency"], s["everyHours"], s["timeOfDay"], tuple(s["weekdays"]))
    runs = es.next_runs(schedule, zone, at(after), count)
    out.append({"name": name, "schedule": s, "zone": zone, "after": after, "count": count,
                "runs": [iso(r) for r in runs], "words": es.words(schedule)})

WORDS = [sched("HOURLY"), sched("EVERY_N_HOURS", 2), sched("EVERY_N_HOURS", 12), sched(), sched(time="00:00"),
         sched(time="12:00"), sched(time="12:45"), sched(time="09:05"), sched(time="23:15"),
         sched("WEEKLY", time="09:00"), sched("WEEKLY", time="10:00", weekdays=(6, 7)),
         sched("WEEKLY", time="07:30", weekdays=(1, 2, 3, 4, 5, 6, 7)), sched("WEEKLY", time="09:00", weekdays=(1, 3)),
         sched("WEEKLY", time="09:00", weekdays=(5,)), sched("WEEKLY", time="09:00", weekdays=(7, 1)),
         sched("WEEKLY", time="09:00", weekdays=(1, 2, 3, 4, 5, 6)), sched("WEEKLY", time="09:00", weekdays=())]
words = [{"schedule": s, "words": es.words(es.Schedule(s["frequency"], s["everyHours"], s["timeOfDay"], tuple(s["weekdays"])))}
         for s in WORDS]
clocks = [[f"{h:02d}:{m:02d}", es.clock(f"{h:02d}:{m:02d}")] for h in range(24) for m in (0, 15, 30, 45)]

doc = {
    "featureos": "featureos:mail-summary@1.0.0",
    "_about": "Shared schedule cases, generated from backend/app/services/email_schedule.py. Both "
              "frontend/src/lib/emailSchedule.test.ts and backend/tests/test_email_schedule.py check them, so the "
              "dialog's Next summaries are the times the server uses. Regenerate rather than edit by hand.",
    "tzdata": tzdata.IANA_VERSION,
    "renamed": es.RENAMED,
    "cases": out,
    "words": words,
    "clock": clocks,
}
with open(sys.argv[1], "w", encoding="utf-8", newline="\n") as f:
    text = json.dumps(doc, indent=1, ensure_ascii=False)
    f.write(text.replace('{\n "featureos"', '{"featureos"', 1) + "\n")
print(len(out), "cases")
for c in out:
    print(c["name"], c["runs"])
