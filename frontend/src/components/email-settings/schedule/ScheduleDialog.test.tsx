/* featureos:mail-summary@1.0.0 */
// Markup checks for the schedule and time zone dialogs (rendered to HTML; the browser checks are done by hand).
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import type { ScheduleValue } from "@/lib/emailSettings";
import { ScheduleDialog, type ScheduleDialogProps } from "./ScheduleDialog";
import { ZoneDialog } from "./ZoneDialog";

vi.mock("react-dom", async (load) => ({ ...(await load<typeof import("react-dom")>()), createPortal: (node: unknown) => node }));

beforeAll(() => vi.stubGlobal("document", { body: {}, activeElement: null }));
afterAll(() => vi.unstubAllGlobals());

const DAILY: ScheduleValue = { frequency: "DAILY", everyHours: 4, timeOfDay: "18:00", weekdays: [1, 2, 3, 4, 5], sendWhenEmpty: false };
const props = (p: Partial<ScheduleDialogProps> = {}): ScheduleDialogProps => ({
  open: true, kind: { key: "perf.alert", name: "Page speed alerts" }, value: DAILY, zone: "Asia/Kolkata", otherSummaries: 2,
  testKey: "perf.alert", email: "me@example.com", onApply: () => {}, onClose: () => {}, ...p,
});
const html = (p: Partial<ScheduleDialogProps> = {}) => renderToStaticMarkup(<ScheduleDialog {...props(p)} />);
const text = (h: string) => h.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

describe("ScheduleDialog", () => {
  it("renders nothing when closed", () => {
    expect(html({ open: false })).toBe("");
  });
  it("shows the schedule for one kind", () => {
    const h = html();
    const t = text(h);
    expect(h).toContain('role="dialog"');
    expect(h).toContain('aria-modal="true"');
    expect(t).toContain("Summary schedule");
    expect(t).toContain("Page speed alerts");
    for (const s of ["Every hour", "On the hour", "Every few hours", "A few times a day", "Daily", "Once a day", "Weekly", "On the days you pick"]) expect(t).toContain(s);
    expect(t).toContain("6:00 PM");
    expect(t).toContain("Kolkata");
    expect(t).toContain("UTC+5:30");
    expect(t).toContain("Next summaries");
    expect(t).toContain("Send even when nothing happened");
    expect(t).toContain("You get an email that says 0.");
    expect(t).toContain("Use for my other summaries too");
    expect(t).toContain("2 other emails");
    expect(t).toContain("Send me a test");
    expect(t).toContain("Cancel");
    expect(t).toContain("Set schedule");
    // Radio groups with one tab stop each, the chosen option checked
    expect(h.match(/role="radiogroup"/g)?.length).toBe(4); // how often, AM/PM, hour, minutes
    expect(h).toMatch(/aria-checked="true"[^>]*tabindex="0"[^>]*>.*?Daily/);
    expect(h).toContain('aria-live="polite"');
    // No native pickers
    expect(h).not.toMatch(/<select|type="time"|type="date"|<datalist/);
  });
  it("shows the shared schedule for all summaries", () => {
    const t = text(html({ kind: null, otherSummaries: 0 }));
    expect(t).toContain("Schedule for all summaries");
    expect(t).toContain("Every email you set to Summary");
    expect(t).not.toContain("Use for my other summaries too");
  });
  it("hides the test and the other summaries when not wanted", () => {
    const t = text(html({ testKey: null, otherSummaries: 0 }));
    expect(t).not.toContain("Send me a test");
    expect(t).not.toContain("Use for my other summaries too");
    expect(text(html({ otherSummaries: 1 }))).toContain("1 other email");
  });
  it("says what every hour means", () => {
    const h = html({ value: { ...DAILY, frequency: "HOURLY" } });
    expect(text(h)).toContain("One summary at the start of every hour. If nothing happened in that hour, no email is sent.");
    expect(h).not.toContain("sd-time"); // no time box for every hour
    const empty = text(html({ value: { ...DAILY, frequency: "HOURLY", sendWhenEmpty: true } }));
    expect(empty).toContain("One summary at the start of every hour.");
    expect(empty).not.toContain("no email is sent");
  });
  it("shows the hours apart and when they are sent", () => {
    const t = text(html({ value: { ...DAILY, frequency: "EVERY_N_HOURS", everyHours: 6 } }));
    expect(t).toContain("How many hours apart");
    expect(t).toContain("Sent at 12:00 AM 6:00 AM 12:00 PM 6:00 PM");
  });
  it("shows days as toggle buttons and the one error", () => {
    const h = html({ value: { ...DAILY, frequency: "WEEKLY", weekdays: [1, 5] } });
    expect(h.match(/aria-pressed="true"/g)?.length).toBe(2);
    expect(h.match(/aria-pressed="false"/g)?.length).toBe(5);
    expect(text(h)).toContain("Weekdays");
    expect(text(h)).toContain("Every day");
    const none = html({ value: { ...DAILY, frequency: "WEEKLY", weekdays: [] } });
    expect(text(none)).toContain("Choose at least one day.");
    expect(text(none)).toContain("Choose a day to see the dates.");
    expect(none).toMatch(/<button[^>]*disabled=""[^>]*>Set schedule/);
  });
  it("starts from UTC for a zone the browser does not know", () => {
    expect(text(html({ zone: "Mars/Olympus" }))).toContain("UTC+0");
  });
});

describe("ZoneDialog", () => {
  it("renders nothing when closed", () => {
    expect(renderToStaticMarkup(<ZoneDialog open={false} value="UTC" onPick={() => {}} onClose={() => {}} />)).toBe("");
  });
  it("lists Suggested first, then regions, with the chosen zone selected", () => {
    const h = renderToStaticMarkup(<ZoneDialog open value="Asia/Calcutta" onPick={() => {}} onClose={() => {}} />);
    const t = text(h);
    expect(t).toContain("Time zone");
    expect(t).toContain("Used for all your summaries");
    expect(t.indexOf("Suggested")).toBeLessThan(t.indexOf("Africa"));
    expect(h).toContain('role="combobox"');
    expect(h).toContain('placeholder="Search city, country or +5:30"');
    expect(h).toContain('role="listbox"');
    expect(h).not.toContain("aria-haspopup"); // would stop Escape (lib/escape.ts)
    expect(h).not.toContain("Back to the schedule");
    // Kolkata is selected twice (Suggested and Asia); nothing else
    const selected = [...h.matchAll(/aria-selected="true"[^>]*>(.*?)<\/div>/g)].map((m) => text(m[1]));
    expect(selected.length).toBe(2);
    for (const s of selected) expect(s).toContain("Kolkata");
  });
  it("takes another subtitle", () => {
    const h = renderToStaticMarkup(<ZoneDialog open value="UTC" subtitle="Used for everyone on the default" onPick={() => {}} onClose={() => {}} />);
    expect(text(h)).toContain("Used for everyone on the default");
  });
});
