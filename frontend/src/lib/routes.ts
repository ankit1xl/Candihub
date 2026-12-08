/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import type { ComponentType } from "react";
import { matchPath } from "react-router-dom";
import { Activity, Bell, Briefcase, LayoutDashboard, Mail, Settings, Upload, UserRound, Users } from "lucide-react";
import type { Role } from "./types";

export interface NavItem {
  to: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  end?: boolean;
  role?: Role;
  /** One line of context in the search palette. */
  hint: string;
}

/** The sidebar menu. The palette offers the same pages, filtered by the same rule. */
export const NAV: NavItem[] = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard, hint: "Hiring at a glance" },
  { to: "/upload", label: "Upload CVs", icon: Upload, role: "recruiter", hint: "Add CVs to be read and scored" },
  { to: "/pipeline", label: "Pipeline", icon: Mail, hint: "CVs arriving from the HR inbox" },
  { to: "/candidates", label: "Candidates", icon: Users, hint: "Every candidate on file" },
  { to: "/jobs", label: "Jobs & matching", icon: Briefcase, hint: "Open jobs and their best candidates" },
  { to: "/processing", label: "Processing center", icon: Activity, hint: "CVs and jobs being read" },
  { to: "/settings", label: "Settings", icon: Settings, hint: "Platform settings and accounts" },
];

/** Pages reached from the header rather than the sidebar; offered in the palette too. */
export const EXTRA_PAGES: NavItem[] = [
  { to: "/settings?tab=account", label: "My account", icon: UserRound, hint: "Your name, email and password" },
  { to: "/notifications", label: "Notifications", icon: Bell, hint: "Everything the bell has told you" },
];

export function visibleNav(can: (r: Role) => boolean): NavItem[] {
  return NAV.filter((n) => !n.role || can(n.role));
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
  record?: { kind: "candidate" | "job"; id: string };
}

const SETTINGS_TABS: Record<string, string> = {
  platform: "Platform overview", scoring: "Scoring model", gmail: "Gmail", email: "Outgoing email", rejections: "Rejection e-mails",
  ai: "AI & processing",
  uploads: "Uploads", retention: "Data retention", users: "Users", audit: "Audit log", account: "My account",
};

/** Route patterns, in the order the router matches them, with the breadcrumb each one shows. */
const ROUTES: { path: string; crumb: (p: Record<string, string | undefined>, search: URLSearchParams, can: (r: Role) => boolean) => Crumb }[] = [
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
  {
    path: "/settings",
    crumb: (_p, search, can) => {
      // The same tabs as the Settings page: everything for the super admin, Rejection e-mails for recruiters.
      const requested = search.get("tab");
      const tab = can("super_admin") ? (requested && requested in SETTINGS_TABS ? requested : "platform")
        : can("recruiter") ? (requested === "account" ? "account" : "rejections") : "account";
      return tab === "account" ? { section: "Account", page: "My account" } : { section: "Settings", page: SETTINGS_TABS[tab] ?? "Settings" };
    },
  },
];

export function crumbFor(pathname: string, search: string, can: (r: Role) => boolean): Crumb {
  const params = new URLSearchParams(search);
  for (const r of ROUTES) {
    const m = matchPath({ path: r.path, end: true }, pathname);
    if (m) return r.crumb(m.params, params, can);
  }
  return { section: "Workspace", page: "Dashboard" };
}
