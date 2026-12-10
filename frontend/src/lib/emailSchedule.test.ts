/* featureos:mail-summary@1.0.0 */
import { describe, expect, it } from "vitest";
import type { Frequency, ScheduleValue } from "@/lib/emailSettings";
import {
  browserZone, byRegion, canonicalZone, clock, knownZone, MAX_RESULTS, nextRuns, offsetLabel, partsOf, REGION_ORDER,
  RENAMED, runLabel, scheduleWords, searchZones, suggestedZones, timeOf, zoneInfo, zoneList, zoneRows,
} from "@/lib/emailSchedule";
import vectors from "@/lib/emailSchedule.vectors.json";

interface Vector {
  name: string;
  schedule: { frequency: string; everyHours: number; timeOfDay: string; weekdays: number[]; sendWhenEmpty: boolean };
  zone: string;
  after: string;
  count: number;
  runs: string[];
  words: string;
}
const asSchedule = (s: Vector["schedule"]): ScheduleValue => ({ ...s, frequency: s.frequency as Frequency });
const S = (p: Partial<ScheduleValue> = {}): ScheduleValue => ({ frequency: "DAILY", everyHours: 4, timeOfDay: "18:00", weekdays: [1, 2, 3, 4, 5], sendWhenEmpty: false, ...p });
const at = (iso: string) => new Date(iso);

describe("shared cases with email_schedule.py", () => {
  const cases = vectors.cases as Vector[];
  it("has the cases the spec asks for", () => {
    const names = cases.map((c) => c.name).join("\n");
    for (const n of [2, 3, 4, 6, 8, 12]) expect(names).toContain(`every ${n} hours`);
    for (const word of ["Asia/Calcutta", "hourly", "Mon+Fri", "no day", "skipped hour", "doubled hour", "London", "Lord Howe"]) {
      expect(names).toContain(word);
    }
    expect(cases.length).toBeGreaterThan(40);
  });
  it.each(cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const runs = nextRuns(asSchedule(c.schedule), c.zone, at(c.after), c.count).map((d) => d.getTime());
    expect(runs).toEqual(c.runs.map((r) => at(r).getTime()));
    expect(scheduleWords(asSchedule(c.schedule))).toBe(c.words);
  });
  it.each((vectors.words as { schedule: Vector["schedule"]; words: string }[]).map((w) => [w.words, w] as const))("words: %s", (_w, w) => {
    expect(scheduleWords(asSchedule(w.schedule))).toBe(w.words);
  });
  it("clock matches for every time the dialog offers", () => {
    for (const [t, words] of vectors.clock as [string, string][]) expect(clock(t)).toBe(words);
  });
  it("renames old zone names exactly like the server", () => {
    expect(RENAMED).toEqual(vectors.renamed);
    for (const [from, to] of Object.entries(vectors.renamed as Record<string, string>)) expect(canonicalZone(from)).toBe(to);
    expect(canonicalZone("Asia/Kolkata")).toBe("Asia/Kolkata");
    expect(canonicalZone("toString")).toBe("toString");
  });
});

describe("nextRuns", () => {
  it("defaults to three runs", () => {
    expect(nextRuns(S(), "Asia/Kolkata", at("2026-12-09T10:12:00Z"))).toHaveLength(3);
  });
  it("gives none for weekly with no day, a zero count or an invalid date", () => {
    expect(nextRuns(S({ frequency: "WEEKLY", weekdays: [] }), "UTC", at("2026-12-09T10:00:00Z"))).toEqual([]);
    expect(nextRuns(S(), "UTC", at("2026-12-09T10:00:00Z"), 0)).toEqual([]);
    expect(nextRuns(S(), "UTC", new Date(NaN))).toEqual([]);
  });
  it("uses UTC for a zone the browser does not know", () => {
    expect(nextRuns(S(), "Mars/Olympus", at("2026-12-09T10:00:00Z"), 1)[0].toISOString()).toBe("2026-12-09T18:00:00.000Z");
  });
  it("finds 20 weekly runs in a row", () => {
    const runs = nextRuns(S({ frequency: "WEEKLY", weekdays: [3], timeOfDay: "09:00" }), "Europe/London", at("2026-12-09T10:00:00Z"), 20);
    expect(runs).toHaveLength(20);
    for (let i = 1; i < runs.length; i++) expect(runs[i].getTime() - runs[i - 1].getTime()).toBeGreaterThanOrEqual(7 * 86_400_000 - 3_600_000);
  });
});

