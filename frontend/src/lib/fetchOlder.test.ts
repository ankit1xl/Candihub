import { describe, expect, it } from "vitest";
import { defaultMailbox, fetchBlocker, fetchCounts, fetchProgress, fetchRange, fetchTitle, isActive, parseCount, plural } from "./fetchOlder";
import { formatDateRange } from "./utils";
import type { Mailbox, MailFetch } from "./types";

const box = (id: number, over: Partial<Mailbox> = {}): Mailbox => ({
  id, email: `box${id}@example.com`, label: null, own_app: false, client_id: null, status: "connected", connected: true,
  enabled: true, import_since: null, last_checked_at: null, last_success_at: null, last_error: null, check_requested: false,
  connected_at: null, cvs_imported: 0, can_send: true, ...over,
});

const job = (over: Partial<MailFetch> = {}): MailFetch => ({
  id: 1, mailbox_id: 1, mailbox: "box1@example.com", requested_by: "Rita", requested: 100,
  received_before: "2026-03-12T00:00:00Z", reached: null, oldest: null, newest: null, status: "running", checked: 0, imported: 0, duplicates: 0,
  no_cv: 0, failed: 0, exhausted: false, error: null, created_at: "2026-12-07T10:00:00Z", started_at: null, finished_at: null,
  ...over,
});

describe("the number of e-mails", () => {
  it("takes whole numbers from 1 to 2,000", () => {
    expect(parseCount("1")).toBe(1);
    expect(parseCount(" 250 ")).toBe(250);
    expect(parseCount("2000")).toBe(2000);
  });
  it("refuses anything else", () => {
    for (const t of ["", "0", "2001", "-5", "1.5", "1e3", "abc", "10 0"]) expect(parseCount(t)).toBeNull();
  });
});

describe("which inboxes can be fetched from", () => {
  it("needs a connected inbox that is switched on and not already fetching", () => {
    expect(fetchBlocker(box(1), [])).toBeNull();
    expect(fetchBlocker(box(1, { connected: false }), [])).toBe("Not connected");
    expect(fetchBlocker(box(1, { connected: false, status: "reauth_required" }), [])).toBe("Needs to be reconnected");
    expect(fetchBlocker(box(1, { enabled: false }), [])).toMatch(/Switched off/);
    expect(fetchBlocker(box(1), [job({ status: "queued" })])).toBe("Fetching now");
    expect(fetchBlocker(box(1), [job({ status: "completed" })])).toBeNull();
    expect(fetchBlocker(box(2), [job()])).toBeNull(); // another inbox's fetch
  });
  it("preselects the inbox asked for, else the first free one", () => {
    const boxes = [box(1, { enabled: false }), box(2), box(3)];
    expect(defaultMailbox(boxes, [])).toBe(2);
    expect(defaultMailbox(boxes, [], 3)).toBe(3);
    expect(defaultMailbox(boxes, [], 99)).toBe(2); // removed meanwhile
    expect(defaultMailbox(boxes, [job({ mailbox_id: 2 })])).toBe(3);
    expect(defaultMailbox([box(1, { enabled: false })], [])).toBe(1); // nothing free: still shows the inbox and why
    expect(defaultMailbox([], [])).toBeNull();
  });
});

describe("the words", () => {
  it("counts in plain English", () => {
    expect(plural(1, "e-mail")).toBe("1 e-mail");
    expect(plural(2000, "e-mail")).toBe("2,000 e-mails");
    expect(plural(0, "new CV")).toBe("0 new CVs");
  });
  it("describes each state", () => {
    expect(isActive(job({ status: "queued" })) && isActive(job()) && !isActive(job({ status: "failed" }))).toBe(true);
    expect(fetchCounts(job({ status: "queued" }))).toBe("Waiting to start · 100 e-mails to check");
    expect(fetchCounts(job({ checked: 40, imported: 6, duplicates: 2 }))).toBe("40 of 100 e-mails checked · 6 new CVs · 2 already on file");
    expect(fetchCounts(job({ status: "completed", checked: 100, imported: 1, no_cv: 99 })))
      .toBe("100 e-mails checked · 1 new CV · 99 without a CV");
    expect(fetchCounts(job({ status: "completed", checked: 12, imported: 3, exhausted: true, failed: 1 })))
      .toBe("12 e-mails checked · 3 new CVs · 1 could not be read · no older e-mails left");
    expect(fetchCounts(job({ status: "cancelled", checked: 30 }))).toBe("30 of 100 e-mails checked · 0 new CVs");
    expect(fetchTitle(job(), "Careers")).toBe("Fetching older e-mails from Careers");
    expect(fetchTitle(job({ status: "completed", checked: 5 }), "Careers")).toBe("Fetched older e-mails from Careers");
    expect(fetchTitle(job({ status: "completed", exhausted: true }), "Careers")).toBe("No older e-mails left in Careers");
    expect(fetchTitle(job({ status: "cancelled" }), "Careers")).toBe("Stopped fetching older e-mails from Careers");
    expect(fetchTitle(job({ status: "failed" }), "Careers")).toBe("Fetching older e-mails from Careers stopped");
  });
  it("shows progress", () => {
    expect(fetchProgress(job({ checked: 25 }))).toBe(25);
    expect(fetchProgress(job({ checked: 0 }))).toBe(0);
    expect(fetchProgress(job({ status: "completed", checked: 3, exhausted: true }))).toBe(100);
  });
});

describe("the dates a fetch covered", () => {
  // Intl may use thin spaces; compare with plain spaces.
  const flat = (t: string | null) => t?.replace(/\s/g, " ") ?? null;
  const range = (oldest: string | null, newest: string | null, tz = "UTC") => flat(fetchRange({ oldest, newest }, "en-US", tz));
  it("says nothing before the first e-mail is checked", () => {
    expect(range(null, null)).toBeNull();
  });
  it("gives one date when every e-mail came the same day", () => {
    expect(range("2026-11-21T09:00:00Z", "2026-11-21T22:30:00Z")).toBe("E-mails received Nov 21, 2026");
    expect(range("2026-11-21T09:00:00Z", null)).toBe("E-mails received Nov 21, 2026");
  });
  it("gives the first and last day otherwise, across months and years", () => {
    expect(range("2026-11-21T09:00:00Z", "2026-11-23T22:30:00Z")).toBe("E-mails received Nov 21 to 23, 2026");
    expect(range("2026-10-21T09:00:00Z", "2026-11-03T08:00:00Z")).toBe("E-mails received Oct 21 to Nov 3, 2026");
    expect(range("2025-12-21T09:00:00Z", "2026-01-03T08:00:00Z")).toBe("E-mails received Dec 21, 2025 to Jan 3, 2026");
  });
  it("uses the reader's own time zone", () => {
    // 22:30 UTC on the 21st is already the 22nd in India.
    expect(range("2026-11-21T09:00:00Z", "2026-11-21T22:30:00Z", "Asia/Kolkata")).toBe("E-mails received Nov 21 to 22, 2026");
  });
  it("copes with the ends swapped or a bad date", () => {
    expect(flat(formatDateRange("2026-11-23T00:00:00Z", "2026-11-21T00:00:00Z", "en-US", "UTC"))).toBe("Nov 21 to 23, 2026");
    expect(formatDateRange("2026-11-21T00:00:00Z", "nonsense", "en-US", "UTC")).toBe("Nov 21, 2026");
    expect(formatDateRange("nonsense", null)).toBe("No date");
  });
});
