/* featureos:scheduled-reports-module@1.0.10 */
import { describe, expect, it } from "vitest";
import { emptyDefinition, type PartOption, type ReportDefinition, type ReportOptions } from "./reports";
import {
  addAddresses, addMessages, canonical, changeCadence, coversWords, EMPTY_STASH, fieldDomId, fieldsOf, firstStep, fitToOptions,
  followCadence, formatErrors, inCatalogueOrder, isDirty, localErrors, MSG, outsideWarning, reconcileFormats, splitAddresses,
  statusLine, stepDone, switchMode, toggleSheet,
} from "./reportsForm";

const part = (key: string, group: string, extra: Partial<PartOption> = {}): PartOption => ({
  key, label: key, group, line: `${key} line`, company_line: `${key} company line`, source: "src", one_row: "row", measured: "m",
  locked: false, locked_reason: null, per_person: false, ...extra,
});

const options = (role: "super_admin" | "developer" = "super_admin"): ReportOptions => ({
  role,
  scope_word: "company",
  product: "Candihub",
  products: ["Candihub"],
  zone: "Asia/Kolkata",
  zone_label: "Asia/Kolkata (GMT+5:30)",
  groups: [
    { label: "CV intake", parts: [part("cvs_received", "CV intake"), part("cv_reading", "CV intake")] },
    { label: "Team", parts: [part("team", "Team", { per_person: true })] },
  ],
  sheets: [
    { key: "by_job", label: "By job", line: "", company_only: false, personal: false },
    { key: "by_company", label: "By company", line: "", company_only: true, personal: false },
    { key: "by_person", label: "By person", line: "", company_only: true, personal: true },
    { key: "login_history", label: "Login history", line: "", company_only: true, personal: true },
  ],
  starts: [],
  own_company: role === "developer" ? { id: 7, name: "Acme" } : null,
  mail: { configured: true, tested: false, note: null },
  excluded: [],
  login_columns: [{ key: "method", label: "Signed in with", line: "" }],
  login_not_kept: "",
});

const def = (p: Partial<ReportDefinition> = {}): ReportDefinition => ({ ...emptyDefinition("Asia/Kolkata"), ...p });
const ready = (p: Partial<ReportDefinition> = {}) =>
  def({ name: "Weekly hiring", parts: ["cvs_received"], recipients: [{ address: "ada@acme.test", name: null, user_id: null }], ...p });

describe("the four format rules (part 57)", () => {
  it("nothing ticked points at the parts", () => {
    expect(formatErrors(def())).toEqual({ parts: MSG.nothing });
  });
  it("no format", () => {
    expect(formatErrors(def({ parts: ["team"], formats: { pdf: false, xlsx: false, attach: true } }))).toEqual({ formats: MSG.noFormat });
  });
  it("a breakdown without Excel", () => {
    expect(formatErrors(def({ parts: ["team"], sheets: ["by_job"] }))).toEqual({ formats: MSG.sheetsNeedExcel });
  });
  it("a PDF with no part names the steps", () => {
    const e = formatErrors(def({ sheets: ["by_job"], formats: { pdf: true, xlsx: true, attach: true } }));
    expect(e).toEqual({ formats: MSG.pdfNeedsPart });
    expect(e.formats).toContain("Tick a part in step 1, or untick PDF in step 4");
  });
  it("a sendable report has none", () => {
    expect(formatErrors(def({ parts: ["team"], sheets: ["by_job"], formats: { pdf: true, xlsx: true, attach: true } }))).toEqual({});
  });
});

describe("Excel only (part 187)", () => {
  it("turns PDF off and Excel on when only sheets are ticked", () => {
    const r = reconcileFormats(def({ sheets: ["by_job"] }), false);
    expect(r.def.formats).toMatchObject({ pdf: false, xlsx: true });
    expect(r.autoPdfOff).toBe(true);
    expect(formatErrors(r.def)).toEqual({});
  });
  it("gives the PDF back when a part is ticked again", () => {
    const off = reconcileFormats(def({ sheets: ["by_job"] }), false);
    const back = reconcileFormats({ ...off.def, parts: ["team"] }, off.autoPdfOff);
    expect(back.def.formats).toMatchObject({ pdf: true, xlsx: true });
    expect(back.autoPdfOff).toBe(false);
  });
  it("leaves a PDF the person turned off alone", () => {
    const d = def({ parts: ["team"], formats: { pdf: false, xlsx: true, attach: true } });
    expect(reconcileFormats(d, false).def).toBe(d);
  });
  it("ticking a sheet turns Excel on", () => {
    const r = toggleSheet(def({ parts: ["team"] }), "by_job", true);
    expect(r.excelTurnedOn).toBe(true);
    expect(r.def.formats.xlsx).toBe(true);
    expect(toggleSheet(r.def, "by_job", false).def.sheets).toEqual([]);
  });
});

