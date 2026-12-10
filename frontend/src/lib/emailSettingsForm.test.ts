/* featureos:mail-summary@1.0.0 */
import { describe, expect, it } from "vitest";
import { DEFAULT_SCHEDULE, type Delivery, type EmailKind, type KindChoice } from "@/lib/emailSettings";
import {
  allChoice, applySchedule, countChoices, fillRecommended, filtersToSearch, formatAt, formatCovers, formFrom, fromLine,
  groupKinds, hasFilters, importantLine, isDirty, keptOnNow, listNames, summaryCount, offCount, onEmailSettings, pageCount, parseFilters,
  recommendedText, restoreSchedule, sameSchedule, sentIdOf, setAll, setDelivery, sharedSchedule, showingText, statusLabel,
  statusTone, summaryKeys, summaryLine, tabOf, toSave, turnOffText, validSchedule, type FormState,
} from "@/lib/emailSettingsForm";

const ALL: Delivery[] = ["IMMEDIATE", "CONSOLIDATED", "DISABLED"];

function kind(key: string, delivery: Delivery, extra: Partial<EmailKind> = {}): EmailKind {
  return {
    key, delivery, ...DEFAULT_SCHEDULE, weekdays: [...DEFAULT_SCHEDULE.weekdays],
    name: key.toUpperCase(), description: "", group: "Account", allowed: ALL, recommended: "CONSOLIDATED",
    offForEveryone: false, source: "mode", nextRuns: [], ...extra,
  };
}

const metas = [
  kind("a", "IMMEDIATE"),
  kind("b", "CONSOLIDATED", { frequency: "EVERY_N_HOURS", everyHours: 4 }),
  kind("c", "DISABLED", { group: "Platform" }),
  kind("d", "IMMEDIATE", { allowed: ["IMMEDIATE", "DISABLED"], group: "Platform" }),
  kind("x", "DISABLED", { offForEveryone: true }),
];
const base = (): FormState => formFrom(metas, "Asia/Kolkata");
const get = (f: FormState, key: string) => f.kinds.find((k) => k.key === key)!;

describe("formFrom and isDirty", () => {
  it("keeps only the stored fields", () => {
    const f = base();
    expect(Object.keys(f.kinds[0]!).sort()).toEqual(["delivery", "everyHours", "frequency", "key", "sendWhenEmpty", "timeOfDay", "weekdays"]);
    expect(f.zone).toBe("Asia/Kolkata");
  });
  it("is clean until something changes, and clean again when it changes back", () => {
    const f = base();
    expect(isDirty(f, base())).toBe(false);
    const changed = setDelivery(f, metas, "a", "DISABLED");
    expect(isDirty(f, changed)).toBe(true);
    expect(isDirty(f, setDelivery(changed, metas, "a", "IMMEDIATE"))).toBe(false);
  });
  it("sees a zone change and day order does not matter", () => {
    const f = base();
    expect(isDirty(f, { ...f, zone: "UTC" })).toBe(true);
    const shuffled = { ...f, kinds: f.kinds.map((k) => ({ ...k, weekdays: [...k.weekdays].reverse() })) };
    expect(isDirty(f, shuffled)).toBe(false);
    expect(isDirty(null, f)).toBe(false);
  });
});

describe("rows", () => {
  it("restores the kept schedule when set back to Summary", () => {
    let f = setDelivery(base(), metas, "b", "IMMEDIATE");
    expect(get(f, "b").frequency).toBe("EVERY_N_HOURS");
    f = setDelivery(f, metas, "b", "CONSOLIDATED");
    expect(get(f, "b")).toMatchObject({ delivery: "CONSOLIDATED", frequency: "EVERY_N_HOURS", everyHours: 4 });
  });
  it("uses daily at 6:00 PM when nothing usable was kept", () => {
    const f: FormState = { zone: "UTC", kinds: [{ ...get(base(), "a"), frequency: "WEEKLY", weekdays: [] }] };
    const out = setDelivery(f, metas, "a", "CONSOLIDATED");
    expect(out.kinds[0]).toMatchObject({ delivery: "CONSOLIDATED", frequency: "DAILY", timeOfDay: "18:00" });
    expect(restoreSchedule({})).toEqual({ ...DEFAULT_SCHEDULE, weekdays: [1, 2, 3, 4, 5] });
  });
  it("leaves rows that do not allow the value or are turned off for everyone", () => {
    const f = base();
    expect(setDelivery(f, metas, "d", "CONSOLIDATED")).toBe(f);
    expect(setDelivery(f, metas, "x", "IMMEDIATE")).toBe(f);
    expect(setDelivery(f, metas, "nope", "IMMEDIATE")).toBe(f);
  });
  it("validates schedules like the server", () => {
    expect(validSchedule(DEFAULT_SCHEDULE)).toBe(true);
    expect(validSchedule({ ...DEFAULT_SCHEDULE, timeOfDay: "18:10" })).toBe(false);
    expect(validSchedule({ ...DEFAULT_SCHEDULE, timeOfDay: "24:00" })).toBe(false);
    expect(validSchedule({ ...DEFAULT_SCHEDULE, everyHours: 5 })).toBe(false);
    expect(validSchedule({ ...DEFAULT_SCHEDULE, weekdays: [0] })).toBe(false);
    expect(validSchedule(null)).toBe(false);
  });
});

