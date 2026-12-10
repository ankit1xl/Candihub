/* featureos:scheduled-reports-module@1.0.10 */
// Scheduled reports: how a schedule reads on screen. Display helpers only: the next send times themselves come from
// the server (PreviewOut.next_runs), worked out in the report's zone through clock changes. What each send covers
// follows the server's rule (contract §4.1 period_for): daily = the calendar day before, weekly = Monday to Sunday of
// the week before, monthly = the calendar month before.
import type { Cadence } from "@/lib/reports";

export const WEEKDAYS = [
  { n: 1, short: "Mon", long: "Monday" },
  { n: 2, short: "Tue", long: "Tuesday" },
  { n: 3, short: "Wed", long: "Wednesday" },
  { n: 4, short: "Thu", long: "Thursday" },
  { n: 5, short: "Fri", long: "Friday" },
  { n: 6, short: "Sat", long: "Saturday" },
  { n: 7, short: "Sun", long: "Sunday" },
] as const;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"] as const;
const MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"] as const;

/** The minutes a report can go out on (the server stores "HH:MM" on 15-minute steps). */
export const QUARTERS = [0, 15, 30, 45] as const;
/** The time box's three quick picks. */
export const QUICK_TIMES = ["09:00", "13:00", "18:00"] as const;

const pad = (n: number) => String(n).padStart(2, "0");

/** "09:00" → { hour: 9, minute: 0 }; anything unreadable is 9:00. */
export function timeParts(time: string): { hour: number; minute: number } {
  const m = /^(\d{1,2}):(\d{2})$/.exec(time);
  if (!m) return { hour: 9, minute: 0 };
  const hour = Number(m[1]), minute = Number(m[2]);
  return hour < 24 && minute < 60 ? { hour, minute } : { hour: 9, minute: 0 };
}

export const timeString = (hour: number, minute: number) => `${pad(hour)}:${pad(minute)}`;

/** "13:30" → "1:30 PM". */
export function clock12(time: string): string {
  const { hour, minute } = timeParts(time);
  return `${hour % 12 || 12}:${pad(minute)} ${hour < 12 ? "AM" : "PM"}`;
}

export type TypedTime = { ok: true; time: string; note: string | null } | { ok: false; error: string };

/**
 * A time typed by hand: "9", "9:23 am", "9.30pm", "21:47", "0930". Reports go out on the quarter hour, so a time in
 * between is moved to the nearest quarter and the note says so.
 */
