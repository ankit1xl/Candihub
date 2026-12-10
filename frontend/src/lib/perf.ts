/* featureos:page-performance@1.2.0 */
/** Page performance console: types, formatting, validation and the scope held in the address. */
import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";

export type Level = "healthy" | "warning" | "slow" | "critical";
export type Status = Level | "none";
export type Metric = "pageLoad" | "ttfb" | "lcp" | "api" | "db" | "errorRate" | "degradation";
export type Thresholds = Record<Metric, Record<"warning" | "slow" | "critical", number>>;
export type Rules = {
  windowMinutes: number; consecutiveMinutes: number; warningMinutes: number; minLoads: number; resolveMinutes: number;
  cooldownMinutes: number; escalationMinutes: number; recoveryEmail: boolean;
};
export type CopyMode = "all" | "critical" | "escalation";
export type Recipients = { adminRecipients: string[]; copyAdmins: CopyMode; copySuperAdmins: boolean };
export type Settings = {
  thresholds: Thresholds; rules: Rules; recipients: Recipients;
  defaults: { thresholds: Thresholds; rules: Rules; recipients: Recipients };
  superAdmins: string[]; mailConfigured: boolean; pdfAvailable: boolean; retentionDays: number;
};

export const LEVELS = ["warning", "slow", "critical"] as const;
export const METRICS: Metric[] = ["pageLoad", "ttfb", "lcp", "api", "db", "errorRate", "degradation"];
export const SECONDS: Metric[] = ["pageLoad", "ttfb", "lcp", "api", "db"];
export const METRIC_LABEL: Record<Metric, string> = {
  pageLoad: "Page load time", ttfb: "Time to first byte (TTFB)", lcp: "Largest contentful paint (LCP)",
  api: "API response time", db: "Database query time", errorRate: "Loads with a failed request", degradation: "Slower than usual",
};
export const RULE_KEYS = ["windowMinutes", "consecutiveMinutes", "warningMinutes", "minLoads", "resolveMinutes",
  "cooldownMinutes", "escalationMinutes"] as const;
export type RuleKey = (typeof RULE_KEYS)[number];
export const RULE_LABEL: Record<RuleKey, string> = {
  windowMinutes: "Evaluation window", consecutiveMinutes: "Consecutive minutes over Critical / Slow",
  warningMinutes: "Consecutive minutes over Warning", minLoads: "Minimum page loads", resolveMinutes: "Resolve after",
  cooldownMinutes: "Notification cooldown", escalationMinutes: "Escalation after",
};

export const PERIODS = [
  { value: "today", label: "Today" }, { value: "24h", label: "Last 24 hours" }, { value: "7d", label: "Last 7 days" },
  { value: "30d", label: "Last 30 days" }, { value: "90d", label: "Last 90 days" },
] as const;
export const COMPARES = [
  { value: "previous", label: "Previous period" }, { value: "yesterday", label: "Yesterday" },
  { value: "week", label: "Previous week" }, { value: "month", label: "Previous month" },
] as const;
export type Period = (typeof PERIODS)[number]["value"];
export type Compare = (typeof COMPARES)[number]["value"];

export const TABS = ["overview", "organizations", "pages", "page", "incidents", "alerts", "thresholds", "settings"] as const;
export type Tab = (typeof TABS)[number];

export const STATUS_LABEL: Record<Status, string> = { healthy: "Healthy", warning: "Warning", slow: "Slow", critical: "Critical", none: "Not opened" };
export const KIND_LABEL: Record<string, string> = {
  dashboard: "Dashboard", list: "List", detail: "Detail", report: "Report", form: "Form", settings: "Settings", other: "Other",
};
export const KINDS = Object.keys(KIND_LABEL);

/* ------------------------------------------------------------------ formatting (the same as the server's) */
export function fmtMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "—";
  const v = Math.max(0, ms);
  if (v < 1000) return `${Math.round(v)} ms`;
  const s = v / 1000;
  if (s < 60) return `${s.toFixed(1)} s`;
  const total = Math.round(s);
  if (total < 3600) return `${Math.floor(total / 60)} min ${total % 60} s`;
  return `${Math.floor(total / 3600)} h ${String(Math.floor((total % 3600) / 60)).padStart(2, "0")} min`;
}

export function fmtPct(p: number | null | undefined): string {
  if (p === null || p === undefined || !Number.isFinite(p)) return "—";
  const v = Math.round(p * 10) / 10;
  return `${v} %`;
}