describe("all emails at once", () => {
  it("counts only rows a person can change", () => {
    expect(countChoices(base(), metas)).toEqual({ now: 2, summary: 1, off: 1 });
  });
  it("says the counts, or that every row is the same", () => {
    expect(summaryLine({ now: 5, summary: 2, off: 1 })).toBe("5 now · 2 in summaries · 1 off");
    expect(summaryLine({ now: 1, summary: 1, off: 0 })).toBe("1 now · 1 in a summary");
    expect(summaryLine({ now: 0, summary: 3, off: 0 })).toBe("Every email below is set to Summary.");
    expect(summaryLine({ now: 2, summary: 0, off: 0 })).toBe("Every email below is set to Now.");
    expect(summaryLine({ now: 0, summary: 0, off: 4 })).toBe("Every email below is set to Off.");
    expect(summaryLine({ now: 0, summary: 0, off: 0 })).toBe("No emails to change.");
  });
  it("shows nothing chosen while rows differ", () => {
    expect(allChoice(base(), metas)).toBeNull();
  });
  it("sets every row that allows the value and then shows it chosen", () => {
    const f = setAll(base(), metas, "CONSOLIDATED");
    expect(get(f, "d").delivery).toBe("IMMEDIATE"); // cannot be Summary
    expect(get(f, "x").delivery).toBe("DISABLED"); // turned off for everyone
    expect(get(f, "a")).toMatchObject({ delivery: "CONSOLIDATED", frequency: "DAILY" });
    expect(get(f, "b")).toMatchObject({ frequency: "EVERY_N_HOURS" }); // already on Summary: unchanged
    expect(allChoice(f, metas)).toBe("CONSOLIDATED");
    expect(allChoice(setAll(f, metas, "DISABLED"), metas)).toBe("DISABLED");
    expect(allChoice(base(), [])).toBeNull();
  });
  it("counts what Off would turn off", () => {
    expect(offCount(base(), metas)).toBe(3);
    expect(offCount(setAll(base(), metas, "DISABLED"), metas)).toBe(0);
  });
  it("tells the shared schedule, differing schedules, or none", () => {
    expect(sharedSchedule(setAll(base(), metas, "IMMEDIATE"), metas)).toEqual({ state: "none" });
    expect(sharedSchedule(base(), metas)).toMatchObject({ state: "same", value: { frequency: "EVERY_N_HOURS" } });
    const two = setDelivery(base(), metas, "a", "CONSOLIDATED");
    expect(sharedSchedule(two, metas).state).toBe("differ");
    expect(summaryKeys(two, metas)).toEqual(["a", "b"]);
  });
  it("compares only what a frequency uses", () => {
    const s = { ...DEFAULT_SCHEDULE };
    expect(sameSchedule({ ...s, frequency: "HOURLY", timeOfDay: "01:00" }, { ...s, frequency: "HOURLY" })).toBe(true);
    expect(sameSchedule({ ...s, frequency: "EVERY_N_HOURS", timeOfDay: "01:00" }, { ...s, frequency: "EVERY_N_HOURS" })).toBe(true);
    expect(sameSchedule({ ...s, timeOfDay: "09:00" }, s)).toBe(false);
    expect(sameSchedule({ ...s, weekdays: [1] }, s)).toBe(true); // Daily ignores days
    expect(sameSchedule({ ...s, frequency: "WEEKLY", weekdays: [1] }, { ...s, frequency: "WEEKLY" })).toBe(false);
    expect(sameSchedule({ ...s, sendWhenEmpty: true }, s)).toBe(true);
  });
});

