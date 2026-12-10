/* featureos:page-performance@1.2.0 featureos:scheduled-reports-module@1.0.10 */
import { describe, expect, it } from "vitest";
import { roleAllows } from "./auth";
import { crumbFor, homeFor, settingsHref, settingsLinks, settingsTab, settingsTabsFor, visibleNav } from "./routes";
import { companyParam } from "./companies";
import type { Role } from "./types";

const ROLES: Role[] = ["super_admin", "developer", "recruiter", "employee"];
const nav = (role: Role) => visibleNav(role).map((n) => n.to);

describe("roleAllows", () => {
  it("ranks the company roles employee < recruiter < developer", () => {
    expect(roleAllows("developer", "recruiter")).toBe(true);
    expect(roleAllows("developer", "employee")).toBe(true);
    expect(roleAllows("recruiter", "developer")).toBe(false);
    expect(roleAllows("employee", "recruiter")).toBe(false);
    expect(roleAllows("employee", "employee")).toBe(true);
  });

  it("keeps the super admin out of company ranks, and only the super admin passes super_admin", () => {
    for (const r of ["developer", "recruiter", "employee"] as Role[]) {
      expect(roleAllows("super_admin", r)).toBe(false);
      expect(roleAllows(r, "super_admin")).toBe(false);
    }
    expect(roleAllows("super_admin", "super_admin")).toBe(true);
    expect(roleAllows(null, "employee")).toBe(false);
    expect(roleAllows("viewer" as Role, "employee")).toBe(false);
  });
});

describe("navigation per role", () => {
  it("gives the super admin the platform only, never a company's pages", () => {
    expect(nav("super_admin")).toEqual(["/companies", "/performance", "/reports", "/settings"]);
    expect(homeFor("super_admin")).toBe("/companies");
  });

  it("gives company roles their company's pages, and uploads to recruiters and developers", () => {
    for (const r of ["developer", "recruiter"] as Role[]) expect(nav(r)).toContain("/upload");
    expect(nav("employee")).not.toContain("/upload");
    for (const r of ["developer", "recruiter", "employee"] as Role[]) {
      expect(nav(r)).not.toContain("/companies");
      expect(nav(r)).toContain("/dashboard");
      expect(homeFor(r)).toBe("/dashboard");
    }
  });

  it("gives Scheduled reports to the super admin and developers only (featureos:scheduled-reports-module@1.0.10)", () => {
    expect(nav("developer")).toContain("/reports");
    expect(nav("recruiter")).not.toContain("/reports");
    expect(nav("employee")).not.toContain("/reports");
    expect(visibleNav("employee", true).map((n) => n.to)).not.toContain("/reports");
  });

  it("shows nothing but Settings to an unknown role", () => {
    expect(visibleNav(null).map((n) => n.to)).toEqual(["/settings"]);
  });
});

describe("settings tabs per role", () => {
  it("matches what each role may open", () => {
    expect(settingsTabsFor("super_admin")).toEqual(["platform", "scoring", "gmail", "email", "ai", "uploads", "retention", "users", "audit", "account"]);
    expect(settingsTabsFor("developer")).toEqual(["gmail", "rejections", "ai", "scoring", "users", "audit", "account"]);
    expect(settingsTabsFor("recruiter")).toEqual(["rejections", "account"]);
    expect(settingsTabsFor("employee")).toEqual(["account"]);
  });

  it("falls back to the role's first tab for a tab it may not open", () => {
    expect(settingsTab("recruiter", "users")).toBe("rejections");
    expect(settingsTab("employee", "audit")).toBe("account");
    expect(settingsTab("developer", "email")).toBe("gmail");
    expect(settingsTab("developer", "retention")).toBe("gmail");
    expect(settingsTab("super_admin", "rejections")).toBe("platform");
    expect(settingsTab("super_admin", null)).toBe("platform");
  });

  it("names the breadcrumb after the tab the role really sees", () => {
    expect(crumbFor("/settings", "?tab=users", "recruiter")).toEqual({ section: "Settings", page: "Rejection e-mails" });
    expect(crumbFor("/settings", "?tab=users", "developer")).toEqual({ section: "Settings", page: "Users" });
    expect(crumbFor("/settings", "", "employee")).toEqual({ section: "Account", page: "My account" });
    expect(crumbFor("/nowhere", "", "super_admin")).toEqual({ section: "Platform", page: "Companies" });
    expect(crumbFor("/companies/7", "", "super_admin")).toEqual({
      section: "Platform", page: "Companies", pageTo: "/companies", record: { kind: "company", id: "7" },
    });
  });

  it("gives every role a My account tab", () => {
    for (const r of ROLES) expect(settingsTabsFor(r)).toContain("account");
  });
});

describe("companyParam", () => {
  it("accepts positive whole numbers only", () => {
    expect(companyParam("12")).toBe(12);
    for (const bad of [null, "", "0", "-1", "1.5", "1e3", "abc", "12abc", "9999999999999"]) expect(companyParam(bad)).toBeNull();
  });
});

describe("settings sections in the sidebar", () => {
  it("lists every section of the role, the first one at plain /settings", () => {
    for (const r of ROLES) {
      const links = settingsLinks(r);
      const tabs = settingsTabsFor(r);
      if (tabs.length < 2) { expect(links).toEqual([]); continue; }
      expect(links.map((l) => l.tab)).toEqual(tabs);
      expect(links[0]!.to).toBe("/settings");
      for (const l of links.slice(1)) expect(l.to).toBe(`/settings?tab=${l.tab}`);
      // Every link opens the section it names
      for (const l of links) expect(settingsTab(r, new URL(l.to, "http://x").searchParams.get("tab"))).toBe(l.tab);
    }
  });

  it("gives the read-only employee no sub-menu, only My account", () => {
    expect(settingsLinks("employee")).toEqual([]);
    expect(settingsHref("employee", "account")).toBe("/settings");
    expect(settingsHref("developer", "audit")).toBe("/settings?tab=audit");
  });
});

describe("the super admin's read-only company view", () => {
  it("leaves out settings, notifications and exports", async () => {
    const { hiddenInView, visibleNav } = await import("./routes");
    expect(["/settings", "/settings?tab=account", "/notifications", "/exports/12"].every(hiddenInView)).toBe(true);
    expect(["/dashboard", "/candidates", "/settingsx", "/jobs/1/match", "/notification"].some(hiddenInView)).toBe(false);
    const viewing = visibleNav("employee", true).map((n) => n.to);
    expect(viewing).toEqual(["/dashboard", "/pipeline", "/candidates", "/jobs", "/processing"]);
    expect(visibleNav("employee").map((n) => n.to)).toContain("/settings");
  });

  it("names the account by who it really is", async () => {
    const { accountRoleLabel } = await import("./auth");
    const base = { id: 1, email: "s@x.io", full_name: "Sam", company_id: 3, company: null, is_active: true, created_at: "", last_login_at: null };
    expect(accountRoleLabel({ ...base, role: "employee", real_role: "super_admin", viewing: { company: { id: 3, name: "Acme", logo_url: null, is_active: true }, since: null } })).toBe("Super admin");
    expect(accountRoleLabel({ ...base, role: "employee", viewing: null })).toBe("Employee");
    expect(accountRoleLabel(null)).toBe("");
  });
});