describe("who the report is about (parts 155, 157)", () => {
  it("leaving company mode takes out the company-only sheets and says which; coming back puts them back", () => {
    const o = options();
    const start = def({ mode: "companies", companies: [{ id: 3, people: [1, 2] }], sheets: ["by_job", "by_person", "login_history"] });
    const out = switchMode(start, "business", EMPTY_STASH, o);
    expect(out.def.sheets).toEqual(["by_job"]);
    expect(out.def.companies).toEqual([]);
    expect(out.message).toContain("By person and Login history");
    const back = switchMode(out.def, "companies", out.stash, o);
    expect(back.def.sheets).toEqual(["by_job", "by_person", "login_history"]);
    expect(back.def.companies).toEqual([{ id: 3, people: [1, 2] }]);
    expect(back.message).toBe("Put back: By person and Login history.");
  });
  it("a developer's company report is its own company", () => {
    const r = switchMode(def(), "companies", EMPTY_STASH, options("developer"));
    expect(r.def.companies).toEqual([{ id: 7, people: "all" }]);
  });
  it("a company report needs a company, and the caps are stated", () => {
    expect(localErrors(ready({ mode: "companies" }), options()).companies).toBe("Choose at least one company.");
    const many = Array.from({ length: 51 }, (_, i) => ({ id: i + 1, people: "all" as const }));
    expect(localErrors(ready({ mode: "companies", companies: many }), options()).companies).toMatch(/at most 50 companies/);
    const people = Array.from({ length: 501 }, (_, i) => i + 1);
    expect(localErrors(ready({ mode: "companies", companies: [{ id: 1, people }] }), options()).people).toMatch(/at most 500 picked people/);
  });
  it("login history is refused in a whole-business report with the server's sentence", () => {
    expect(localErrors(ready({ sheets: ["login_history"], formats: { pdf: true, xlsx: true, attach: true } }), options()).sheets).toBe(MSG.loginOnlyCompanies);
  });
  it("says what it covers in the list row's words", () => {
    expect(coversWords(def({ mode: "companies", companies: [{ id: 1, people: "all" }, { id: 2, people: [4, 5, 6] }] }))).toBe("2 companies · 3 people picked");
    expect(coversWords(def())).toBe("");
  });
  it("warns about names going to outside recipients (part 164)", () => {
    const o = options();
    const d = ready({ mode: "companies", companies: [{ id: 1, people: "all" }], sheets: ["by_person"], formats: { pdf: true, xlsx: true, attach: true } });
    expect(outsideWarning(d, o)).toContain("1 recipient is not a Candihub account of this workspace");
    expect(outsideWarning({ ...d, recipients: [{ address: "x@acme.test", name: "X", user_id: 4 }] }, o)).toBeNull();
    expect(outsideWarning({ ...d, sheets: ["by_company"] }, o)).toBeNull();
  });
});

describe("addresses (Validation → Recipients)", () => {
  it("splits a bulk paste on commas, semicolons, spaces and newlines", () => {
    expect(splitAddresses("a@x.io, b@x.io;c@x.io\nd@x.io  <e@x.io>")).toEqual(["a@x.io", "b@x.io", "c@x.io", "d@x.io", "e@x.io"]);
  });
  it("adds the good ones, lower-case, and names the rest", () => {
    const r = addAddresses([{ address: "ada@acme.test", name: null, user_id: null }], "ADA@acme.test, Bob@Acme.test, nope, x@y", [
      { user_id: 9, name: "Bob Smith", address: "bob@acme.test" },
    ]);
    expect(r.added).toEqual(["bob@acme.test"]);
    expect(r.recipients[1]).toEqual({ address: "bob@acme.test", name: "Bob Smith", user_id: 9 });
    expect(r.duplicates).toEqual(["ada@acme.test"]);
    expect(r.bad).toEqual(["nope", "x@y"]);
    const msgs = addMessages(r);
    expect(msgs[0]).toBe("<ada@acme.test> is already on the list.");
    expect(msgs[1]).toBe("These are not an email address, so they were not added: nope, x@y.");
  });
  it("states the cap in the refusal", () => {
    const full = Array.from({ length: 50 }, (_, i) => ({ address: `p${i}@acme.test`, name: null, user_id: null }));
    const r = addAddresses(full, "late@acme.test");
    expect(r.overCap).toEqual(["late@acme.test"]);
    expect(addMessages(r)[0]).toMatch(/at most 50 addresses/);
  });
});

