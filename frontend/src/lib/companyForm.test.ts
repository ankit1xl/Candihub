import { describe, expect, it } from "vitest";
import { emailLooksValid, emptyProfile, normalHex, passwordProblem, profileBody, profileOf, profileProblem } from "@/components/CompanyForm";
import type { Company } from "./types";

describe("company form checks", () => {
  it("asks for a name of 2 to 120 characters, whitespace not counted twice", () => {
    expect(profileProblem({ ...emptyProfile(), name: " " })).toMatch(/name/);
    expect(profileProblem({ ...emptyProfile(), name: "A  " })).toMatch(/at least 2/);
    expect(profileProblem({ ...emptyProfile(), name: "x".repeat(121) })).toMatch(/120/);
    expect(profileProblem({ ...emptyProfile(), name: "  Acme   Realty " })).toBeNull();
  });

  it("checks the optional fields only when they are filled in", () => {
    const ok = { ...emptyProfile(), name: "Acme" };
    expect(profileProblem({ ...ok, support_email: "nope" })).toMatch(/e-mail/);
    expect(profileProblem({ ...ok, brand_color: "red" })).toMatch(/hex/);
    expect(profileProblem({ ...ok, website: "acme .com" })).toMatch(/spaces/);
    expect(profileProblem({ ...ok, support_email: "help@acme.example.com", brand_color: "#1A3330", website: "acme.com" })).toBeNull();
  });

  it("normalises colours and recognises e-mail addresses", () => {
    expect(normalHex("#1A3330")).toBe("#1a3330");
    expect(normalHex("abc")).toBe("#aabbcc");
    expect(normalHex("#12345")).toBeNull();
    expect(emailLooksValid(" ada@acme.example.com ")).toBe(true);
    expect(emailLooksValid("ada@acme")).toBe(false);
  });

  it("matches the server's password rule", () => {
    expect(passwordProblem("short1")).toMatch(/10/);
    expect(passwordProblem("onlyletters")).toMatch(/mix/);
    expect(passwordProblem("1234567890")).toMatch(/mix/);
    expect(passwordProblem("correct-horse-42")).toBeNull();
  });

  it("sends trimmed values, and an empty field clears it", () => {
    const company = { name: "Acme", region: "GB", legal_name: "Acme Ltd", website: null, support_email: null, support_phone: null,
      office_address: null, vat_number: null, brand_color: "#1a3330", tagline: null } as unknown as Company;
    const form = profileOf(company);
    expect(form.website).toBe("");
    expect(profileBody({ ...form, legal_name: "  Acme Holdings  ", brand_color: "" })).toMatchObject({
      name: "Acme", region: "GB", legal_name: "Acme Holdings", brand_color: "", website: "",
    });
  });
});
