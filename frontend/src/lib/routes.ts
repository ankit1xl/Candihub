/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0 featureos:mail-summary@1.0.0 featureos:scheduled-reports-module@1.0.10 */
import type { ComponentType } from "react";
import { matchPath } from "react-router-dom";
import { Activity, Bell, Briefcase, Building2, CalendarClock, Gauge, LayoutDashboard, Mail, Settings, Upload, UserRound, Users } from "lucide-react";
import { roleAllows } from "./auth";
import type { Role } from "./types";

export interface NavItem {
  to: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  end?: boolean;
  /** "company": a company's own pages (never the super admin, who sees no company's records); "platform": the
   *  super admin's. None: everyone. */
  audience?: "company" | "platform";
  role?: Role;
  /** Only these roles (exactly), whatever the audience: Scheduled reports is the super admin's and the developers'. */
  roles?: Role[];
  /** One line of context in the search palette. */
  hint: string;
}

/** The sidebar menu. The palette offers the same pages, filtered by the same rule. */
export const NAV: NavItem[] = [
  { to: "/companies", label: "Companies", icon: Building2, audience: "platform", hint: "Every company on the platform, with its totals" },
  { to: "/performance", label: "Page performance", icon: Gauge, audience: "platform", hint: "How fast each page opens, with alerts when one stays slow" },
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard, audience: "company", hint: "Hiring at a glance" },
  { to: "/upload", label: "Upload CVs", icon: Upload, audience: "company", role: "recruiter", hint: "Add CVs to be read and scored" },
  { to: "/pipeline", label: "Pipeline", icon: Mail, audience: "company", hint: "CVs arriving from the HR inbox" },
  { to: "/candidates", label: "Candidates", icon: Users, audience: "company", hint: "Every candidate on file" },
  { to: "/jobs", label: "Jobs & matching", icon: Briefcase, audience: "company", hint: "Open jobs and their best candidates" },
  { to: "/processing", label: "Processing center", icon: Activity, audience: "company", hint: "CVs and jobs being read" },
  { to: "/reports", label: "Scheduled reports", icon: CalendarClock, roles: ["super_admin", "developer"], hint: "Reports of counts e-mailed on a schedule, as PDF or Excel" },
  { to: "/settings", label: "Settings", icon: Settings, hint: "Settings and accounts" },
];

/** Where each account starts: the super admin on the companies, everyone else on their company's dashboard. */
export const homeFor = (role: Role | null | undefined) => (role === "super_admin" ? "/companies" : "/dashboard");

/** Pages reached from the header rather than the sidebar; offered in the palette too. */
export const EXTRA_PAGES: NavItem[] = [
  { to: "/settings?tab=account", label: "My account", icon: UserRound, hint: "Your name, email and password" },
  { to: "/notifications", label: "Notifications", icon: Bell, hint: "Everything the bell has told you" },
  { to: "/email-settings", label: "Email settings", icon: Mail, hint: "Each email now, in a summary, or not at all" },
];

