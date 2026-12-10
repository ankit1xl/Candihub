import { describe, expect, it } from "vitest";
import { companySort, companyStatus, filterCompanies, inboxHealth, intakeSegments, percentLabel } from "./companies";
import type { Company, CompanyCounts } from "./types";

const docs = (p: Partial<CompanyCounts["documents"]> = {}): CompanyCounts["documents"] => ({
  received: 0, evaluated: 0, evaluated_upload: 0, evaluated_email: 0, duplicates: 0, failed: 0, pending: 0, not_cv: 0,
  evaluated_last_30_days: 0, ...p,
});

describe("intakeSegments", () => {
  it("splits what was received in a fixed order with shares that add up to 1", () => {
    const s = intakeSegments(docs({ received: 236, evaluated: 230, duplicates: 5, failed: 1 }));
    expect(s.map((x) => x.key)).toEqual(["evaluated", "duplicates", "processing", "failed"]);
    expect(s.map((x) => x.value)).toEqual([230, 5, 0, 1]);
    expect(s.reduce((n, x) => n + x.share, 0)).toBeCloseTo(1);
  });

  it("gives every share 0 when nothing was received, and ignores negative counts", () => {
    expect(intakeSegments(docs()).every((x) => x.share === 0)).toBe(true);
    const s = intakeSegments(docs({ evaluated: 3, failed: -2 }));
    expect(s.find((x) => x.key === "failed")).toMatchObject({ value: 0, share: 0 });
    expect(s[0]!.share).toBe(1);
  });
});

describe("percentLabel", () => {
  it("never rounds something into 0% or 100%", () => {
    expect(percentLabel(0)).toBe("0%");
    expect(percentLabel(NaN)).toBe("0%");
    expect(percentLabel(1)).toBe("100%");
    expect(percentLabel(1 / 236)).toBe("<1%");
    expect(percentLabel(0.998)).toBe(">99%");
    expect(percentLabel(230 / 236)).toBe("97%");
  });
});

describe("inboxHealth", () => {
  const m = (total: number, connected: number) => ({ total, connected, emails_checked: 0, last_success_at: null });
  it("says whether the inboxes import", () => {
    expect(inboxHealth(m(0, 0))).toEqual({ tone: "neutral", label: "No inbox connected" });
    expect(inboxHealth(m(1, 1))).toEqual({ tone: "success", label: "Importing" });
    expect(inboxHealth(m(3, 3))).toEqual({ tone: "success", label: "All importing" });
    expect(inboxHealth(m(3, 2)).label).toBe("1 inbox needs signing in again");
    expect(inboxHealth(m(3, 1))).toEqual({ tone: "warning", label: "2 inboxes need signing in again" });
  });
});

describe("filterCompanies", () => {
  const counts = (received: number, candidates = 0) =>
    ({ documents: docs({ received }), candidates: { active: candidates, archived: 0 } }) as unknown as CompanyCounts;
  const co = (id: number, name: string, p: Partial<Company> = {}): Company => ({
    id, name, slug: name.toLowerCase(), is_active: true, created_at: `2026-12-0${id}T10:00:00Z`, updated_at: "", country: "United Arab Emirates",
    currency: "AED", region: "AE", logo_url: null, legal_name: null, website: null, support_email: null, support_phone: null,
    office_address: null, vat_number: null, brand_color: null, tagline: null, counts: counts(0), ...p,
  });
  const items = [
    co(1, "1XL Infra", { counts: counts(236, 5) }),
    co(2, "Ōrion Labs", { is_active: false, country: "India", currency: "INR", region: "IN", counts: counts(12, 40) }),
    co(3, "acme", { legal_name: "Acme Trading LLC", counts: counts(236, 5) }),
  ];
  const names = (x: Company[]) => x.map((c) => c.name);

  it("sorts by name without caring about case, by most CVs, or newest first", () => {
    expect(names(filterCompanies(items, {}))).toEqual(["1XL Infra", "acme", "Ōrion Labs"]);
    expect(names(filterCompanies(items, { sort: "cvs" }))).toEqual(["1XL Infra", "acme", "Ōrion Labs"]);
    expect(names(filterCompanies(items, { sort: "newest" }))).toEqual(["acme", "Ōrion Labs", "1XL Infra"]);
    expect(names(filterCompanies(items, { sort: "candidates" }))).toEqual(["Ōrion Labs", "1XL Infra", "acme"]);
  });

  it("filters by status and by every word of the search, ignoring accents and case", () => {
    expect(names(filterCompanies(items, { status: "off" }))).toEqual(["Ōrion Labs"]);
    expect(names(filterCompanies(items, { status: "active" }))).toEqual(["1XL Infra", "acme"]);
    expect(names(filterCompanies(items, { q: "orion" }))).toEqual(["Ōrion Labs"]);
    expect(names(filterCompanies(items, { q: "  trading   acme " }))).toEqual(["acme"]);
    expect(names(filterCompanies(items, { q: "india" }))).toEqual(["Ōrion Labs"]);
    expect(names(filterCompanies(items, { q: "india", status: "active" }))).toEqual([]);
  });

  it("does not change the list it was given", () => {
    const before = names(items);
    filterCompanies(items, { sort: "newest" });
    expect(names(items)).toEqual(before);
  });

  it("reads status and sort from the address, falling back for anything else", () => {
    expect([companyStatus("off"), companyStatus("x"), companyStatus(null)]).toEqual(["off", "all", "all"]);
    expect([companySort("cvs"), companySort("candidates"), companySort("newest"), companySort("drop table")]).toEqual(["cvs", "candidates", "newest", "name"]);
  });
});
