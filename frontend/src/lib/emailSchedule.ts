/* featureos:mail-summary@1.0.0 */
// Summary schedules on the screen: the next run times, the schedule in words, and the time zone list and search.
// nextRuns is a line-for-line port of backend/app/services/email_schedule.py: both are checked against the same cases
// (emailSchedule.vectors.json), so the "Next summaries" the dialog shows are the times the server uses.
import type { ScheduleValue } from "@/lib/emailSettings";

const MINUTE = 60_000;
const DAY = 86_400_000;
const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"] as const;

/* ---------------------------------------------------------------- zone names */

/** Old zone names, shown and stored under the current name. The same map as RENAMED in email_schedule.py. */
export const RENAMED: Readonly<Record<string, string>> = {
  "Asia/Calcutta": "Asia/Kolkata", "Asia/Saigon": "Asia/Ho_Chi_Minh", "Asia/Katmandu": "Asia/Kathmandu",
  "Asia/Rangoon": "Asia/Yangon", "Europe/Kiev": "Europe/Kyiv", "Atlantic/Faeroe": "Atlantic/Faroe",
  "America/Buenos_Aires": "America/Argentina/Buenos_Aires", "Etc/UTC": "UTC", "Etc/GMT": "UTC", "GMT": "UTC",
  "Universal": "UTC", "Zulu": "UTC", "Etc/Universal": "UTC", "Etc/Zulu": "UTC", "UCT": "UTC", "Etc/UCT": "UTC",
};

export function canonicalZone(z: string): string {
  return Object.prototype.hasOwnProperty.call(RENAMED, z) ? RENAMED[z] : z;
}

/* ---------------------------------------------------------------- wall clock in a zone */

// One formatter per zone, kept: making hundreds of them on each key press is slow. null = the browser does not know
// the zone.
const formatters = new Map<string, Intl.DateTimeFormat | null>();

function formatter(zone: string): Intl.DateTimeFormat | null {
  let f = formatters.get(zone);
  if (f === undefined) {
    try {
      f = new Intl.DateTimeFormat("en-US", {
        timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric",
        hour: "numeric", minute: "numeric", second: "numeric",
      });
    } catch {
      f = null;
    }
    formatters.set(zone, f);
  }
  return f;
}

/** True when the browser can show times in this zone (old names included). */
export function knownZone(zone: string): boolean {
  return typeof zone === "string" && zone !== "" && formatter(canonicalZone(zone)) !== null;
}

/** The zone the browser can use: the canonical name, or UTC when unknown. */
function usable(zone: string): string {
  const z = canonicalZone(zone);
  return formatter(z) ? z : "UTC";
}

interface Wall { year: number; month: number; day: number; hour: number; minute: number; second: number }

function wallOf(ms: number, zone: string): Wall {
  const f = formatter(zone) ?? formatter("UTC")!;
  const w: Wall = { year: 0, month: 0, day: 0, hour: 0, minute: 0, second: 0 };
  for (const p of f.formatToParts(ms)) {
    if (p.type === "year" || p.type === "month" || p.type === "day" || p.type === "hour" || p.type === "minute" || p.type === "second") {
      w[p.type] = Number(p.value);
    }
  }
  if (w.hour === 24) w.hour = 0; // older engines write midnight as 24
  return w;
}

/** Minutes the zone is ahead of UTC at this instant. */
function offsetAt(ms: number, zone: string): number {
  const w = wallOf(ms, zone);
  const asUtc = Date.UTC(w.year, w.month - 1, w.day, w.hour, w.minute, w.second);
  return Math.round((asUtc - Math.floor(ms / 1000) * 1000) / MINUTE);
}

/** The earliest instant whose wall-clock time in the zone is `wall` (a UTC-based millisecond count), or null when
 * daylight saving skips that time. */
function exactInstant(wall: number, zone: string): number | null {
  const offsets = new Set([offsetAt(wall - DAY, zone), offsetAt(wall, zone), offsetAt(wall + DAY, zone)]);
  for (const o of [...offsets]) offsets.add(offsetAt(wall - o * MINUTE, zone));
  let best: number | null = null;
  for (const o of offsets) {
    const at = wall - o * MINUTE;
    if (offsetAt(at, zone) === o && (best === null || at < best)) best = at;
  }
  return best;
}

/** email_schedule.from_zone: the instant of a wall-clock time. Twice that day (clocks back): the first. Skipped
 * (clocks forward): the first valid minute after it. */
function fromZone(dayUtc: number, hour: number, minute: number, zone: string): number {
  const wall = dayUtc + hour * 3_600_000 + minute * MINUTE;
  const first = exactInstant(wall, zone);
  if (first !== null) return first;
  for (let step = 1; step <= 24 * 60; step++) {
    const at = exactInstant(wall + step * MINUTE, zone);
    if (at !== null) return at;
  }
  return wall - offsetAt(wall, zone) * MINUTE; // no zone has a gap of a day; kept for safety
}

/* ---------------------------------------------------------------- schedules */

function hm(timeOfDay: string): [number, number] | null {
  const m = /^(\d{1,2}):(\d{2})$/.exec(timeOfDay ?? "");
  if (!m) return null;
  const h = Number(m[1]), mi = Number(m[2]);
  return h < 24 && mi < 60 ? [h, mi] : null;
}

function times(s: ScheduleValue): [number, number][] {
  if (s.frequency === "HOURLY") return Array.from({ length: 24 }, (_, h) => [h, 0] as [number, number]);
  if (s.frequency === "EVERY_N_HOURS") {
    const n = s.everyHours;
    if (!Number.isInteger(n) || n < 1) return [];
    return Array.from({ length: 24 }, (_, h) => h).filter((h) => h % n === 0).map((h) => [h, 0] as [number, number]);
  }
  const t = hm(s.timeOfDay);
  return t ? [t] : [];
}

