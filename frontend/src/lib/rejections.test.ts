import { describe, expect, it } from "vitest";
import {
  bandsText, dayText, draftBody, draftProblem, rejectionHeadline, renderTemplate, roleLine, roleSourceText, sameDraft,
  sampleValues, unknownFillIns, type RejectionDraft, type RejectionItem, type RejectionSettings,
} from "./rejections";

const SETTINGS: Pick<RejectionSettings, "days_range" | "limits" | "placeholders" | "band_options"> = {
  days_range: [1, 90],
  limits: { subject: 200, body: 5000, company: 100, daily: 300 },
  placeholders: ["first_name", "full_name", "role", "company", "applied_date"].map((key) => ({ key, label: key })),
  band_options: [
    { key: "weak", label: "Weak match", min: 0, max: 50 },
    { key: "partial", label: "Partial match", min: 50, max: 65 },
    { key: "good", label: "Good match", min: 65, max: 80 },
  ],
};
const draft = (over: Partial<RejectionDraft> = {}): RejectionDraft => ({
  enabled: true, days: "14", bands: ["weak"], company: "Acme Ltd",
  subject: "Your application for {role} at {company}", body: "Dear {first_name},\n\nThank you.", ...over,
});
const item = (over: Partial<RejectionItem> = {}): RejectionItem => ({
  message_id: 1, state: "planned", reason: null, due_at: null, received_at: null, mailbox_id: 1, mailbox: "hr@acme.com",
  to_address: "alex@example.com", to_name: "Alex Morgan", candidate_id: 3, candidate_name: "Alex Morgan", job_id: 7,
  role: "Java Developer", role_source: "subject", chosen_by: null, score: 40.4, band: "weak", band_label: "Weak match",
  sent_at: null, subject: null, attempts: 0, last_error: null, ...over,
});

describe("renderTemplate", () => {
  it("fills in the known names and leaves anything else as it is", () => {
    const v = { first_name: "Alex", role: "Java Developer" };
    expect(renderTemplate("Dear {first_name}, about {role}.", v)).toBe("Dear Alex, about Java Developer.");
    expect(renderTemplate("{nope} and {first_name} and {first_name}", v)).toBe("{nope} and Alex and Alex");
    expect(renderTemplate("no fill-ins {", v)).toBe("no fill-ins {");
  });
  it("does not treat what a value contains as a fill-in", () => {
    expect(renderTemplate("{first_name}", { first_name: "{role}", role: "X" })).toBe("{role}");
  });
});

describe("unknownFillIns", () => {
  it("lists each unknown name once", () => {
    expect(unknownFillIns("{a} {first_name} {a} {b} {}", ["first_name"])).toEqual(["a", "b", ""]);
    expect(unknownFillIns("all good {role}", ["role"])).toEqual([]);
  });
});

describe("dayText and sampleValues", () => {
  it("writes the date as the server does, in UTC", () => {
    expect(dayText(new Date("2026-11-21T23:30:00Z"))).toBe("21 November 2026");
    expect(dayText(new Date("2026-01-03T00:00:00Z"))).toBe("3 January 2026");
  });
  it("uses the first open role, else a stand-in, and a date 14 days back", () => {
    const now = new Date("2026-12-07T10:00:00Z");
    expect(sampleValues(" Acme ", "Java Developer", now)).toEqual({
      first_name: "Alex", full_name: "Alex Morgan", role: "Java Developer", company: "Acme", applied_date: "23 November 2026",
    });
    expect(sampleValues("Acme", null, now).role).toBe("Software Engineer");
  });
});