describe("words and times", () => {
  it("writes 12-hour times", () => {
    expect(clock("00:00")).toBe("12:00 AM");
    expect(clock("12:00")).toBe("12:00 PM");
    expect(clock("18:45")).toBe("6:45 PM");
    expect(clock("nonsense")).toBe("nonsense");
  });
  it("keeps the time as numbers", () => {
    expect(timeOf(0, 0)).toBe("00:00");
    expect(timeOf(18, 15)).toBe("18:15");
    expect(partsOf("09:30")).toEqual({ hour: 9, minute: 30 });
    expect(partsOf("bad")).toEqual({ hour: 18, minute: 0 });
  });
  it("writes the schedule in words", () => {
    expect(scheduleWords(S({ frequency: "HOURLY" }))).toBe("Every hour");
    expect(scheduleWords(S({ frequency: "EVERY_N_HOURS", everyHours: 6 }))).toBe("Every 6 hours");
    expect(scheduleWords(S())).toBe("Daily at 6:00 PM");
    expect(scheduleWords(S({ frequency: "WEEKLY", weekdays: [5, 1, 3], timeOfDay: "09:00" }))).toBe("Mon, Wed, Fri at 9:00 AM");
  });
  it("writes offsets", () => {
    expect(offsetLabel(330)).toBe("UTC+5:30");
    expect(offsetLabel(-300)).toBe("UTC-5");
    expect(offsetLabel(0)).toBe("UTC+0");
    expect(offsetLabel(-210)).toBe("UTC-3:30");
  });
});

describe("runLabel", () => {
  const now = at("2026-11-25T10:12:00Z"); // Wednesday 25 November, 3:42 PM in Kolkata
  it("says today and tomorrow in the zone", () => {
    expect(runLabel(at("2026-11-25T12:30:00Z"), "Asia/Kolkata", now)).toBe("Today, 6:00 PM");
    expect(runLabel(at("2026-11-26T03:30:00Z"), "Asia/Kolkata", now)).toBe("Tomorrow, 9:00 AM");
    expect(runLabel(at("2026-11-27T11:30:00Z"), "Asia/Kolkata", now)).toBe("Fri 27 Nov, 5:00 PM");
  });
  it("counts days in the zone, not in UTC", () => {
    // 11:30 PM on the 25th in New York is already the 26th in UTC.
    const ny = at("2026-11-25T20:00:00Z");
    expect(runLabel(at("2026-11-26T04:30:00Z"), "America/New_York", ny)).toBe("Today, 11:30 PM");
    expect(runLabel(at("2026-11-26T05:00:00Z"), "America/New_York", ny)).toBe("Tomorrow, 12:00 AM");
  });
  it("crosses months and years", () => {
    expect(runLabel(at("2027-01-01T03:30:00Z"), "Asia/Kolkata", at("2026-12-30T03:30:00Z"))).toBe("Fri 1 Jan, 9:00 AM");
  });
});

describe("zones", () => {
  const now = at("2026-11-25T10:12:00Z");
  it("describes a zone", () => {
    expect(zoneInfo("Asia/Kolkata", now)).toEqual({ zone: "Asia/Kolkata", city: "Kolkata", country: "India", region: "Asia", offset: "UTC+5:30", time: "3:42 PM" });
    expect(zoneInfo("Asia/Calcutta", now).zone).toBe("Asia/Kolkata");
    expect(zoneInfo("America/New_York", now)).toMatchObject({ city: "New York", country: "United States, Eastern", offset: "UTC-5", time: "5:12 AM" });
    expect(zoneInfo("America/Argentina/Buenos_Aires", now)).toMatchObject({ city: "Buenos Aires", country: "Argentina", region: "America" });
    expect(zoneInfo("America/Indiana/Knox", now)).toMatchObject({ city: "Knox", country: "United States, Indiana" });
    expect(zoneInfo("Indian/Maldives", now)).toMatchObject({ city: "Maldives", country: "Maldives", region: "Indian Ocean" });
    expect(zoneInfo("UTC", now)).toMatchObject({ city: "UTC", region: "Other", offset: "UTC+0", time: "10:12 AM" });
    expect(zoneInfo("Etc/GMT+5", now)).toMatchObject({ city: "UTC-5", offset: "UTC-5" });
    expect(zoneInfo("Mars/Olympus", now).zone).toBe("UTC");
    expect(zoneInfo("Europe/London", at("2026-07-01T12:00:00Z"))).toMatchObject({ offset: "UTC+1", time: "1:00 PM" });
  });
  it("lists every zone once, under its current name, with UTC", () => {
    const list = zoneList();
    expect(new Set(list).size).toBe(list.length);
    expect(list).toContain("UTC");
    expect(list).toContain("Asia/Kolkata");
    expect(list).not.toContain("Asia/Calcutta");
    expect(list).not.toContain("Europe/Kiev");
    expect(list.length).toBeGreaterThan(300);
    expect([...list].sort()).toEqual(list);
    expect(zoneList()).toBe(list); // kept
  });
  it("works the rows out once a minute", () => {
    const a = zoneRows(now);
    expect(zoneRows(new Date(now.getTime() + 20_000))).toBe(a);
    expect(zoneRows(new Date(now.getTime() + 60_000))).not.toBe(a);
  });
  it("knows the browser's zone", () => {
    expect(knownZone(browserZone())).toBe(true);
    expect(knownZone("Mars/Olympus")).toBe(false);
    expect(knownZone("")).toBe(false);
  });
  it("suggests the chosen zone, the browser's zone and UTC without repeats", () => {
    const s = suggestedZones("Asia/Calcutta", now).map((r) => r.zone);
    expect(s[0]).toBe("Asia/Kolkata");
    expect(s[s.length - 1]).toBe("UTC");
    expect(new Set(s).size).toBe(s.length);
    expect(suggestedZones("UTC", now).filter((r) => r.zone === "UTC")).toHaveLength(1);
  });
  it("groups by region in a fixed order", () => {
    const groups = byRegion(zoneRows(now));
    expect(groups.map((g) => g.region)).toEqual(REGION_ORDER.filter((r) => groups.some((g) => g.region === r)));
    expect(groups.find((g) => g.region === "Other")?.rows.map((r) => r.zone)).toContain("UTC");
    const asia = groups.find((g) => g.region === "Asia")!.rows.map((r) => r.city);
    expect(asia).toEqual([...asia].sort((a, b) => a.localeCompare(b, "en")));
  });
});