/** The next `count` run times strictly after `after`, wall-clock times in `zone` (§9). Weekly with no day: none. */
export function nextRuns(s: ScheduleValue, zone: string, after: Date, count = 3): Date[] {
  if (s.frequency === "WEEKLY" && !s.weekdays.length) return [];
  const z = usable(zone);
  const afterMs = after.getTime();
  if (!Number.isFinite(afterMs) || count < 1) return [];
  const local = wallOf(afterMs, z);
  const start = Date.UTC(local.year, local.month - 1, local.day - 1); // a skipped time can move past midnight
  const list = times(s);
  const out: number[] = [];
  for (let k = 0; k < 7 * count + 9; k++) {
    const day = start + k * DAY;
    const weekday = new Date(day).getUTCDay() || 7; // 1 = Monday … 7 = Sunday
    if (s.frequency === "WEEKLY" && !s.weekdays.includes(weekday)) continue;
    for (const [h, m] of list) {
      const at = fromZone(day, h, m, z);
      if (at > afterMs && (!out.length || at > out[out.length - 1])) {
        out.push(at);
        if (out.length === count) return out.map((t) => new Date(t));
      }
    }
  }
  return out.map((t) => new Date(t));
}

/** "18:00" → "6:00 PM". */
export function clock(timeOfDay: string): string {
  const t = hm(timeOfDay);
  if (!t) return timeOfDay;
  const [h, m] = t;
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}

/** The schedule in words: Every hour · Every 4 hours · Daily at 6:00 PM · Weekdays at 9:00 AM · Mon, Wed at 9:00 AM. */
export function scheduleWords(s: ScheduleValue): string {
  if (s.frequency === "HOURLY") return "Every hour";
  if (s.frequency === "EVERY_N_HOURS") return `Every ${s.everyHours} hours`;
  const at = clock(s.timeOfDay);
  if (s.frequency === "DAILY") return `Daily at ${at}`;
  const days = [...new Set(s.weekdays)].sort((a, b) => a - b);
  const key = days.join(",");
  if (key === "1,2,3,4,5") return `Weekdays at ${at}`;
  if (key === "6,7") return `Weekends at ${at}`;
  if (key === "1,2,3,4,5,6,7") return `Every day at ${at}`;
  return `${days.map((d) => DAY_NAMES[d - 1]).join(", ")} at ${at}`;
}