export function parseTypedTime(text: string): TypedTime {
  const t = text.trim().toLowerCase().replace(/\s+/g, " ");
  const m = /^(\d{1,2})(?:[:.h ]?(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?$/.exec(t);
  if (!t || !m) return { ok: false, error: "Type a time such as 9:30 AM or 21:30." };
  let hour = Number(m[1]);
  const minute = m[2] === undefined ? 0 : Number(m[2]);
  const half = m[3]?.[0];
  if (minute > 59) return { ok: false, error: "Minutes go up to 59." };
  if (half) {
    if (hour < 1 || hour > 12) return { ok: false, error: "With AM or PM the hour is 1 to 12." };
    hour = (hour % 12) + (half === "p" ? 12 : 0);
  } else if (hour > 23) {
    return { ok: false, error: "Hours go up to 23." };
  }
  let total = hour * 60 + minute;
  const rounded = Math.round(total / 15) * 15;
  const moved = rounded !== total;
  total = rounded % (24 * 60);
  const time = timeString(Math.floor(total / 60), total % 60);
  return { ok: true, time, note: moved ? `Moved to ${clock12(time)}: reports go out on the quarter hour.` : null };
}

/** The calendar date and weekday of an instant in a zone. */
export function dateInZone(iso: string, zone: string): { y: number; m: number; d: number; weekday: number } | null {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  let parts: Intl.DateTimeFormatPart[];
  try {
    parts = new Intl.DateTimeFormat("en-GB", { timeZone: zone, year: "numeric", month: "numeric", day: "numeric" }).formatToParts(at);
  } catch {
    parts = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", year: "numeric", month: "numeric", day: "numeric" }).formatToParts(at);
  }
  const get = (t: string) => Number(parts.find((p) => p.type === t)?.value);
  const y = get("year"), m = get("month"), d = get("day");
  const weekday = ((new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7) + 1;
  return { y, m, d, weekday };
}

type Ymd = { y: number; m: number; d: number };
const asUtc = ({ y, m, d }: Ymd) => new Date(Date.UTC(y, m - 1, d));
const fromUtc = (t: Date): Ymd => ({ y: t.getUTCFullYear(), m: t.getUTCMonth() + 1, d: t.getUTCDate() });
const addDays = (a: Ymd, n: number) => fromUtc(new Date(asUtc(a).getTime() + n * 86_400_000));
const weekdayOf = (a: Ymd) => ((asUtc(a).getUTCDay() + 6) % 7) + 1;

/** "Tue 17 Nov 2026". */
export const dayLabel = (a: Ymd) => `${WEEKDAYS[weekdayOf(a) - 1]!.short} ${a.d} ${MONTHS[a.m - 1]} ${a.y}`;

/** "9 Nov – 15 Nov 2026", or with both years when the range crosses one. */
export function rangeLabel(a: Ymd, b: Ymd): string {
  return a.y === b.y
    ? `${a.d} ${MONTHS[a.m - 1]} – ${b.d} ${MONTHS[b.m - 1]} ${b.y}`
    : `${a.d} ${MONTHS[a.m - 1]} ${a.y} – ${b.d} ${MONTHS[b.m - 1]} ${b.y}`;
}

/** The closed period a send covers (contract period_for), as dates in the report's zone. */
export function coveredPeriod(cadence: Cadence, sendAt: string, zone: string): { from: Ymd; to: Ymd } | null {
  const day = dateInZone(sendAt, zone);
  if (!day) return null;
  if (cadence === "daily") {
    const prev = addDays(day, -1);
    return { from: prev, to: prev };
  }
  if (cadence === "weekly") {
    const monday = addDays(day, -(day.weekday - 1));
    return { from: addDays(monday, -7), to: addDays(monday, -1) };
  }
  const first = { y: day.m === 1 ? day.y - 1 : day.y, m: day.m === 1 ? 12 : day.m - 1, d: 1 };
  return { from: first, to: addDays({ y: day.y, m: day.m, d: 1 }, -1) };
}

/** "covers 9 Nov – 15 Nov 2026" · "covers Tue 17 Nov 2026" · "covers October 2026". */
export function coversLabel(cadence: Cadence, sendAt: string, zone: string): string | null {
  const p = coveredPeriod(cadence, sendAt, zone);
  if (!p) return null;
  if (cadence === "daily") return `covers ${dayLabel(p.from)}`;
  if (cadence === "monthly") return `covers ${MONTHS_LONG[p.from.m - 1]} ${p.from.y}`;
  return `covers ${rangeLabel(p.from, p.to)}`;
}

/** The line under How often. */
export function cadenceHint(cadence: Cadence): string {
  if (cadence === "daily") return "Each email covers the whole day before the day it is sent.";
  if (cadence === "weekly") return "Each email covers Monday to Sunday of the week before.";
  return "Each email covers the whole calendar month before.";
}

/** Monthly on the 29th, 30th or 31st says what happens in a short month, before it is saved. */
export function monthDayNote(day: number): string | null {
  if (day < 29) return null;
  const short = day === 29 ? "February in a year that is not a leap year" : day === 30 ? "February" : "February, April, June, September and November";
  return `In months without a ${ordinal(day)} (${short}) it goes on the last day of the month.`;
}

export function ordinal(n: number): string {
  const s = n % 100 >= 11 && n % 100 <= 13 ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th");
  return `${n}${s}`;
}

/** Login history, "Same dates as the report": what each email lists, with the next email's real dates (part 173). */
export function loginReportLine(cadence: Cadence, nextSendAt: string | null, zone: string): string {
  const unit = cadence === "daily" ? "day" : cadence === "weekly" ? "week" : "month";
  const head = `This is a ${cadence} report, so every email has only that ${unit}'s logins.`;
  const p = nextSendAt ? coveredPeriod(cadence, nextSendAt, zone) : null;
  if (!p) return head;
  const dates = cadence === "daily" ? dayLabel(p.from) : rangeLabel(p.from, p.to);
  return `${head} Next email: ${dates}.`;
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;
function isoDay(s: string | null): Ymd | null {
  const m = s ? ISO_DATE.exec(s) : null;
  if (!m) return null;
  const a = { y: Number(m[1]), m: Number(m[2]), d: Number(m[3]) };
  const back = fromUtc(asUtc(a));
  return back.y === a.y && back.m === a.m && back.d === a.d ? a : null;
}

/** Both dates counted: 1 Nov – 1 Nov is one day. */
export function daysInclusive(from: string, to: string): number | null {
  const a = isoDay(from), b = isoDay(to);
  if (!a || !b) return null;
  return Math.round((asUtc(b).getTime() - asUtc(a).getTime()) / 86_400_000) + 1;
}

/** Custom login dates, refused beside the field: missing, reversed, or longer than the limit (part 173). */
export function customDatesErrors(from: string | null, to: string | null, maxDays: number): Record<string, string> {
  const out: Record<string, string> = {};
  if (!isoDay(from)) out["login.date_from"] = "Choose the first day.";
  if (!isoDay(to)) out["login.date_to"] = "Choose the last day.";
  if (Object.keys(out).length) return out;
  const n = daysInclusive(from!, to!)!;
  if (n < 1) out["login.date_to"] = "The last day is before the first day.";
  else if (n > maxDays) out["login.date_to"] = `Choose at most ${maxDays} days. These dates are ${n.toLocaleString("en-US")} days.`;
  return out;
}

/** "Mon 16 Nov 2026, 9:00 AM" in a zone (sent history, run details). */
export function whenLabel(iso: string | null, zone: string): string {
  if (!iso) return "—";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "—";
  const opts: Intl.DateTimeFormatOptions = { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit", hour12: true };
  let parts: Intl.DateTimeFormatPart[];
  try {
    parts = new Intl.DateTimeFormat("en-GB", { ...opts, timeZone: zone }).formatToParts(at);
  } catch {
    parts = new Intl.DateTimeFormat("en-GB", { ...opts, timeZone: "UTC" }).formatToParts(at);
  }
  const get = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  return `${get("weekday")} ${get("day")} ${get("month")} ${get("year")}, ${get("hour")}:${get("minute")} ${get("dayPeriod").toUpperCase()}`;
}