/** A limit typed in seconds, as the screen shows it: 2 → "2 s", 0.8 → "800 ms". */
export function fmtLimit(seconds: number): string {
  return seconds < 1 ? `${Math.round(seconds * 1000)} ms` : `${Number(seconds.toFixed(3))} s`;
}

export const fmtInt = (n: number | null | undefined) => (n === null || n === undefined ? "—" : Math.round(n).toLocaleString());
export const fmtKb = (kb: number | null | undefined) => (kb === null || kb === undefined ? "—" : kb < 10 ? `${kb.toFixed(1)} KB` : `${Math.round(kb).toLocaleString()} KB`);
export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** A limit in milliseconds (the screen types seconds; percentages stay as they are). */
export const limitMs = (th: Thresholds, metric: Metric, level: "warning" | "slow" | "critical") =>
  SECONDS.includes(metric) ? th[metric][level] * 1000 : th[metric][level];

export function levelOf(value: number | null | undefined, th: Thresholds, metric: Metric): Level {
  if (value === null || value === undefined) return "healthy";
  for (const lv of ["critical", "slow", "warning"] as const) if (value > limitMs(th, metric, lv)) return lv;
  return "healthy";
}

/** "2 h 05 min ago", "just now" */
export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "never";
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function duration(seconds: number): string {
  return seconds < 60 ? `${seconds} s` : fmtMs(seconds * 1000).replace(/ 0 s$/, "");
}

/* ------------------------------------------------------------------ "How to resolve" */
export type Resolve = {
  kind: "ok" | "failing" | "spread" | "db" | "api" | "network" | "render" | "lcp" | "ttfb" | "slow" | "unknown";
  text: string; why: string; link: "api" | "db" | null; problem: string | null; action: string | null;
  restartAt?: string | null; noReply?: boolean;
};

/** A row's resolution, or a stand-in when this server did not work one out (never counted as a problem). */
export function resolveOf(row: { resolve?: Resolve | null; loads?: number }): Resolve | null {
  if (!row.loads) return null;
  return row.resolve ?? { kind: "unknown", text: "Not worked out on this server", why: "", link: null, problem: null, action: null };
}
export const needsWork = (r: Resolve | null) => !!r && r.kind !== "ok" && r.kind !== "unknown";

export const GROUP_TITLE: Record<string, string> = {
  failing: "Requests are failing", spread: "Slow only on some opens", db: "Slow because of the database",
  api: "Slow in the API", network: "Big replies or a slow network path", render: "Slow to draw",
  lcp: "Main content appears late", ttfb: "Slow first byte", slow: "Slower than its limit, no single cause",
};
export const GROUP_ORDER = Object.keys(GROUP_TITLE);

/* ------------------------------------------------------------------ validation (the server checks again) */
/** "over 2 seconds", "over 0.8 s = 800 ms", "over 5 of 100 opens", "1.5× as slow as usual" */
export function readAs(metric: Metric, raw: string): string {
  const v = Number(raw);
  if (!raw.trim() || !Number.isFinite(v) || v <= 0) return "—";
  if (SECONDS.includes(metric)) return v < 1 ? `over ${v} s = ${Math.round(v * 1000)} ms` : `over ${v} ${v === 1 ? "second" : "seconds"}`;
  if (metric === "errorRate") return `over ${v} of 100 opens`;
  return `${Number((1 + v / 100).toFixed(2))}× as slow as usual`;
}

export function thresholdProblem(th: Record<Metric, Record<string, string>>): string | null {
  for (const m of METRICS) {
    const vals: number[] = [];
    for (const lv of LEVELS) {
      const raw = (th[m]?.[lv] ?? "").trim();
      if (!raw || raw.length > 8 || !/^\d*\.?\d+$/.test(raw) || !(Number(raw) > 0)) {
        return `${METRIC_LABEL[m]}: ${lv[0].toUpperCase() + lv.slice(1)} must be a positive number of at most 8 characters.`;
      }
      vals.push(Number(raw));
    }
    if (!(vals[0] <= vals[1] && vals[1] <= vals[2])) return `${METRIC_LABEL[m]}: Warning ≤ Slow ≤ Critical.`;
  }
  return null;
}

export function ruleProblem(rules: Record<RuleKey, string>): string | null {
  for (const k of RULE_KEYS) {
    const raw = (rules[k] ?? "").trim();
    if (!/^\d{1,5}$/.test(raw) || Number(raw) < 1 || Number(raw) > 10080) return `${RULE_LABEL[k]} must be a whole number of at least 1.`;
  }
  return null;
}