/** "HH:MM" from hour and minute numbers (the time box keeps numbers, not text). */
export function timeOf(hour: number, minute: number): string {
  return `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
}

/** Hour and minute numbers of "HH:MM"; 18:00 when the text is not a time. */
export function partsOf(timeOfDay: string): { hour: number; minute: number } {
  const t = hm(timeOfDay) ?? [18, 0];
  return { hour: t[0], minute: t[1] };
}

/* ---------------------------------------------------------------- labels */

function dayNumber(w: Wall): number {
  return Math.round(Date.UTC(w.year, w.month - 1, w.day) / DAY);
}

function clockOf(w: Wall): string {
  return `${w.hour % 12 || 12}:${String(w.minute).padStart(2, "0")} ${w.hour < 12 ? "AM" : "PM"}`;
}

/** "Today, 6:00 PM" / "Tomorrow, 9:00 AM" / "Fri 27 Nov, 5:00 PM", in the zone. */
export function runLabel(d: Date, zone: string, now: Date = new Date()): string {
  const z = usable(zone);
  const w = wallOf(d.getTime(), z);
  const diff = dayNumber(w) - dayNumber(wallOf(now.getTime(), z));
  if (diff === 0) return `Today, ${clockOf(w)}`;
  if (diff === 1) return `Tomorrow, ${clockOf(w)}`;
  const weekday = new Date(Date.UTC(w.year, w.month - 1, w.day)).getUTCDay() || 7;
  return `${DAY_NAMES[weekday - 1]} ${w.day} ${MONTHS[w.month - 1]}, ${clockOf(w)}`;
}

/** "UTC+5:30", "UTC-5", "UTC+0". */
export function offsetLabel(minutes: number): string {
  const sign = minutes < 0 ? "-" : "+";
  const a = Math.abs(minutes);
  const h = Math.floor(a / 60), m = a % 60;
  return `UTC${sign}${h}${m ? `:${String(m).padStart(2, "0")}` : ""}`;
}

/** The browser's own zone (canonical), or UTC when it cannot tell. */
export function browserZone(): string {
  try {
    const z = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (z && knownZone(z)) return canonicalZone(z);
  } catch {
    /* fall through */
  }
  return "UTC";
}

/* ---------------------------------------------------------------- places */

const REGION_NAMES: Record<string, string> = {
  Africa: "Africa", America: "America", Antarctica: "Antarctica", Arctic: "Arctic", Asia: "Asia", Atlantic: "Atlantic",
  Australia: "Australia", Europe: "Europe", Indian: "Indian Ocean", Pacific: "Pacific",
};
/** Region headings in the time zone view, in this order. */
export const REGION_ORDER = [...Object.values(REGION_NAMES), "Other"];

// Country names and extra search words (short names, other cities). Listed first = suggested first when a search
// matches several equally well ("ist" → Kolkata before Dublin and Jerusalem).
const WORDS: [zone: string, country: string, also: string][] = [
  ["Asia/Kolkata", "India", "IST Mumbai Bombay Delhi New Delhi Bengaluru Bangalore Chennai Madras Hyderabad Pune Calcutta Ahmedabad"],
  ["America/New_York", "United States, Eastern", "USA US EST EDT ET Eastern Washington Boston Miami Atlanta Philadelphia NYC"],
  ["America/Chicago", "United States, Central", "USA US CST CDT CT Central Dallas Houston Austin Minneapolis"],
  ["America/Denver", "United States, Mountain", "USA US MST MDT MT Mountain Salt Lake City"],
  ["America/Phoenix", "United States, Arizona", "USA US MST Arizona"],
  ["America/Los_Angeles", "United States, Pacific", "USA US PST PDT PT Pacific San Francisco Seattle LA Silicon Valley"],
  ["America/Anchorage", "United States, Alaska", "USA US AKST AKDT Alaska"],
  ["Pacific/Honolulu", "United States, Hawaii", "USA US HST Hawaii"],
  ["Europe/London", "United Kingdom", "UK GB GMT BST England Britain Scotland Wales Manchester Edinburgh"],
  ["Europe/Dublin", "Ireland", "IST GMT"],
  ["Asia/Jerusalem", "Israel", "IST IDT Tel Aviv"],
  ["UTC", "Coordinated Universal Time", "GMT Z Zulu Greenwich Universal"],
  ["Asia/Dubai", "United Arab Emirates", "UAE GST Abu Dhabi Sharjah"],
  ["Asia/Singapore", "Singapore", "SGT"],
  ["Asia/Tokyo", "Japan", "JST Osaka"],
  ["Asia/Shanghai", "China", "Beijing Shenzhen Guangzhou"],
  ["Asia/Hong_Kong", "Hong Kong", "HKT"],
  ["Europe/Berlin", "Germany", "CET CEST Munich Frankfurt Hamburg Cologne"],
  ["Europe/Paris", "France", "CET CEST Lyon Marseille"],
  ["Europe/Amsterdam", "Netherlands", "CET CEST Rotterdam Holland"],
  ["Europe/Madrid", "Spain", "CET CEST Barcelona"],
  ["Europe/Rome", "Italy", "CET CEST Milan"],
  ["Europe/Zurich", "Switzerland", "CET CEST Geneva Bern"],
  ["Europe/Brussels", "Belgium", "CET CEST"],
  ["Europe/Stockholm", "Sweden", "CET CEST"],
  ["Europe/Vienna", "Austria", "CET CEST"],
  ["Europe/Warsaw", "Poland", "CET CEST Krakow"],
  ["Europe/Lisbon", "Portugal", "WET WEST Porto"],
  ["Europe/Athens", "Greece", "EET EEST"],
  ["Europe/Helsinki", "Finland", "EET EEST"],
  ["Europe/Kyiv", "Ukraine", "EET EEST Kiev"],
  ["Europe/Bucharest", "Romania", "EET EEST"],
  ["Europe/Istanbul", "Türkiye", "TRT Turkey Ankara"],
  ["Europe/Moscow", "Russia, Moscow", "MSK Saint Petersburg"],
  ["Australia/Sydney", "Australia, Eastern", "AEST AEDT Canberra NSW"],
  ["Australia/Melbourne", "Australia, Eastern", "AEST AEDT Victoria"],
  ["Australia/Brisbane", "Australia, Queensland", "AEST Queensland"],
  ["Australia/Adelaide", "Australia, Central", "ACST ACDT"],
  ["Australia/Perth", "Australia, Western", "AWST"],
  ["Pacific/Auckland", "New Zealand", "NZST NZDT Wellington"],
  ["Asia/Karachi", "Pakistan", "PKT Lahore Islamabad"],
  ["Asia/Dhaka", "Bangladesh", "Chittagong"],
  ["Asia/Kathmandu", "Nepal", "NPT Katmandu"],
  ["Asia/Colombo", "Sri Lanka", "SLST"],
  ["Asia/Riyadh", "Saudi Arabia", "KSA AST Jeddah Mecca"],
  ["Asia/Qatar", "Qatar", "AST Doha"],
  ["Asia/Tehran", "Iran", "IRST"],
  ["Asia/Bangkok", "Thailand", "ICT"],
  ["Asia/Ho_Chi_Minh", "Vietnam", "ICT Saigon Hanoi"],
  ["Asia/Jakarta", "Indonesia, Western", "WIB"],
  ["Asia/Kuala_Lumpur", "Malaysia", "MYT"],
  ["Asia/Manila", "Philippines", "PHT"],
  ["Asia/Seoul", "South Korea", "KST Korea"],
  ["Asia/Taipei", "Taiwan", "CST"],
  ["Asia/Yangon", "Myanmar", "MMT Rangoon Burma"],
  ["Africa/Johannesburg", "South Africa", "SAST Cape Town Pretoria Durban"],
  ["Africa/Lagos", "Nigeria", "WAT Abuja"],
  ["Africa/Nairobi", "Kenya", "EAT"],
  ["Africa/Cairo", "Egypt", "EET"],
  ["America/Toronto", "Canada, Eastern", "EST EDT Ottawa Montreal"],
  ["America/Vancouver", "Canada, Pacific", "PST PDT British Columbia"],
  ["America/Halifax", "Canada, Atlantic", "AST ADT"],
  ["America/St_Johns", "Canada, Newfoundland", "NST NDT Newfoundland"],
  ["America/Mexico_City", "Mexico", "CST"],
  ["America/Sao_Paulo", "Brazil", "BRT Rio de Janeiro Brasilia"],
  ["America/Argentina/Buenos_Aires", "Argentina", "ART"],
  ["America/Bogota", "Colombia", "COT"],
  ["America/Lima", "Peru", "PET"],
  ["America/Santiago", "Chile", "CLT"],
];
const WORDS_BY_ZONE = new Map(WORDS.map(([z, country, also], i) => [z, { country, also, rank: i }]));

let zoneCountry: Map<string, { cc: string; link: boolean }> | null = null;

function countryTable(): Map<string, { cc: string; link: boolean }> {
  if (!zoneCountry) {
    zoneCountry = new Map();
    for (const [region, text] of Object.entries(ZONE_COUNTRY)) {
      for (const item of text.split(" ")) {
        const m = /^(.+)([:=])([A-Z]{2})$/.exec(item);
        if (m) zoneCountry.set(`${region}/${m[1]}`, { cc: m[3], link: m[2] === "=" });
      }
    }
  }
  return zoneCountry;
}

const spaced = (s: string) => s.replace(/_/g, " ");

interface Place {
  zone: string;
  city: string;
  country: string;
  region: string;
  /** Lower-case words without accents, by field: city, then country and other names, then region. */
  cityWords: string[];
  otherWords: string[];
  regionWords: string[];
  /** The whole city and the whole zone id, for phrases like "new york" or "buenos aires". */
  phrases: string[];
  rank: number;
}

function fold(s: string): string {
  return s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}

function words(s: string): string[] {
  return fold(s).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
}

const places = new Map<string, Place>();

function place(zoneName: string): Place {
  const zone = canonicalZone(zoneName);
  let p = places.get(zone);
  if (p) return p;
  const parts = zone.split("/");
  const extra = WORDS_BY_ZONE.get(zone);
  let city: string, country = "", region: string;
  if (zone === "UTC") {
    city = "UTC";
    region = "Other";
  } else if (parts[0] === "Etc" || parts.length === 1) {
    // Etc/GMT+5 and friends: the sign is reversed in the name, so show the real offset instead.
    city = parts[0] === "Etc" && /^GMT[+-]\d+$/.test(parts[1] ?? "") ? offsetLabel(-Number(parts[1].slice(3)) * 60) : spaced(zone);
    region = "Other";
  } else {
    city = spaced(parts[parts.length - 1]);
    region = REGION_NAMES[parts[0]] ?? "Other";
    const cc = countryTable().get(zone)?.cc;
    if (cc) {
      country = COUNTRY_NAMES[cc] ?? "";
      const area = parts.length > 2 ? spaced(parts[1]) : "";
      if (country && area && fold(area) !== fold(country)) country = `${country}, ${area}`;
    }
  }
  if (extra) country = extra.country;
  p = {
    zone, city, country, region,
    cityWords: words(city),
    otherWords: [...words(country), ...words(extra?.also ?? ""), ...words(parts.slice(0, -1).join(" "))],
    regionWords: words(region),
    phrases: [fold(city), fold(spaced(zone).replace(/\//g, " "))],
    rank: extra ? extra.rank : WORDS.length,
  };
  places.set(zone, p);
  return p;
}

export interface ZoneDetails {
  zone: string;
  city: string;
  /** The country (with the area for big countries), else "". */
  country: string;
  region: string;
  /** "UTC+5:30" */
  offset: string;
  /** The time there now: "3:42 PM". */
  time: string;
}

/** City, country, region, the offset and the time there now. */
export function zoneInfo(z: string, now: Date = new Date()): ZoneDetails {
  const p = place(usable(z));
  const ms = now.getTime();
  return { zone: p.zone, city: p.city, country: p.country, region: p.region, offset: offsetLabel(offsetAt(ms, p.zone)), time: clockOf(wallOf(ms, p.zone)) };
}

/* ---------------------------------------------------------------- the zone list */

let zones: string[] | null = null;

/** Every zone the browser knows, under its current name, without duplicates, plus UTC; sorted. */
export function zoneList(): string[] {
  if (zones) return zones;
  let names: string[] = [];
  try {
    const intl = Intl as typeof Intl & { supportedValuesOf?: (key: string) => string[] };
    names = intl.supportedValuesOf?.("timeZone") ?? [];
  } catch {
    names = [];
  }
  if (!names.length) names = [...countryTable().entries()].filter(([, v]) => !v.link).map(([z]) => z);
  zones = [...new Set([...names.map(canonicalZone), "UTC"])].filter((z) => formatter(z) !== null).sort();
  return zones;
}

export interface ZoneRow extends ZoneDetails {
  /** Minutes ahead of UTC now. */
  minutes: number;
}

let rowCache: { minute: number; rows: ZoneRow[] } | null = null;

/** Every zone with its time and offset now. Worked out once a minute. */
export function zoneRows(now: Date = new Date()): ZoneRow[] {
  const minute = Math.floor(now.getTime() / MINUTE);
  if (rowCache?.minute === minute) return rowCache.rows;
  const rows = zoneList().map((z) => row(z, now));
  rowCache = { minute, rows };
  return rows;
}

function row(z: string, now: Date): ZoneRow {
  const p = place(z);
  const ms = now.getTime();
  const minutes = offsetAt(ms, p.zone);
  return { zone: p.zone, city: p.city, country: p.country, region: p.region, offset: offsetLabel(minutes), minutes, time: clockOf(wallOf(ms, p.zone)) };
}

/** One row for a zone (also one the list does not have). */
export function zoneRow(z: string, now: Date = new Date()): ZoneRow {
  return row(usable(z), now);
}

/** Suggested: the chosen zone, the browser's zone and UTC, without repeats. */
export function suggestedZones(chosen: string, now: Date = new Date()): ZoneRow[] {
  const seen = new Set<string>();
  const out: ZoneRow[] = [];
  for (const z of [chosen, browserZone(), "UTC"]) {
    const r = zoneRow(z, now);
    if (!seen.has(r.zone)) {
      seen.add(r.zone);
      out.push(r);
    }
  }
  return out;
}

/** Rows under one heading per region, in REGION_ORDER, cities A–Z. */
export function byRegion(rows: ZoneRow[]): { region: string; rows: ZoneRow[] }[] {
  const groups = new Map<string, ZoneRow[]>();
  for (const r of rows) {
    const g = groups.get(r.region);
    if (g) g.push(r);
    else groups.set(r.region, [r]);
  }
  return REGION_ORDER.filter((r) => groups.has(r)).map((region) => ({
    region,
    rows: groups.get(region)!.slice().sort((a, b) => a.city.localeCompare(b.city, "en") || a.zone.localeCompare(b.zone)),
  }));
}

export const MAX_RESULTS = 80;

/** "+5:30", "-5", "UTC+1", "gmt -3:30", "5:30" → the offset asked for (sign null = either). */
function offsetQuery(q: string): { sign: 1 | -1 | null; hours: number; minutes: number | null } | null {
  const m = /^(?:utc|gmt)?\s*([+\-−])?\s*(\d{1,2})(?:[:.h]?(\d{2}))?$/i.exec(q.trim());
  if (!m) return null;
  const hours = Number(m[2]);
  const minutes = m[3] === undefined ? null : Number(m[3]);
  if (hours > 14 || (minutes !== null && minutes > 59)) return null;
  // "utc" or a sign or a colon makes it an offset; a bare number too (no place name has digits).
  return { sign: m[1] ? (m[1] === "+" ? 1 : -1) : null, hours, minutes };
}

function matchWord(token: string, list: string[]): 0 | 1 | 2 | null {
  let best: 0 | 1 | 2 | null = null;
  for (const w of list) {
    if (w === token) return 0;
    if (w.startsWith(token)) best = 1;
    else if (best === null && w.includes(token)) best = 2;
  }
  return best;
}

/** Search by city, country, region, short names (IST, EST, PST, CET …) or offset ("+5:30"). Whole-word matches come
 * first ("india" gives Kolkata before Indiana). At most MAX_RESULTS rows; `total` counts them all. */
export function searchZones(query: string, now: Date = new Date()): { rows: ZoneRow[]; total: number } {
  const q = fold(query).trim().replace(/\s+/g, " ");
  const rows = zoneRows(now);
  if (!q) return { rows: [], total: 0 };
  const scored: { r: ZoneRow; score: number; rank: number }[] = [];
  const off = offsetQuery(q);
  if (off) {
    for (const r of rows) {
      const a = Math.abs(r.minutes);
      const sign = r.minutes < 0 ? -1 : 1;
      if (off.sign !== null && r.minutes !== 0 && sign !== off.sign) continue;
      if (Math.floor(a / 60) !== off.hours) continue;
      const exact = off.minutes === null ? a % 60 === 0 : a % 60 === off.minutes;
      if (!exact && off.minutes !== null) continue;
      scored.push({ r, score: exact ? 0 : 1, rank: place(r.zone).rank });
    }
  } else {
    const tokens = q.split(" ");
    for (const r of rows) {
      const p = place(r.zone);
      // The whole query is the city or the zone ("new york", "asia/kolkata"): first of all.
      let score: number | null = p.phrases.includes(q) ? -1 : 0;
      if (score === 0) {
        for (const t of tokens) {
          const c = matchWord(t, p.cityWords), o = matchWord(t, p.otherWords), g = matchWord(t, p.regionWords);
          // Whole word, then start of a word, then inside a word; field order breaks ties inside one kind of match:
          // city, then country and other names, then region.
          const best = Math.min(c === null ? 99 : c * 3, o === null ? 99 : o * 3 + 1, g === null ? 99 : g * 3 + 2);
          if (best === 99) {
            score = null; // every word must match somewhere
            break;
          }
          score += best;
        }
      }
      if (score !== null) scored.push({ r, score, rank: p.rank });
    }
  }
  scored.sort((a, b) => a.score - b.score || a.rank - b.rank || a.r.city.localeCompare(b.r.city, "en") || a.r.zone.localeCompare(b.r.zone));
  return { rows: scored.slice(0, MAX_RESULTS).map((s) => s.r), total: scored.length };
}

/* ---------------------------------------------------------------- generated tables */
// From tzdata's zone.tab and the links in tzdata.zi (country names in English). Searching and the country under each
// city use them; times always come from the browser.

const COUNTRY_NAMES: Record<string, string> = {
  AD: "Andorra", AE: "United Arab Emirates", AF: "Afghanistan", AG: "Antigua & Barbuda", AI: "Anguilla",
  AL: "Albania", AM: "Armenia", AO: "Angola", AQ: "Antarctica", AR: "Argentina", AS: "American Samoa", AT: "Austria",
  AU: "Australia", AW: "Aruba", AX: "Åland Islands", AZ: "Azerbaijan", BA: "Bosnia & Herzegovina", BB: "Barbados",
  BD: "Bangladesh", BE: "Belgium", BF: "Burkina Faso", BG: "Bulgaria", BH: "Bahrain", BI: "Burundi", BJ: "Benin",
  BL: "St. Barthélemy", BM: "Bermuda", BN: "Brunei", BO: "Bolivia", BQ: "Caribbean Netherlands", BR: "Brazil",
  BS: "Bahamas", BT: "Bhutan", BW: "Botswana", BY: "Belarus", BZ: "Belize", CA: "Canada",
  CC: "Cocos (Keeling) Islands", CD: "DR Congo", CF: "Central African Republic", CG: "Congo", CH: "Switzerland",
  CI: "Côte d’Ivoire", CK: "Cook Islands", CL: "Chile", CM: "Cameroon", CN: "China", CO: "Colombia", CR: "Costa Rica",
  CU: "Cuba", CV: "Cape Verde", CW: "Curaçao", CX: "Christmas Island", CY: "Cyprus", CZ: "Czechia", DE: "Germany",
  DJ: "Djibouti", DK: "Denmark", DM: "Dominica", DO: "Dominican Republic", DZ: "Algeria", EC: "Ecuador",
  EE: "Estonia", EG: "Egypt", EH: "Western Sahara", ER: "Eritrea", ES: "Spain", ET: "Ethiopia", FI: "Finland",
  FJ: "Fiji", FK: "Falkland Islands", FM: "Micronesia", FO: "Faroe Islands", FR: "France", GA: "Gabon",
  GB: "United Kingdom", GD: "Grenada", GE: "Georgia", GF: "French Guiana", GG: "Guernsey", GH: "Ghana",
  GI: "Gibraltar", GL: "Greenland", GM: "Gambia", GN: "Guinea", GP: "Guadeloupe", GQ: "Equatorial Guinea",
  GR: "Greece", GS: "South Georgia & South Sandwich Islands", GT: "Guatemala", GU: "Guam", GW: "Guinea-Bissau",
  GY: "Guyana", HK: "Hong Kong", HN: "Honduras", HR: "Croatia", HT: "Haiti", HU: "Hungary", ID: "Indonesia",
  IE: "Ireland", IL: "Israel", IM: "Isle of Man", IN: "India", IO: "British Indian Ocean Territory", IQ: "Iraq",
  IR: "Iran", IS: "Iceland", IT: "Italy", JE: "Jersey", JM: "Jamaica", JO: "Jordan", JP: "Japan", KE: "Kenya",
  KG: "Kyrgyzstan", KH: "Cambodia", KI: "Kiribati", KM: "Comoros", KN: "St. Kitts & Nevis", KP: "North Korea",
  KR: "South Korea", KW: "Kuwait", KY: "Cayman Islands", KZ: "Kazakhstan", LA: "Laos", LB: "Lebanon", LC: "St. Lucia",
  LI: "Liechtenstein", LK: "Sri Lanka", LR: "Liberia", LS: "Lesotho", LT: "Lithuania", LU: "Luxembourg", LV: "Latvia",
  LY: "Libya", MA: "Morocco", MC: "Monaco", MD: "Moldova", ME: "Montenegro", MF: "St. Martin", MG: "Madagascar",
  MH: "Marshall Islands", MK: "North Macedonia", ML: "Mali", MM: "Myanmar", MN: "Mongolia", MO: "Macao",
  MP: "Northern Mariana Islands", MQ: "Martinique", MR: "Mauritania", MS: "Montserrat", MT: "Malta", MU: "Mauritius",
  MV: "Maldives", MW: "Malawi", MX: "Mexico", MY: "Malaysia", MZ: "Mozambique", NA: "Namibia", NC: "New Caledonia",
  NE: "Niger", NF: "Norfolk Island", NG: "Nigeria", NI: "Nicaragua", NL: "Netherlands", NO: "Norway", NP: "Nepal",
  NR: "Nauru", NU: "Niue", NZ: "New Zealand", OM: "Oman", PA: "Panama", PE: "Peru", PF: "French Polynesia",
  PG: "Papua New Guinea", PH: "Philippines", PK: "Pakistan", PL: "Poland", PM: "St. Pierre & Miquelon",
  PN: "Pitcairn Islands", PR: "Puerto Rico", PS: "Palestine", PT: "Portugal", PW: "Palau", PY: "Paraguay",
  QA: "Qatar", RE: "Réunion", RO: "Romania", RS: "Serbia", RU: "Russia", RW: "Rwanda", SA: "Saudi Arabia",
  SB: "Solomon Islands", SC: "Seychelles", SD: "Sudan", SE: "Sweden", SG: "Singapore", SH: "Saint Helena",
  SI: "Slovenia", SJ: "Svalbard & Jan Mayen", SK: "Slovakia", SL: "Sierra Leone", SM: "San Marino", SN: "Senegal",
  SO: "Somalia", SR: "Suriname", SS: "South Sudan", ST: "São Tomé & Príncipe", SV: "El Salvador", SX: "Sint Maarten",
  SY: "Syria", SZ: "Eswatini", TC: "Turks & Caicos Islands", TD: "Chad", TF: "French Southern Territories",
  TG: "Togo", TH: "Thailand", TJ: "Tajikistan", TK: "Tokelau", TL: "Timor-Leste", TM: "Turkmenistan", TN: "Tunisia",
  TO: "Tonga", TR: "Türkiye", TT: "Trinidad & Tobago", TV: "Tuvalu", TW: "Taiwan", TZ: "Tanzania", UA: "Ukraine",
  UG: "Uganda", UM: "US Outlying Islands", US: "United States", UY: "Uruguay", UZ: "Uzbekistan", VA: "Vatican City",
  VC: "St. Vincent & Grenadines", VE: "Venezuela", VG: "British Virgin Islands", VI: "U.S. Virgin Islands",
  VN: "Vietnam", VU: "Vanuatu", WF: "Wallis & Futuna", WS: "Samoa", YE: "Yemen", YT: "Mayotte", ZA: "South Africa",
  ZM: "Zambia", ZW: "Zimbabwe",
};
// Region → "City:CC …" from zone.tab; "Old=CC" marks an old name (a link) that still points at the same place.
const ZONE_COUNTRY: Record<string, string> = {
  Africa:
    "Abidjan:CI Accra:GH Addis_Ababa:ET Algiers:DZ Asmara:ER Asmera=KE Bamako:ML Bangui:CF Banjul:GM " +
    "Bissau:GW Blantyre:MW Brazzaville:CG Bujumbura:BI Cairo:EG Casablanca:MA Ceuta:ES Conakry:GN Dakar:SN " +
    "Dar_es_Salaam:TZ Djibouti:DJ Douala:CM El_Aaiun:EH Freetown:SL Gaborone:BW Harare:ZW Johannesburg:ZA " +
    "Juba:SS Kampala:UG Khartoum:SD Kigali:RW Kinshasa:CD Lagos:NG Libreville:GA Lome:TG Luanda:AO " +
    "Lubumbashi:CD Lusaka:ZM Malabo:GQ Maputo:MZ Maseru:LS Mbabane:SZ Mogadishu:SO Monrovia:LR Nairobi:KE " +
    "Ndjamena:TD Niamey:NE Nouakchott:MR Ouagadougou:BF Porto-Novo:BJ Sao_Tome:ST Timbuktu=CI Tripoli:LY " +
    "Tunis:TN Windhoek:NA",
  America:
    "Adak:US Anchorage:US Anguilla:AI Antigua:AG Araguaina:BR Argentina/Buenos_Aires:AR " +
    "Argentina/Catamarca:AR Argentina/ComodRivadavia=AR Argentina/Cordoba:AR Argentina/Jujuy:AR " +
    "Argentina/La_Rioja:AR Argentina/Mendoza:AR Argentina/Rio_Gallegos:AR Argentina/Salta:AR " +
    "Argentina/San_Juan:AR Argentina/San_Luis:AR Argentina/Tucuman:AR Argentina/Ushuaia:AR Aruba:AW " +
    "Asuncion:PY Atikokan:CA Atka=US Bahia:BR Bahia_Banderas:MX Barbados:BB Belem:BR Belize:BZ " +
    "Blanc-Sablon:CA Boa_Vista:BR Bogota:CO Boise:US Buenos_Aires=AR Cambridge_Bay:CA Campo_Grande:BR " +
    "Cancun:MX Caracas:VE Catamarca=AR Cayenne:GF Cayman:KY Chicago:US Chihuahua:MX Ciudad_Juarez:MX " +
    "Coral_Harbour=PA Cordoba=AR Costa_Rica:CR Coyhaique:CL Creston:CA Cuiaba:BR Curacao:CW Danmarkshavn:GL " +
    "Dawson:CA Dawson_Creek:CA Denver:US Detroit:US Dominica:DM Edmonton:CA Eirunepe:BR El_Salvador:SV " +
    "Ensenada=MX Fort_Nelson:CA Fort_Wayne=US Fortaleza:BR Glace_Bay:CA Godthab=GL Goose_Bay:CA Grand_Turk:TC " +
    "Grenada:GD Guadeloupe:GP Guatemala:GT Guayaquil:EC Guyana:GY Halifax:CA Havana:CU Hermosillo:MX " +
    "Indiana/Indianapolis:US Indiana/Knox:US Indiana/Marengo:US Indiana/Petersburg:US Indiana/Tell_City:US " +
    "Indiana/Vevay:US Indiana/Vincennes:US Indiana/Winamac:US Indianapolis=US Inuvik:CA Iqaluit:CA Jamaica:JM " +
    "Jujuy=AR Juneau:US Kentucky/Louisville:US Kentucky/Monticello:US Knox_IN=US Kralendijk:BQ La_Paz:BO " +
    "Lima:PE Los_Angeles:US Louisville=US Lower_Princes:SX Maceio:BR Managua:NI Manaus:BR Marigot:MF " +
    "Martinique:MQ Matamoros:MX Mazatlan:MX Mendoza=AR Menominee:US Merida:MX Metlakatla:US Mexico_City:MX " +
    "Miquelon:PM Moncton:CA Monterrey:MX Montevideo:UY Montreal=CA Montserrat:MS Nassau:BS New_York:US " +
    "Nipigon=CA Nome:US Noronha:BR North_Dakota/Beulah:US North_Dakota/Center:US North_Dakota/New_Salem:US " +
    "Nuuk:GL Ojinaga:MX Panama:PA Pangnirtung=CA Paramaribo:SR Phoenix:US Port-au-Prince:HT Port_of_Spain:TT " +
    "Porto_Acre=BR Porto_Velho:BR Puerto_Rico:PR Punta_Arenas:CL Rainy_River=CA Rankin_Inlet:CA Recife:BR " +
    "Regina:CA Resolute:CA Rio_Branco:BR Rosario=AR Santa_Isabel=MX Santarem:BR Santiago:CL Santo_Domingo:DO " +
    "Sao_Paulo:BR Scoresbysund:GL Shiprock=US Sitka:US St_Barthelemy:BL St_Johns:CA St_Kitts:KN St_Lucia:LC " +
    "St_Thomas:VI St_Vincent:VC Swift_Current:CA Tegucigalpa:HN Thule:GL Thunder_Bay=CA Tijuana:MX Toronto:CA " +
    "Tortola:VG Vancouver:CA Virgin=PR Whitehorse:CA Winnipeg:CA Yakutat:US Yellowknife=CA",
  Antarctica:
    "Casey:AQ Davis:AQ DumontDUrville:AQ Macquarie:AU Mawson:AQ McMurdo:AQ Palmer:AQ Rothera:AQ South_Pole=NZ " +
    "Syowa:AQ Troll:AQ Vostok:AQ",
  Arctic:
    "Longyearbyen:SJ",
  Asia:
    "Aden:YE Almaty:KZ Amman:JO Anadyr:RU Aqtau:KZ Aqtobe:KZ Ashgabat:TM Ashkhabad=TM Atyrau:KZ Baghdad:IQ " +
    "Bahrain:BH Baku:AZ Bangkok:TH Barnaul:RU Beirut:LB Bishkek:KG Brunei:BN Calcutta=IN Chita:RU " +
    "Choibalsan=MN Chongqing=CN Chungking=CN Colombo:LK Dacca=BD Damascus:SY Dhaka:BD Dili:TL Dubai:AE " +
    "Dushanbe:TJ Famagusta:CY Gaza:PS Harbin=CN Hebron:PS Ho_Chi_Minh:VN Hong_Kong:HK Hovd:MN Irkutsk:RU " +
    "Istanbul=TR Jakarta:ID Jayapura:ID Jerusalem:IL Kabul:AF Kamchatka:RU Karachi:PK Kashgar=CN Kathmandu:NP " +
    "Katmandu=NP Khandyga:RU Kolkata:IN Krasnoyarsk:RU Kuala_Lumpur:MY Kuching:MY Kuwait:KW Macao=MO Macau:MO " +
    "Magadan:RU Makassar:ID Manila:PH Muscat:OM Nicosia:CY Novokuznetsk:RU Novosibirsk:RU Omsk:RU Oral:KZ " +
    "Phnom_Penh:KH Pontianak:ID Pyongyang:KP Qatar:QA Qostanay:KZ Qyzylorda:KZ Rangoon=MM Riyadh:SA Saigon=VN " +
    "Sakhalin:RU Samarkand:UZ Seoul:KR Shanghai:CN Singapore:SG Srednekolymsk:RU Taipei:TW Tashkent:UZ " +
    "Tbilisi:GE Tehran:IR Tel_Aviv=IL Thimbu=BT Thimphu:BT Tokyo:JP Tomsk:RU Ujung_Pandang=ID Ulaanbaatar:MN " +
    "Ulan_Bator=MN Urumqi:CN Ust-Nera:RU Vientiane:LA Vladivostok:RU Yakutsk:RU Yangon:MM Yekaterinburg:RU " +
    "Yerevan:AM",
  Atlantic:
    "Azores:PT Bermuda:BM Canary:ES Cape_Verde:CV Faeroe=FO Faroe:FO Jan_Mayen=DE Madeira:PT Reykjavik:IS " +
    "South_Georgia:GS St_Helena:SH Stanley:FK",
  Australia:
    "ACT=AU Adelaide:AU Brisbane:AU Broken_Hill:AU Canberra=AU Currie=AU Darwin:AU Eucla:AU Hobart:AU LHI=AU " +
    "Lindeman:AU Lord_Howe:AU Melbourne:AU NSW=AU North=AU Perth:AU Queensland=AU South=AU Sydney:AU " +
    "Tasmania=AU Victoria=AU West=AU Yancowinna=AU",
  Europe:
    "Amsterdam:NL Andorra:AD Astrakhan:RU Athens:GR Belfast=GB Belgrade:RS Berlin:DE Bratislava:SK " +
    "Brussels:BE Bucharest:RO Budapest:HU Busingen:DE Chisinau:MD Copenhagen:DK Dublin:IE Gibraltar:GI " +
    "Guernsey:GG Helsinki:FI Isle_of_Man:IM Istanbul:TR Jersey:JE Kaliningrad:RU Kiev=UA Kirov:RU Kyiv:UA " +
    "Lisbon:PT Ljubljana:SI London:GB Luxembourg:LU Madrid:ES Malta:MT Mariehamn:AX Minsk:BY Monaco:MC " +
    "Moscow:RU Nicosia=CY Oslo:NO Paris:FR Podgorica:ME Prague:CZ Riga:LV Rome:IT Samara:RU San_Marino:SM " +
    "Sarajevo:BA Saratov:RU Simferopol:UA Skopje:MK Sofia:BG Stockholm:SE Tallinn:EE Tirane:AL Tiraspol=MD " +
    "Ulyanovsk:RU Uzhgorod=UA Vaduz:LI Vatican:VA Vienna:AT Vilnius:LT Volgograd:RU Warsaw:PL Zagreb:HR " +
    "Zaporozhye=UA Zurich:CH",
  Indian:
    "Antananarivo:MG Chagos:IO Christmas:CX Cocos:CC Comoro:KM Kerguelen:TF Mahe:SC Maldives:MV Mauritius:MU " +
    "Mayotte:YT Reunion:RE",
  Pacific:
    "Apia:WS Auckland:NZ Bougainville:PG Chatham:NZ Chuuk:FM Easter:CL Efate:VU Enderbury=KI Fakaofo:TK " +
    "Fiji:FJ Funafuti:TV Galapagos:EC Gambier:PF Guadalcanal:SB Guam:GU Honolulu:US Johnston=US Kanton:KI " +
    "Kiritimati:KI Kosrae:FM Kwajalein:MH Majuro:MH Marquesas:PF Midway:UM Nauru:NR Niue:NU Norfolk:NF " +
    "Noumea:NC Pago_Pago:AS Palau:PW Pitcairn:PN Pohnpei:FM Ponape=SB Port_Moresby:PG Rarotonga:CK Saipan:MP " +
    "Samoa=AS Tahiti:PF Tarawa:KI Tongatapu:TO Truk=PG Wake:UM Wallis:WF Yap=PG",
};