describe("applySchedule", () => {
  const weekly = { frequency: "WEEKLY" as const, everyHours: 6, timeOfDay: "09:30", weekdays: [5, 1], sendWhenEmpty: true };
  const twoOnSummary = () => setDelivery(base(), metas, "a", "CONSOLIDATED");

  it("sets one kind and the zone", () => {
    const f = applySchedule(twoOnSummary(), metas, "a", weekly, { zone: "Europe/Paris", applyToOthers: false });
    expect(f.zone).toBe("Europe/Paris");
    expect(get(f, "a")).toMatchObject({ frequency: "WEEKLY", timeOfDay: "09:30", weekdays: [1, 5], sendWhenEmpty: true });
    expect(get(f, "b").frequency).toBe("EVERY_N_HOURS");
  });
  it("copies frequency, hours, time and days to the other summaries, not sendWhenEmpty", () => {
    const f = applySchedule(twoOnSummary(), metas, "a", weekly, { zone: "UTC", applyToOthers: true });
    expect(get(f, "b")).toMatchObject({ frequency: "WEEKLY", everyHours: 6, timeOfDay: "09:30", weekdays: [1, 5], sendWhenEmpty: false });
    expect(get(f, "c").frequency).toBe("DAILY"); // Off rows keep theirs
  });
  it("sets every summary for all summaries", () => {
    const f = applySchedule(twoOnSummary(), metas, null, weekly, { zone: "UTC", applyToOthers: false });
    expect(get(f, "a").sendWhenEmpty).toBe(true);
    expect(get(f, "b")).toMatchObject({ frequency: "WEEKLY", sendWhenEmpty: true });
    expect(get(f, "d").frequency).toBe("DAILY");
    expect(sharedSchedule(f, metas).state).toBe("same");
  });
});

describe("recommended settings", () => {
  const rec: KindChoice[] = [
    { key: "a", delivery: "CONSOLIDATED", ...DEFAULT_SCHEDULE },
    { key: "b", delivery: "CONSOLIDATED", ...DEFAULT_SCHEDULE },
    { key: "c", delivery: "IMMEDIATE", ...DEFAULT_SCHEDULE },
    { key: "d", delivery: "IMMEDIATE", ...DEFAULT_SCHEDULE },
    { key: "x", delivery: "IMMEDIATE", ...DEFAULT_SCHEDULE },
  ];
  it("fills the form, Summary rows with the recommended schedule", () => {
    const f = fillRecommended(base(), metas, rec);
    expect(get(f, "a")).toMatchObject({ delivery: "CONSOLIDATED", frequency: "DAILY", timeOfDay: "18:00" });
    expect(get(f, "b")).toMatchObject({ delivery: "CONSOLIDATED", frequency: "DAILY" });
    expect(get(f, "c").delivery).toBe("IMMEDIATE");
    expect(get(f, "x").delivery).toBe("DISABLED"); // turned off for everyone stays
    expect(isDirty(base(), f)).toBe(true);
  });
  it("names the rows kept on Now", () => {
    expect(keptOnNow(metas, rec)).toEqual(["C", "D"]);
    expect(summaryCount(metas, rec)).toBe(2); // a and b
    expect(recommendedText(["C", "D"], 3)).toBe("3 emails become a daily summary at 6:00 PM. C and D stay on Now. You can check everything before you save.");
    expect(recommendedText(["C"], 1)).toBe("1 email becomes a daily summary at 6:00 PM. C stays on Now. You can check everything before you save.");
    expect(recommendedText([], 2)).toBe("2 emails become a daily summary at 6:00 PM. You can check everything before you save.");
    // Nothing turns into a summary: the text must not claim that anything does.
    expect(recommendedText(["A", "B"], 0)).toBe("A and B stay on Now. You can check everything before you save.");
    expect(listNames(["A", "B", "C"])).toBe("A, B and C");
    expect(listNames([])).toBe("");
  });
});

describe("texts and saving", () => {
  it("words the confirm and the important list", () => {
    expect(turnOffText(1, "me")).toBe("You will stop getting 1 kind of email. Important emails, like sign-in codes, still arrive.");
    expect(turnOffText(3, "default")).toMatch(/^People on the default will stop getting 3 kinds of email\./);
    expect(importantLine(2)).toBe("2 important emails. These cannot wait, so they are not part of summaries.");
    expect(importantLine(1)).toBe("1 important email. It cannot wait, so it is not part of summaries.");
  });
  it("sends every kind with the zone", () => {
    const body = toSave(base());
    expect(body.timeZone).toBe("Asia/Kolkata");
    expect(body.kinds.map((k) => k.key)).toEqual(["a", "b", "c", "d", "x"]);
  });
  it("groups in the catalogue's order", () => {
    expect(groupKinds(metas).map((g) => [g.group, g.kinds.length])).toEqual([["Account", 3], ["Platform", 2]]);
  });
});