export const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
export const emailOk = (e: string) => e.length <= 120 && EMAIL.test(e);

/** Split typed or pasted text into addresses: commas, semicolons, spaces and new lines separate them. */
export function splitEmails(text: string): string[] {
  return text.split(/[\s,;]+/).map((s) => s.trim().replace(/^<|>$/g, "")).filter(Boolean);
}

/** Add addresses to a list: lower-cased, duplicates dropped, order kept. */
export function addEmails(list: string[], incoming: string[]): string[] {
  const out = [...list];
  for (const raw of incoming) {
    const e = raw.toLowerCase();
    if (!out.includes(e)) out.push(e);
  }
  return out;
}

/** Who receives an alert of each kind, from the recipient choices (as the server works it out). */
export function receivers(r: Recipients, superAdmins: string[], kind: "warning" | "slow" | "critical" | "escalation" | "recovery-critical" | "recovery"): string[] {
  const admins = r.copyAdmins === "all" || (r.copyAdmins === "critical" && ["critical", "escalation", "recovery-critical"].includes(kind))
    || (r.copyAdmins === "escalation" && kind === "escalation");
  const out = [...(admins ? r.adminRecipients : []), ...(r.copySuperAdmins ? superAdmins : [])];
  return out.filter((e, i) => out.indexOf(e) === i);
}

/* ------------------------------------------------------------------ the scope in the address */
export type Scope = { organization: string; period: Period; compare: Compare; tz: string };

export const browserZone = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
};

const oneOf = <T extends string>(v: string | null, all: readonly { value: T }[], fallback: T): T =>
  (all.find((x) => x.value === v)?.value ?? fallback);

export function useScope() {
  const [params, setParams] = useSearchParams();
  const scope: Scope = useMemo(() => ({
    organization: /^\d{1,18}$/.test(params.get("organization") ?? "") ? params.get("organization")! : "all",
    period: oneOf(params.get("period"), PERIODS, "today"),
    compare: oneOf(params.get("compare"), COMPARES, "previous"),
    tz: browserZone(),
  }), [params]);
  const tabParam = params.get("tab");
  const page = params.get("page");
  const tab: Tab = (TABS as readonly string[]).includes(tabParam ?? "") ? (tabParam as Tab) : "overview";
  const set = useCallback((changes: Record<string, string | null>, push = false) => setParams((p) => {
    const next = new URLSearchParams(p);
    for (const [k, v] of Object.entries(changes)) {
      const fallback = k === "organization" ? "all" : k === "period" ? "today" : k === "compare" ? "previous" : k === "tab" ? "overview" : "";
      if (v === null || v === "" || v === fallback) next.delete(k); else next.set(k, v);
    }
    return next;
  }, { replace: !push }), [setParams]);
  return { scope, tab, page, params, set };
}

/** The scope as query parameters of a request. */
export function scopeQuery(s: Scope, extra: Record<string, string | number | boolean | null | undefined> = {}): string {
  const p = new URLSearchParams({ organization: s.organization, period: s.period, compare: s.compare, tz: s.tz });
  for (const [k, v] of Object.entries(extra)) if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  return p.toString();
}

/* ------------------------------------------------------------------ response shapes */
export type PageRow = {
  route: string; name: string; kind: string; monitored: boolean; overrides: Partial<Thresholds>;
  loads: number; users: number; avg: number | null; p50: number | null; p75: number | null; p95: number | null; p99: number | null;
  total: number; ttfb: number | null; lcp: number | null; errors: number | null; failedLoads: number; lastAt: string | null;
  status: Status; trend: { at: string; p95: number }[]; limits: { warning: number; slow: number; critical: number };
  resolve?: Resolve | null;
};
export type ScopeOut = {
  organization: string; organizationName: string | null; period: Period; periodLabel: string; compare: Compare;
  compareLabel: string; tz: string; bucket: "hour" | "day"; start: string; end: string;
};
export type Point = { at: string; loads: number; avg: number; p95: number };
export type Chart = { points: Point[]; restarts: string[]; limits: { warning: number; slow: number; critical: number } };
export type Overview = {
  scope: ScopeOut;
  health: { measured: number; total: number; counts: Record<Level, number>; limits: Thresholds["pageLoad"] };
  users: number; openIncidents: number;
  newestIncident: { id: number; page: string; route: string; severity: Level; company: string | null; startedAt: string } | null;
  tiles: {
    loads: { value: number; prev: number; series: number[] }; avg: { value: number | null; prev: number | null };
    p95: { value: number | null; prev: number | null; status: Level }; p99: { value: number | null; prev: number | null };
  };
  chart: Chart;
  glance: { errorPct: number | null; failedLoads: number; loads: number; errorLimit: number; errorLevel: Level; pagesOpened: number; pagesTotal: number };
};
export type PagesOut = { scope: ScopeOut; items: PageRow[]; total: number; all: number; counts: Record<"all" | Level, number>; notOpened: number; attention: number };
export type OrgRow = {
  id: number; name: string; loads: number; users: number; avg: number; p95: number; p99: number; errors: number;
  slowest: { route: string; name: string; p95: number } | null; candidates: number; jobs: number; incidents: number;
  status: Level; trend: { at: string; p95: number }[];
};
export type OrgsOut = { items: OrgRow[]; total: number; counts: Record<"all" | Level, number>;
  tiles: { organizations: number; users: number; loads: number; attention: Record<"critical" | "slow" | "warning", number> } };