/** Pages the super admin's read-only company view leaves out: its own settings, notifications, exports and email settings. */
export const hiddenInView = (to: string) => /^\/(settings|notifications|exports|email-settings|reports)(?=[/?#]|$)/.test(to);

/** What the page frame keys its page on: one page with tabs at its own addresses (Email settings) stays mounted, and
 *  keeps its scroll, while it moves between them. */
export const pageKeyOf = (pathname: string) =>
  /^\/email-settings(\/|$)/.test(pathname) ? "/email-settings" : /^\/reports(\/|$)/.test(pathname) ? "/reports" : pathname;

/** The pages an account may open; `viewing`: during the super admin's read-only company view. */
export function visibleNav(role: Role | null | undefined, viewing = false): NavItem[] {
  const platform = role === "super_admin";
  return NAV.filter((n) => (n.audience === "platform" ? platform : n.audience === "company" ? !!role && !platform : true)
    && (!n.role || roleAllows(role, n.role)) && (!n.roles || (!!role && n.roles.includes(role))) && !(viewing && hiddenInView(n.to)));
}

export function isActive(pathname: string, to: string, end?: boolean) {
  if (end) return pathname === to;
  return pathname === to || pathname.startsWith(to + "/");
}

export interface Crumb {
  section: string;
  page: string;
  pageTo?: string;
  /** A record page: the record's id and where its name comes from. */
  record?: { kind: "candidate" | "job" | "company"; id: string };
}

export type SettingsTab = "platform" | "scoring" | "gmail" | "email" | "rejections" | "ai" | "uploads" | "retention" | "users" | "audit" | "account";

export const SETTINGS_TAB_LABEL: Record<SettingsTab, string> = {
  platform: "Platform overview", scoring: "Scoring model", gmail: "Gmail", email: "Outgoing email", rejections: "Rejection e-mails",
  ai: "AI & processing", uploads: "Uploads", retention: "Data retention", users: "Users", audit: "Audit log", account: "My account",
};

/** The Settings sections each role has, in order (the first is the default). */
export function settingsTabsFor(role: Role | null | undefined): SettingsTab[] {
  switch (role) {
    case "super_admin": return ["platform", "scoring", "gmail", "email", "ai", "uploads", "retention", "users", "audit", "account"];
    case "developer": return ["gmail", "rejections", "ai", "scoring", "users", "audit", "account"];
    case "recruiter": return ["rejections", "account"];
    default: return ["account"];
  }
}

export function settingsTab(role: Role | null | undefined, requested: string | null): SettingsTab {
  const tabs = settingsTabsFor(role);
  return requested && (tabs as string[]).includes(requested) ? (requested as SettingsTab) : tabs[0]!;
}

/** The address of a Settings section. The first section is plain /settings, as the Settings page itself writes it. */
export function settingsHref(role: Role | null | undefined, tab: SettingsTab): string {
  return tab === settingsTabsFor(role)[0] ? "/settings" : `/settings?tab=${tab}`;
}

export interface SettingsLink { tab: SettingsTab; label: string; to: string }

/** The Settings sections shown under Settings in the sidebar: none when a role has only one, which Settings opens directly. */
export function settingsLinks(role: Role | null | undefined): SettingsLink[] {
  const tabs = settingsTabsFor(role);
  return tabs.length < 2 ? [] : tabs.map((tab) => ({ tab, label: SETTINGS_TAB_LABEL[tab], to: settingsHref(role, tab) }));
}

/** Route patterns, in the order the router matches them, with the breadcrumb each one shows. */
const ROUTES: { path: string; crumb: (p: Record<string, string | undefined>, search: URLSearchParams, role: Role | null | undefined) => Crumb }[] = [
  { path: "/companies", crumb: () => ({ section: "Platform", page: "Companies" }) },
  { path: "/companies/:id", crumb: (p) => ({ section: "Platform", page: "Companies", pageTo: "/companies", record: { kind: "company", id: p.id! } }) },
  { path: "/performance", crumb: () => ({ section: "Platform", page: "Page performance" }) },
  { path: "/dashboard", crumb: () => ({ section: "Workspace", page: "Dashboard" }) },
  { path: "/upload", crumb: () => ({ section: "Workspace", page: "Upload CVs" }) },
  { path: "/pipeline", crumb: () => ({ section: "Workspace", page: "Pipeline" }) },
  { path: "/candidates", crumb: () => ({ section: "Workspace", page: "Candidates" }) },
  { path: "/candidates/:id", crumb: (p) => ({ section: "Workspace", page: "Candidates", pageTo: "/candidates", record: { kind: "candidate", id: p.id! } }) },
  { path: "/compare", crumb: () => ({ section: "Workspace", page: "Candidate comparison" }) },
  { path: "/jobs", crumb: () => ({ section: "Workspace", page: "Jobs & matching" }) },
  { path: "/jobs/:id", crumb: (p) => ({ section: "Workspace", page: "Jobs & matching", pageTo: "/jobs", record: { kind: "job", id: p.id! } }) },
  { path: "/jobs/:id/match", crumb: (p) => ({ section: "Workspace", page: "Jobs & matching", pageTo: "/jobs", record: { kind: "job", id: p.id! } }) },
  { path: "/processing", crumb: () => ({ section: "Workspace", page: "Processing center" }) },
  { path: "/search", crumb: () => ({ section: "Workspace", page: "Search results" }) },
  { path: "/notifications", crumb: () => ({ section: "Account", page: "Notifications" }) },
  { path: "/exports/:id", crumb: () => ({ section: "Account", page: "Export" }) },
  { path: "/email-settings/*", crumb: () => ({ section: "Account", page: "Email settings" }) },
  { path: "/reports/*", crumb: (_p, _s, role) => ({ section: role === "super_admin" ? "Platform" : "Workspace", page: "Scheduled reports" }) },
  {
    path: "/settings",
    crumb: (_p, search, role) => {
      const tab = settingsTab(role, search.get("tab"));  // the same tabs as the Settings page
      return tab === "account" ? { section: "Account", page: "My account" } : { section: "Settings", page: SETTINGS_TAB_LABEL[tab] };
    },
  },
];

export function crumbFor(pathname: string, search: string, role: Role | null | undefined): Crumb {
  const params = new URLSearchParams(search);
  for (const r of ROUTES) {
    const m = matchPath({ path: r.path, end: true }, pathname);
    if (m) return r.crumb(m.params, params, role);
  }
  return role === "super_admin" ? { section: "Platform", page: "Companies" } : { section: "Workspace", page: "Dashboard" };
}