describe("address", () => {
  it("knows the tabs and the open email", () => {
    expect(tabOf("/email-settings")).toBe("me");
    expect(tabOf("/email-settings/")).toBe("me");
    expect(tabOf("/email-settings/sent")).toBe("sent");
    expect(tabOf("/email-settings/sent/12")).toBe("sent");
    expect(tabOf("/email-settings/default")).toBe("default");
    expect(tabOf("/email-settings/sent/abc")).toBeNull();
    expect(tabOf("/email-settings/other")).toBeNull();
    expect(sentIdOf("/email-settings/sent/12")).toBe(12);
    expect(sentIdOf("/email-settings/sent")).toBeNull();
    expect(sentIdOf("/email-settings/sent/0")).toBeNull();
    expect(onEmailSettings("/email-settings/sent")).toBe(true);
    expect(onEmailSettings("/email-settingsx")).toBe(false);
    expect(onEmailSettings("/settings")).toBe(false);
  });
  it("reads and writes the filters", () => {
    const f = parseFilters(new URLSearchParams("q=hi&type=CONSOLIDATED&status=FAILED&person=all&page=3"), true);
    expect(f).toEqual({ q: "hi", type: "CONSOLIDATED", status: "FAILED", person: "all", page: 3 });
    expect(parseFilters(new URLSearchParams("person=all&type=NOPE&page=-2"), false)).toEqual({ q: "", type: "", status: "", person: "me", page: 1 });
    expect(filtersToSearch(f)).toBe("?q=hi&type=CONSOLIDATED&status=FAILED&person=all&page=3");
    expect(filtersToSearch({ q: " ", person: "me", page: 1 })).toBe("");
    expect(hasFilters({ q: "", type: "", status: "" })).toBe(false);
    expect(hasFilters({ person: "all" })).toBe(true);
  });
});

describe("sent emails", () => {
  it("words every status", () => {
    expect(statusLabel({ status: "RETRYING", attempts: 2, maxAttempts: 4 })).toBe("Retrying · 2 of 4");
    expect(statusLabel({ status: "PENDING", attempts: 0, maxAttempts: 4 })).toBe("Pending");
    expect(statusLabel({ status: "SENT", attempts: 1, maxAttempts: 4 })).toBe("Sent");
    expect(statusLabel({ status: "FAILED", attempts: 4, maxAttempts: 4 })).toBe("Failed");
    expect(statusLabel({ status: "SKIPPED", attempts: 0, maxAttempts: 4 })).toBe("Skipped");
    expect(statusTone("SENT")).toBe("success");
    expect(statusTone("FAILED")).toBe("danger");
    expect(statusTone("RETRYING")).toBe("warning");
    expect(statusTone("PENDING")).toBe("neutral");
  });
  it("adds the people line only when it differs", () => {
    expect(fromLine({ eventCount: 120, uniqueCount: 87, uniqueLabel: "people" })).toBe("from 87 people");
    expect(fromLine({ eventCount: 3, uniqueCount: 1, uniqueLabel: "people" })).toBe("from 1 person");
    expect(fromLine({ eventCount: 3, uniqueCount: 1, uniqueLabel: "pages" })).toBe("from 1 page");
    expect(fromLine({ eventCount: 3, uniqueCount: 3, uniqueLabel: "people" })).toBeNull();
  });
  it("says what is shown", () => {
    expect(showingText(1, 25, 8, 8)).toBe("Showing 8 of 8");
    expect(showingText(2, 25, 6, 31)).toBe("Showing 26–31 of 31");
    expect(pageCount(31, 25)).toBe(2);
    expect(pageCount(0, 25)).toBe(1);
  });
  it("formats times in the zone, 12-hour", () => {
    expect(formatAt("2026-11-25T12:30:00Z", "Asia/Kolkata")).toBe("25 Nov 2026, 6:00 PM");
    expect(formatAt("2026-11-25T00:15:00Z", "UTC")).toBe("25 Nov 2026, 12:15 AM");
    expect(formatAt(null, "UTC")).toBe("—");
    expect(formatAt("2026-11-25T00:15:00Z", "Not/AZone")).toMatch(/^\d+ \w{3} \d{4}, \d+:\d\d [AP]M$/);
  });
  it("formats the period a summary covers", () => {
    expect(formatCovers("2026-11-25T11:30:00Z", "2026-11-25T12:30:00Z", "Asia/Kolkata")).toBe("25 Nov 2026, 5:00 PM – 6:00 PM");
    expect(formatCovers("2026-11-24T12:30:00Z", "2026-11-25T12:30:00Z", "Asia/Kolkata")).toBe("24 Nov, 6:00 PM – 25 Nov 2026, 6:00 PM");
    expect(formatCovers("2026-12-31T18:00:00Z", "2027-01-01T18:00:00Z", "UTC")).toBe("31 Dec 2026, 6:00 PM – 1 Jan 2027, 6:00 PM");
    expect(formatCovers(null, null, "UTC")).toBe("—");
  });
});