describe("draftProblem", () => {
  it("accepts a complete draft", () => {
    expect(draftProblem(draft(), SETTINGS)).toBeNull();
  });
  it("checks the number of days", () => {
    for (const days of ["", "0", "91", "1.5", "-3", "ten"]) {
      expect(draftProblem(draft({ days }), SETTINGS)).toBe("Choose a number of days from 1 to 90");
    }
    expect(draftProblem(draft({ days: " 90 " }), SETTINGS)).toBeNull();
    expect(draftProblem(draft({ days: "1" }), SETTINGS)).toBeNull();
  });
  it("needs a score band, a subject and a message", () => {
    expect(draftProblem(draft({ bands: [] }), SETTINGS)).toMatch(/at least one/);
    expect(draftProblem(draft({ subject: "   " }), SETTINGS)).toBe("Enter a subject");
    expect(draftProblem(draft({ body: "\n \n" }), SETTINGS)).toBe("Enter the message");
  });
  it("keeps to the limits", () => {
    expect(draftProblem(draft({ subject: "x".repeat(201) }), SETTINGS)).toMatch(/subject can be at most 200/);
    expect(draftProblem(draft({ subject: `${"x".repeat(100)}    ${"y".repeat(99)}` }), SETTINGS)).toBeNull();
    expect(draftProblem(draft({ body: "x".repeat(5001) }), SETTINGS)).toMatch(/message can be at most 5,000/);
    expect(draftProblem(draft({ company: "x".repeat(101) }), SETTINGS)).toMatch(/company name can be at most 100/);
  });
  it("rejects fill-ins it does not know", () => {
    expect(draftProblem(draft({ body: "Hi {firstname}" }), SETTINGS)).toBe("{firstname} is not a fill-in this template knows");
  });
  it("needs the company name only when the template uses it", () => {
    expect(draftProblem(draft({ company: " " }), SETTINGS)).toMatch(/company name/);
    expect(draftProblem(draft({ company: "", subject: "Your application", body: "Dear {first_name}" }), SETTINGS)).toBeNull();
  });
});

describe("draftBody and sameDraft", () => {
  it("cleans the text as the server stores it", () => {
    expect(draftBody(draft({ days: " 7 ", company: "  Acme   Ltd ", subject: " A  {role}\n", body: "\n\nDear x,  \r\n\r\nBye \n\n" })))
      .toEqual({ enabled: true, days: 7, bands: ["weak"], company: "Acme Ltd", subject: "A {role}", body: "Dear x,\n\nBye" });
  });
  it("treats whitespace-only edits as no change", () => {
    expect(sameDraft(draft(), draft({ subject: " Your application for {role}  at {company} " }))).toBe(true);
    expect(sameDraft(draft(), draft({ days: "15" }))).toBe(false);
    expect(sameDraft(draft(), draft({ bands: ["weak", "partial"] }))).toBe(false);
    expect(sameDraft(draft(), draft({ enabled: false }))).toBe(false);
  });
});

describe("words", () => {
  it("names the chosen bands in order", () => {
    expect(bandsText(["weak"], SETTINGS.band_options)).toBe("Weak match");
    expect(bandsText(["partial", "weak"], SETTINGS.band_options)).toBe("Weak or Partial match");
    expect(bandsText(["good", "weak", "partial"], SETTINGS.band_options)).toBe("Weak, Partial or Good match");
  });
  it("says where the role came from", () => {
    expect(roleSourceText({ role_source: "recruiter", chosen_by: "Rita" })).toBe("Role chosen by Rita");
    expect(roleSourceText({ role_source: "subject" })).toBe("Role named in the e-mail subject");
    expect(roleSourceText({ role_source: "best" })).toMatch(/scores best/);
    expect(roleSourceText({ role_source: null })).toBeNull();
  });
  it("puts the role, band and score on one line", () => {
    expect(roleLine(item())).toBe("Java Developer · Weak match (40)");
    expect(roleLine(item({ band_label: null }))).toBe("Java Developer");
    expect(roleLine(item({ role: null }))).toBeNull();
  });
  it("gives each state a headline, with no dashes", () => {
    const now = new Date("2026-12-07T10:00:00Z");
    expect(rejectionHeadline(item({ due_at: "2026-12-06T10:00:00Z" }), now)).toEqual({ text: "Goes out within a minute", tone: "info" });
    expect(rejectionHeadline(item({ due_at: "2026-12-20T10:00:00Z" }), now).text).toMatch(/^Goes out on /);
    expect(rejectionHeadline(item({ state: "waiting", due_at: "2026-12-01T10:00:00Z" }), now).text).toBe("Waiting to go out");
    expect(rejectionHeadline(item({ state: "sent", sent_at: "2026-12-01T10:00:00Z" }), now).tone).toBe("success");
    expect(rejectionHeadline(item({ state: "failed" }), now)).toEqual({ text: "Could not be sent", tone: "danger" });
    for (const state of ["planned", "not_planned", "waiting", "held", "sending", "sent", "skipped", "failed", "off", "not_covered"] as const) {
      expect(rejectionHeadline(item({ state, due_at: "2026-12-20T10:00:00Z", sent_at: "2026-12-01T10:00:00Z" }), now).text).not.toMatch(/[–—]/);
    }
  });
});