describe("the cadence word follows the schedule (part 63)", () => {
  it("keeps the case", () => {
    expect(followCadence("Daily report", "daily", "weekly")).toEqual({ text: "Weekly report", changed: true });
    expect(followCadence("DAILY intake", "daily", "monthly").text).toBe("MONTHLY intake");
    expect(followCadence("our daily numbers", "daily", "weekly").text).toBe("our weekly numbers");
  });
  it("leaves a text without the word alone", () => {
    expect(followCadence("Hiring numbers", "daily", "weekly")).toEqual({ text: "Hiring numbers", changed: false });
    expect(followCadence("Dailyness", "daily", "weekly").changed).toBe(false);
  });
  it("changes the name and the subject together, and says so in one line", () => {
    const r = changeCadence(def({ name: "Daily intake", subject: "Daily CVs", schedule: { ...def().schedule, cadence: "daily", weekdays: [1, 2, 3, 4, 5] } }), "weekly");
    expect(r.def.name).toBe("Weekly intake");
    expect(r.def.subject).toBe("Weekly CVs");
    expect(r.def.schedule.weekdays).toEqual([1]);
    expect(r.notice).toBe("“Daily” is now “Weekly” in the name and the subject, to match the schedule.");
    expect(changeCadence(def({ name: "Intake" }), "monthly").notice).toBeNull();
  });
});

describe("the other checks", () => {
  it("a ready report passes", () => {
    expect(localErrors(ready(), options())).toEqual({});
  });
  it("names each missing thing on its own field", () => {
    const e = localErrors(def({ name: "  ", schedule: { ...def().schedule, cadence: "daily", weekdays: [], time: "09:10" } }), options());
    expect(e.name).toBe("Give the report a name.");
    expect(e.recipients).toBe("Add at least one email address.");
    expect(e["schedule.weekdays"]).toBe("Tick at least one day.");
    expect(e["schedule.time"]).toBeDefined();
    expect(firstStep(e)).toBe(1);
    expect(firstStep({ name: "x", recipients: "y" })).toBe(2);
    expect(firstStep({})).toBeNull();
  });
  it("custom login dates are checked when login history is ticked", () => {
    const d = ready({ mode: "companies", companies: [{ id: 1, people: "all" }], sheets: ["login_history"], formats: { pdf: true, xlsx: true, attach: true },
      login: { dates: "custom", date_from: "2026-11-05", date_to: "2026-11-01", kinds: "successful", columns: [] } });
    expect(localErrors(d, options())["login.date_to"]).toBe("The last day is before the first day.");
    expect(stepDone(d, 1, options())).toBe(false);
  });
  it("reads field errors out of an API answer", () => {
    expect(fieldsOf({ detail: "x", code: "VALIDATION", fields: { name: "Taken", n: 3 } })).toEqual({ name: "Taken" });
    expect(fieldsOf(null)).toEqual({});
  });
  it("maps a field to the control that fixes it", () => {
    expect(fieldDomId("recipients.3")).toBe("rp-recipients");
    expect(fieldDomId("schedule.time")).toBe("rp-schedule-time");
    expect(fieldDomId("login.date_from")).toBe("rp-login-date_from");
    expect(fieldDomId("name")).toBe("rp-name");
  });
});

describe("loading and comparing", () => {
  it("drops parts that no longer exist and falls back to an offered row limit", () => {
    const r = fitToOptions(def({ parts: ["team", "gone"], row_limit: 7, sheets: ["by_job"] }), options());
    expect(r.def.parts).toEqual(["team"]);
    expect(r.dropped).toEqual(["gone"]);
    expect(r.def.row_limit).toBe(10);
  });
  it("keeps parts in catalogue order", () => {
    expect(inCatalogueOrder(["team", "cvs_received"], options())).toEqual(["cvs_received", "team"]);
  });
  it("is not dirty when only the order of ticks differs", () => {
    const a = def({ parts: ["a", "b"], schedule: { ...def().schedule, weekdays: [3, 1] } });
    const b = def({ parts: ["b", "a"], schedule: { ...def().schedule, weekdays: [1, 3] } });
    expect(canonical(a)).toBe(canonical(b));
    expect(isDirty(a, b)).toBe(false);
    expect(isDirty(a, { ...a, name: "x" })).toBe(true);
  });
  it("says the save bar's status in the spec's words (part 55)", () => {
    expect(statusLine(true, false)).toBe("Nothing is sent until you save.");
    expect(statusLine(false, false)).toBe("No changes yet.");
    expect(statusLine(false, true)).toBe("You have unsaved changes.");
  });
});