export type Figures = {
  loads: number; users: number; avg: number; p50: number; p75: number; p95: number; p99: number; total: number;
  ttfb: number | null; fcp: number | null; lcp: number | null; cls: number | null; inp: number | null; errors: number;
  failedLoads: number; fullLoads: number; lastAt: string | null;
};
export type Detail = {
  scope: ScopeOut; page: { route: string; name: string; kind: string; monitored: boolean; overrides: Partial<Thresholds> };
  status: Status; limits: Thresholds; figures: Figures | null; previous: Figures | null; resolve: Resolve | null; chart: Chart;
  parts: { db: number; api: number; network: number; render: number } | null;
  api: { endpoints: number; callsPerLoad: number | null; apiTimePerLoad: number | null; slowest: { m: string; p: string; avg: number } | null };
  commands: { commands: number; runs: number; over: number };
  who: { devices: { device: string; loads: number; p95: number }[]; browsers: { browser: string; loads: number }[];
    full: { loads: number; p95: number } | null; spa: { loads: number; p95: number } | null };
  others: { id: number; name: string; loads: number; users: number; avg: number; p95: number }[];
  history: ({ type: "incident"; id: number; at: string; severity: Level; status: string; company: string | null; p95: number; threshold: number }
    | { type: "alert"; id: number; at: string; kind: string; delivery: string; company: string | null; recipients: string[] })[];
  incident: { id: number; severity: Level; startedAt: string } | null;
};
export type ApiCall = {
  endpoint: string; m: string; p: string; calls: number; perLoad: number | null; avg: number; p95: number; fb: number | null;
  server: number | null; db: number | null; dbn: number | null; kb: number | null; errors: number; status: Level;
  split?: { db: number; api: number; network: number };
};
export type Command = { label: string; endpoint: string; m: string; p: string; avg: number; max: number; runs: number; share: number; status: Level };
export type IncidentStatus = "open" | "investigating" | "resolved" | "closed" | "false_positive";
export type Incident = {
  id: number; title: string; page: string; route: string; companyId: number; company: string | null; severity: Level;
  status: IncidentStatus; startedAt: string; resolvedAt: string | null; duration: number; p95: number; peak: number; threshold: number;
  affected: number; baseline: number | null; cause: string | null; assignees: string[]; notes: string | null;
  escalatedAt: string | null; lastEmailAt: string | null;
};
export const INCIDENT_STATUS_LABEL: Record<IncidentStatus, string> = {
  open: "Open", investigating: "Investigating", resolved: "Resolved", closed: "Closed", false_positive: "False positive",
};
export type Alert = {
  id: number; at: string; kind: string; delivery: "sent" | "failed" | "skipped" | "suppressed"; route: string | null; page: string | null;
  company: string | null; incidentId: number | null; recipients: string[]; subject: string; error: string | null;
};
export type PromptOut = {
  markdown: string; refined: boolean; refinedBy: string | null; filename: string;
  pages: { route: string; name: string; loads: number; status: Status }[];
  skipped: { route: string; name: string; reason: string }[];
};
export type OrgSetting = {
  id: number; name: string; region: string | null; isActive: boolean; owners: { name: string; email: string }[]; owner: string;
  ownerEmailed: boolean; monitored: boolean; overrides: Partial<Thresholds>; overrideCount: number;
};

export const PERF_KEY = ["page-performance"] as const;
