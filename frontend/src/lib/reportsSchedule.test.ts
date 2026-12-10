/* featureos:scheduled-reports-module@1.0.10 */
import { describe, expect, it } from "vitest";
import {
  cadenceHint, clock12, coveredPeriod, coversLabel, customDatesErrors, dateInZone, daysInclusive, loginReportLine, monthDayNote,
  ordinal, parseTypedTime, rangeLabel, whenLabel,
} from "./reportsSchedule";

describe("clock12", () => {
  it("reads a stored time the way people say it", () => {
    expect(clock12("00:00")).toBe("12:00 AM");
    expect(clock12("09:05")).toBe("9:05 AM");
    expect(clock12("12:30")).toBe("12:30 PM");
    expect(clock12("21:45")).toBe("9:45 PM");
  });
});

describe("parseTypedTime", () => {
  it("accepts the usual ways of typing a time", () => {
    expect(parseTypedTime("9")).toEqual({ ok: true, time: "09:00", note: null });
    expect(parseTypedTime("9:30 pm")).toEqual({ ok: true, time: "21:30", note: null });
    expect(parseTypedTime("12 AM")).toEqual({ ok: true, time: "00:00", note: null });
    expect(parseTypedTime("12:15pm")).toEqual({ ok: true, time: "12:15", note: null });
    expect(parseTypedTime("21:45")).toEqual({ ok: true, time: "21:45", note: null });
    expect(parseTypedTime("0930")).toEqual({ ok: true, time: "09:30", note: null });
    expect(parseTypedTime("9.15")).toEqual({ ok: true, time: "09:15", note: null });
  });
  it("moves a time between quarters to the nearest one, and says so", () => {
    const r = parseTypedTime("9:23 AM");
    expect(r).toEqual({ ok: true, time: "09:30", note: "Moved to 9:30 AM: reports go out on the quarter hour." });
    expect(parseTypedTime("23:55")).toMatchObject({ ok: true, time: "00:00" });
    expect(parseTypedTime("21:47")).toMatchObject({ ok: true, time: "21:45" });
  });
  it("refuses what is not a time, with a sentence", () => {
    expect(parseTypedTime("")).toMatchObject({ ok: false });
    expect(parseTypedTime("soon")).toMatchObject({ ok: false });
    expect(parseTypedTime("25:00")).toEqual({ ok: false, error: "Hours go up to 23." });
    expect(parseTypedTime("13 pm")).toEqual({ ok: false, error: "With AM or PM the hour is 1 to 12." });
    expect(parseTypedTime("9:75")).toEqual({ ok: false, error: "Minutes go up to 59." });
  });
});

describe("what a send covers", () => {
  const zone = "Asia/Kolkata";
  it("reads the date in the report's zone, not the browser's", () => {
    // 20:00 UTC on Sunday is already Monday in Kolkata
    expect(dateInZone("2026-11-15T20:00:00Z", zone)).toEqual({ y: 2026, m: 11, d: 16, weekday: 1 });
    expect(dateInZone("2026-11-15T20:00:00Z", "UTC")).toEqual({ y: 2026, m: 11, d: 15, weekday: 7 });
  });
  it("daily: the day before", () => {
    expect(coversLabel("daily", "2026-11-17T03:30:00Z", zone)).toBe("covers Mon 16 Nov 2026");
  });
  it("weekly: Monday to Sunday of the week before, whatever day it goes", () => {
    expect(coversLabel("weekly", "2026-11-16T03:30:00Z", zone)).toBe("covers 9 Nov – 15 Nov 2026");
    expect(coversLabel("weekly", "2026-11-20T03:30:00Z", zone)).toBe("covers 9 Nov – 15 Nov 2026");
    expect(coversLabel("weekly", "2027-01-04T03:30:00Z", zone)).toBe("covers 28 Dec 2026 – 3 Jan 2027");
  });
  it("monthly: the calendar month before", () => {
    expect(coversLabel("monthly", "2026-12-01T03:30:00Z", zone)).toBe("covers November 2026");
    expect(coversLabel("monthly", "2027-01-01T03:30:00Z", zone)).toBe("covers December 2026");
    expect(coveredPeriod("monthly", "2026-03-31T03:30:00Z", zone)).toEqual({ from: { y: 2026, m: 2, d: 1 }, to: { y: 2026, m: 2, d: 28 } });
  });
  it("is null for a date that cannot be read", () => {
    expect(coversLabel("weekly", "not a date", zone)).toBeNull();
  });
  it("names both years when a range crosses one", () => {
    expect(rangeLabel({ y: 2026, m: 12, d: 28 }, { y: 2027, m: 1, d: 3 })).toBe("28 Dec 2026 – 3 Jan 2027");
  });
});

describe("hints and notes", () => {
  it("says what each cadence covers", () => {
    expect(cadenceHint("daily")).toMatch(/day before/);
    expect(cadenceHint("weekly")).toMatch(/Monday to Sunday/);
    expect(cadenceHint("monthly")).toMatch(/calendar month/);
  });
  it("states what happens in a short month only for 29 to 31", () => {
    expect(monthDayNote(28)).toBeNull();
    expect(monthDayNote(31)).toMatch(/last day of the month/);
    expect(monthDayNote(30)).toMatch(/February/);
  });
  it("writes ordinals", () => {
    expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 31].map(ordinal)).toEqual(["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "31st"]);
  });
  it("explains Same dates as the report with the next email's real dates (part 173)", () => {
    expect(loginReportLine("weekly", "2026-11-23T03:30:00Z", "Asia/Kolkata"))
      .toBe("This is a weekly report, so every email has only that week's logins. Next email: 16 Nov – 22 Nov 2026.");
    expect(loginReportLine("daily", null, "UTC")).toBe("This is a daily report, so every email has only that day's logins.");
  });
});

describe("custom login dates", () => {
  it("counts both ends", () => {
    expect(daysInclusive("2026-11-01", "2026-11-01")).toBe(1);
    expect(daysInclusive("2026-01-01", "2026-12-31")).toBe(365);
    expect(daysInclusive("2026-02-30", "2026-03-01")).toBeNull();
  });
  it("refuses missing, reversed and too-long ranges beside the right field", () => {
    expect(customDatesErrors(null, "2026-11-01", 366)).toEqual({ "login.date_from": "Choose the first day." });
    expect(customDatesErrors("2026-11-02", "2026-11-01", 366)).toEqual({ "login.date_to": "The last day is before the first day." });
    expect(customDatesErrors("2025-01-01", "2026-11-01", 366)["login.date_to"]).toMatch(/at most 366 days/);
    expect(customDatesErrors("2026-01-01", "2026-12-31", 366)).toEqual({});
  });
});

describe("whenLabel", () => {
  it("prints an instant in the report's zone", () => {
    expect(whenLabel("2026-11-16T03:30:00Z", "Asia/Kolkata")).toBe("Mon 16 Nov 2026, 9:00 AM");
    expect(whenLabel(null, "UTC")).toBe("—");
  });
});