describe("searchZones", () => {
  const now = at("2026-11-25T10:12:00Z");
  const first = (q: string) => searchZones(q, now).rows[0]?.zone;
  const zonesOf = (q: string) => searchZones(q, now).rows.map((r) => r.zone);
  it("finds a city, a country, a phrase and a region", () => {
    expect(first("kolkata")).toBe("Asia/Kolkata");
    expect(first("Calcutta")).toBe("Asia/Kolkata");
    expect(first("mumbai")).toBe("Asia/Kolkata");
    expect(first("new york")).toBe("America/New_York");
    expect(first("buenos aires")).toBe("America/Argentina/Buenos_Aires");
    expect(first("germany")).toBe("Europe/Berlin");
    expect(first("sao paulo")).toBe("America/Sao_Paulo"); // without the accent
    expect(zonesOf("europe")).toContain("Europe/Paris");
  });
  it("puts whole words first: india gives Kolkata before Indiana", () => {
    const z = zonesOf("india");
    expect(z[0]).toBe("Asia/Kolkata");
    const indiana = z.findIndex((x) => x.startsWith("America/Indiana/"));
    expect(indiana).toBeGreaterThan(0);
  });
  it("knows short names", () => {
    expect(first("IST")).toBe("Asia/Kolkata");
    expect(first("est")).toBe("America/New_York");
    expect(first("PST")).toBe("America/Los_Angeles");
    expect(zonesOf("CET")).toEqual(expect.arrayContaining(["Europe/Berlin", "Europe/Paris"]));
    expect(first("uk")).toBe("Europe/London");
    expect(first("utc")).toBe("UTC");
  });
  it("finds an offset", () => {
    const r = searchZones("+5:30", now).rows;
    expect(r.map((x) => x.zone)).toContain("Asia/Kolkata");
    expect(r.every((x) => x.offset === "UTC+5:30")).toBe(true);
    expect(searchZones("UTC+5:45", now).rows.map((x) => x.zone)).toContain("Asia/Kathmandu");
    const five = searchZones("+5", now).rows;
    expect(five[0].offset).toBe("UTC+5");
    expect(five.map((x) => x.offset)).toContain("UTC+5:30");
    expect(searchZones("-5", now).rows.map((x) => x.zone)).toContain("America/New_York");
    expect(searchZones("-5", now).rows.every((x) => x.offset.startsWith("UTC-5"))).toBe(true);
    expect(searchZones("+0", now).rows.map((x) => x.zone)).toContain("UTC");
  });
  it("needs every word, caps the rows and counts them all", () => {
    expect(searchZones("new zzz", now).rows).toEqual([]);
    expect(searchZones("qqqq", now)).toEqual({ rows: [], total: 0 });
    expect(searchZones("   ", now)).toEqual({ rows: [], total: 0 });
    const a = searchZones("a", now);
    expect(a.rows).toHaveLength(MAX_RESULTS);
    expect(a.total).toBeGreaterThan(MAX_RESULTS);
  });
  it("is quick enough for every key press", () => {
    zoneRows(now);
    const t = performance.now();
    for (const q of ["k", "ko", "kol", "kolk", "kolka", "kolkat", "kolkata", "+5", "+5:3", "+5:30"]) searchZones(q, now);
    expect(performance.now() - t).toBeLessThan(500);
  });
});
