/* featureos:scheduled-reports-module@1.0.10 */
// Scheduled reports: the shapes the API answers with (backend/app/api/reports.py), the report model every output is
// drawn from (backend/app/reports/model.py, mirrored here field for field), the calls the screens make and their
// query keys. The server decides and checks everything; the screen only mirrors it. Contract: reports-contract.md.
import { api, ApiError } from "@/lib/api";

// ---------------------------------------------------------------- vocabulary (model.py)
export type Cadence = "daily" | "weekly" | "monthly";
export const CADENCES: Cadence[] = ["daily", "weekly", "monthly"];
export const CADENCE_WORD: Record<Cadence, string> = { daily: "Daily", weekly: "Weekly", monthly: "Monthly" };
export type Mode = "business" | "companies";
export const ROW_LIMITS = [5, 10, 25, 0] as const; // 0 = all
export type RowLimit = (typeof ROW_LIMITS)[number];
export type ExtraSheet = "by_job" | "by_company" | "by_person" | "login_history";
export type LoginDates = "report" | "last_30" | "custom";
export type LoginKinds = "successful" | "failed" | "both";
export type LoginColumn = "method";
export type Tone = "ok" | "warn" | "alert" | "grey" | "brand" | "slate";
export type Unit = "count" | "rate" | "duration" | "text";
export type RunKind = "scheduled" | "send_now" | "test" | "preview";
export type Verdict = "Needs attention" | "Watch" | "On track" | "Not counted";

export const LIMITS = {
  companies: 50,
  pickedPeople: 500,
  recipients: 50,
  note: 500,
  name: 120,
  subject: 150,
  loginCustomMaxDays: 366,
  loginRowCap: 20_000,
  loginPageRows: 2_000,
  attachBytes: 8 * 1024 * 1024,
  linkWindowDays: 30,
} as const;

// ---------------------------------------------------------------- the definition (the builder's form)
export interface CompanyChoice {
  id: number;
  /** "all" stays live; a list is an exact, fixed set of user ids. */
  people: "all" | number[];
}

export interface LoginFilter {
  dates: LoginDates;
  date_from: string | null; // ISO date, custom only
  date_to: string | null; // ISO date, inclusive
  kinds: LoginKinds;
  columns: LoginColumn[];
}

export interface Recipient {
  address: string;
  name: string | null;
  user_id: number | null;
}

export interface ScheduleDef {
  cadence: Cadence;
  /** ISO 1 = Monday … 7 = Sunday. Daily: the days it goes out; weekly: exactly one. */
  weekdays: number[];
  /** Monthly: 1-31 (29-31: the last day of a shorter month). */
  month_day: number;
  /** "HH:MM", 15-minute steps, 24-hour. */
  time: string;
  zone: string;
}

export interface Formats {
  pdf: boolean;
  xlsx: boolean;
  attach: boolean;
}

export interface ReportDefinition {
  version: number;
  name: string;
  subject: string;
  note: string;
  mode: Mode;
  companies: CompanyChoice[];
  parts: string[];
  row_limit: number;
  sheets: ExtraSheet[];
  login: LoginFilter;
  recipients: Recipient[];
  schedule: ScheduleDef;
  formats: Formats;
  compare: boolean;
  skip_empty: boolean;
  start: string;
}

export function emptyDefinition(zone: string): ReportDefinition {
  return {
    version: 1,
    name: "",
    subject: "",
    note: "",
    mode: "business",
    companies: [],
    parts: [],
    row_limit: 10,
    sheets: [],
    login: { dates: "report", date_from: null, date_to: null, kinds: "successful", columns: [] },
    recipients: [],
    schedule: { cadence: "weekly", weekdays: [1], month_day: 1, time: "09:00", zone },
    formats: { pdf: true, xlsx: false, attach: true },
    compare: true,
    skip_empty: true,
    start: "custom",
  };
}

// ---------------------------------------------------------------- the report model (model.py ReportModel)
export interface Explain {
  counts: string;
  formula: string | null;
  why: string | null;
  source: string;
}

export interface Figure {
  key: string;
  label: string;
  value: number | null;
  display: string;
  unit: Unit;
  previous: number | null;
  previous_display: string | null;
  delta_display: string | null;
  tone: Tone | null;
  explain: Explain;
}

export interface Code {
  code: string;
  meaning: string;
}

export interface Column {
  key: string;
  label: string;
  kind: "text" | "count" | "rate" | "duration" | "date" | "datetime";
  note: string;
}

export type Cell = string | number | null;

export interface Table {
  key: string;
  title: string;
  columns: Column[];
  rows: Cell[][];
  display: string[][];
  total_rows: number;
  note: string | null;
  codes: Code[];
}

export interface About {
  what: string;
  source: string;
  one_row: string;
  measured: string;
}

export interface StandingPart {
  label: string;
  count: number;
  tone: Tone;
}

export interface Standing {
  label: string;
  parts: StandingPart[];
}

export interface FunnelStep {
  label: string;
  count: number;
}

export interface Section {
  key: string;
  label: string;
  group: string;
  line: string;
  summary: string;
  about: About;
  figures: Figure[];
  standing: Standing | null;
  funnel: FunnelStep[] | null;
  table: Table | null;
  empty: boolean;
  empty_line: string | null;
  notes: string[];
}

export interface LoginGroup {
  person: string;
  company: string;
  role: string;
  status: string;
  rows: Cell[][];
  per_product: Cell[][];
  total: number;
}

export interface LoginHistory {
  date_from: string;
  date_to: string;
  dates_label: string;
  kinds_label: string;
  columns: Column[];
  groups: LoginGroup[];
  total_rows: number;
  capped: boolean;
  summary: Cell[][];
  note: string | null;
}

export interface Sheet {
  key: string;
  title: string;
  about: About;
  table: Table | null;
  login: LoginHistory | null;
}

export interface BoardTile {
  slot: number;
  label: string;
  display: string;
  value: number | null;
  line1: string;
  line2: string;
  line2_warning: boolean;
  tone: Tone;
  explain: Explain;
}

export interface BoardChart {
  slot: number;
  kind: string;
  title: string;
  subtitle: string;
  data: Record<string, unknown>;
}

export interface KeyPoint {
  mark: "dot" | "up" | "square";
  tone: Tone;
  text: string;
}

export interface OversightRow {
  check: string;
  value: string;
  rate: number | null;
  result: Verdict;
}

export interface Board {
  mode: "track" | "company";
  title: string;
  badge: Verdict | null;
  subtitle: string;
  tiles: BoardTile[];
  charts: BoardChart[];
  at_a_glance: string[][];
  key_points: KeyPoint[];
  chase_first: Cell[][];
  oversight: OversightRow[];
  oversight_worst: Verdict | null;
  measure_tables: Table[];
  breakdown: Table | null;
  about: string[][];
  notes: string[][];
}

export interface Period {
  start: string;
  end: string;
  label: string;
  zone: string;
  zone_label: string;
}

export interface CoveredCompany {
  id: number;
  name: string;
  people: "all" | number;
}

export interface Covers {
  line: string;
  companies: CoveredCompany[];
  left_out: string[];
}

export interface ReportModel {
  schema_version: number;
  product: string;
  scope_word: string;
  kind: RunKind;
  workspace: string;
  report_name: string;
  cadence: Cadence;
  cadence_word: string;
  mode: Mode;
  period: Period;
  previous: Period | null;
  made_at: string;
  made_at_display: string;
  owner_name: string;
  covers: Covers;
  note: string;
  sections: Section[];
  sheets: Sheet[];
  board: Board;
  formats: Formats;
  empty: boolean;
  excluded: string[];
  notes: string[];
  single_company: string | null;
}

// ---------------------------------------------------------------- API shapes (api/reports.py)
export interface PartOption {
  key: string;
  label: string;
  group: string;
  line: string;
  company_line: string;
  source: string;
  one_row: string;
  measured: string;
  /** The role cannot tick it: shown read-only with the reason (parts 5, 51). */
  locked: boolean;
  locked_reason: string | null;
  per_person: boolean;
}

export interface SheetOption {
  key: ExtraSheet;
  label: string;
  line: string;
  company_only: boolean;
  /** Tagged "names": staff names (never e-mail addresses). */
  personal: boolean;
}

export interface StartOption {
  key: string;
  label: string;
  line: string;
  definition: ReportDefinition;
}

export interface ReportOptions {
  role: "super_admin" | "developer";
  scope_word: string;
  product: string;
  products: string[];
  zone: string;
  zone_label: string;
  groups: { label: string; parts: PartOption[] }[];
  sheets: SheetOption[];
  starts: StartOption[];
  /** The super admin chooses any companies; a developer has its own company only. */
  own_company: { id: number; name: string } | null;
  mail: { configured: boolean; tested: boolean; note: string | null };
  excluded: string[];
  login_columns: { key: LoginColumn; label: string; line: string }[];
  /** What the data does not hold, said once under the login filter (part 177). */
  login_not_kept: string;
}

export interface CompanyPick {
  id: number;
  name: string;
  slug: string;
  people: number;
  active: boolean;
  products: string[];
}

export interface PersonPick {
  id: number;
  name: string;
  role: string;
  status: "active" | "switched_off";
  joined: string;
  left_at: string | null;
}

export interface RecipientPick {
  user_id: number;
  name: string;
  address: string;
}

export type ReportState = "on" | "off" | "stopped";
export type RunStatus = "building" | "sending" | "sent" | "partly_sent" | "failed" | "skipped";
export type DeliveryStatus = "pending" | "sent" | "failed" | "skipped";

export interface ReportRow {
  id: number;
  name: string;
  enabled: boolean;
  state: ReportState;
  stopped_reason: string | null;
  cadence: Cadence;
  schedule_words: string;
  next_run_at: string | null;
  next_run_display: string | null;
  last_run_at: string | null;
  last_status: "sent" | "partly_sent" | "failed" | "skipped" | null;
  /** "2 parts, by job · PDF + Excel attached · by you" (part 56), from the server's one function. */
  summary_line: string;
  recipients: number;
  owner_name: string;
  mine: boolean;
  company: { id: number; name: string } | null;
  updated_at: string;
}

export interface ReportList {
  items: ReportRow[];
  counts: { all: number; on: number; off: number; stopped: number };
}

export interface NextRun {
  at: string;
  display: string;
}

export interface ReportDetail {
  id: number;
  enabled: boolean;
  state: ReportState;
  stopped_reason: string | null;
  owner_name: string;
  definition: ReportDefinition;
  next_runs: NextRun[];
  summary_line: string;
  created_at: string;
  updated_at: string;
}

export interface PreviewOut {
  subject: string;
  /** "People will see" (part 64), with the reasons for anything added to the typed text. */
  people_will_see: string;
  subject_notes: string[];
  summary_line: string;
  next_runs: NextRun[];
  period_label: string;
  email_html: string;
  email_text: string;
  /** The workbook drawn as pages (the same HTML the public page uses), for the Excel tab. */
  workbook_html: string;
  model: ReportModel;
  attach_ok: boolean;
  warnings: string[];
  /** Field errors that would stop a save, keyed as in ApiFieldErrors; the preview still renders. */
  errors: Record<string, string>;
}

export interface LoginSize {
  rows: number;
  people: number;
  capped: boolean;
  message: string;
}

export interface RunCounts {
  sent: number;
  failed: number;
  skipped: number;
  stopped: number;
  total: number;
}

export interface RunRow {
  id: number;
  report_id: number | null;
  report_name: string;
  kind: Exclude<RunKind, "preview">;
  status: RunStatus;
  reason: string | null;
  period_label: string | null;
  subject: string | null;
  created_at: string;
  finished_at: string | null;
  recipients: RunCounts;
  files: { pdf: boolean; xlsx: boolean };
  attached: boolean;
  files_kept: boolean;
}

export interface RunDetail extends RunRow {
  covers: string | null;
  deliveries: { address: string; status: DeliveryStatus; error: string | null; server_name: string | null; sent_at: string | null; stopped_at: string | null }[];
}

export interface TestOut {
  run_id: number;
  to: string;
  status: RunStatus;
}

/** Error answers: { detail, code, fields? } — fields keyed "name", "recipients.2", "schedule.time", "parts"… */
export type ApiFieldErrors = Record<string, string>;
export type ReportErrorCode =
  | "VALIDATION" | "UNAVAILABLE_PARTS" | "NAME_TAKEN" | "STALE" | "NOT_FOUND" | "FORBIDDEN" | "VIEW_READ_ONLY"
  | "RATE_LIMITED" | "NO_MAIL_SERVER" | "SEND_FAILED" | "OWNER_GONE" | "BUILD_FAILED";

/** Which builder step a field error belongs to (parts 53, 167). */
export function stepOfField(field: string): 1 | 2 | 3 | 4 {
  if (/^(parts|companies|people|sheets|login|row_limit|mode)/.test(field)) return 1;
  if (field.startsWith("recipients")) return 2;
  if (field.startsWith("schedule")) return 3;
  return 4;
}

// ---------------------------------------------------------------- calls
const enc = encodeURIComponent;

export const reportsApi = {
  options: () => api.get<ReportOptions>("/reports/options"),
  companies: (q = "", limit = 50) => api.get<{ items: CompanyPick[]; total: number }>(`/reports/companies?q=${enc(q)}&limit=${limit}`),
  people: (companyId: number, q = "", left = false) =>
    api.get<{ items: PersonPick[]; total: number }>(`/reports/companies/${companyId}/people?q=${enc(q)}&left=${left}`),
  recipients: (q = "") => api.get<{ items: RecipientPick[] }>(`/reports/recipients?q=${enc(q)}`),
  list: (q = "", state: "all" | ReportState = "all") => api.get<ReportList>(`/reports?q=${enc(q)}&state=${state}`),
  get: (id: number) => api.get<ReportDetail>(`/reports/${id}`),
  create: (definition: ReportDefinition, enabled = true) => api.post<ReportDetail>("/reports", { definition, enabled }),
  update: (id: number, definition: ReportDefinition, updated_at: string, enabled?: boolean) =>
    api.put<ReportDetail>(`/reports/${id}`, { definition, updated_at, ...(enabled === undefined ? {} : { enabled }) }),
  remove: (id: number) => api.del<void>(`/reports/${id}`),
  duplicate: (id: number) => api.post<ReportDetail>(`/reports/${id}/duplicate`),
  setEnabled: (id: number, enabled: boolean) => api.post<ReportRow>(`/reports/${id}/enabled`, { enabled }),
  sendNow: (id: number) => api.post<{ run_id: number }>(`/reports/${id}/send-now`),
  test: (definition: ReportDefinition) => api.post<TestOut>("/reports/test", { definition }),
  preview: (definition: ReportDefinition) => api.post<PreviewOut>("/reports/preview", { definition }),
  loginSize: (definition: ReportDefinition) => api.post<LoginSize>("/reports/login-size", { definition }),
  runs: (reportId: number | null = null, limit = 25, offset = 0) =>
    api.get<{ items: RunRow[]; total: number }>(`/reports/runs?limit=${limit}&offset=${offset}${reportId ? `&report_id=${reportId}` : ""}`),
  run: (id: number) => api.get<RunDetail>(`/reports/runs/${id}`),
};

/** Files are fetched as blobs (the preview's PDF, a sent run's files) — the API client speaks JSON only. */
export async function fetchReportFile(url: string, body?: unknown): Promise<Blob> {
  const res = await fetch(`/api${url}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-Requested-With": "XMLHttpRequest", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
  if (!res.ok) throw new Error(`Request failed (${res.status})`);
  return res.blob();
}

export const previewPdfUrl = "/reports/preview/pdf";
export const runFileUrl = (runId: number, kind: "pdf" | "xlsx") => `/reports/runs/${runId}/files/${kind}`;

export const reportKeys = {
  all: ["reports"] as const,
  options: () => ["reports", "options"] as const,
  list: (q: string, state: string) => ["reports", "list", q, state] as const,
  detail: (id: number) => ["reports", "detail", id] as const,
  companies: (q: string) => ["reports", "companies", q] as const,
  people: (companyId: number, q: string, left: boolean) => ["reports", "people", companyId, q, left] as const,
  recipients: (q: string) => ["reports", "recipients", q] as const,
  runs: (reportId: number | null, offset: number) => ["reports", "runs", reportId, offset] as const,
  run: (id: number) => ["reports", "run", id] as const,
};

// ---------------------------------------------------------------- addresses (deep links, part 46)
export type ReportsTab = "list" | "sent";
export const REPORTS_PATH = "/reports";
export const reportsHref = {
  list: () => "/reports",
  newReport: (start?: string) => (start ? `/reports/new?start=${enc(start)}` : "/reports/new"),
  edit: (id: number) => `/reports/${id}`,
  sent: () => "/reports/sent",
  sentRun: (runId: number) => `/reports/sent/${runId}`,
};

/** What a /reports address shows. "/reports/new" is matched before "/reports/:id" (part 43). */
export type ReportsView =
  | { view: "list" }
  | { view: "sent"; runId: number | null }
  | { view: "new" }
  | { view: "edit"; id: number }
  | { view: "unknown" };

export function reportsViewOf(pathname: string): ReportsView {
  const rest = pathname.replace(/\/+$/, "").replace(/^\/reports/, "");
  if (rest === "") return { view: "list" };
  if (rest === "/new") return { view: "new" };
  if (rest === "/sent") return { view: "sent", runId: null };
  let m = /^\/sent\/(\d+)$/.exec(rest);
  if (m) return { view: "sent", runId: Number(m[1]) };
  m = /^\/(\d+)$/.exec(rest);
  if (m) return { view: "edit", id: Number(m[1]) };
  return { view: "unknown" };
}

// ---------------------------------------------------------------- files, with their names and the server's words (B4)
/** The file name the server gave (Content-Disposition), or the fallback. */
export function fileNameOf(disposition: string | null, fallback: string): string {
  if (!disposition) return fallback;
  const star = /filename\*\s*=\s*(?:UTF-8'')?([^;]+)/i.exec(disposition);
  if (star) {
    try {
      return decodeURIComponent(star[1]!.trim().replace(/^"|"$/g, ""));
    } catch {
      /* fall through to the plain name */
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(disposition);
  return plain ? plain[1]!.trim() : fallback;
}

/**
 * A file from the API with its name. A refusal or failure throws ApiError with the server's own sentence and code,
 * so the preview can tell "PDF is off" (a refusal) from "could not draw the PDF" (a failure).
 */
export async function fetchReportBlob(url: string, body?: unknown): Promise<{ blob: Blob; name: string }> {
  const res = await fetch(`/api${url}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-Requested-With": "XMLHttpRequest", ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
  if (!res.ok) {
    let data: unknown = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    const detail = data && typeof data === "object" && "detail" in data && typeof (data as { detail: unknown }).detail === "string"
      ? (data as { detail: string }).detail : `Request failed (${res.status})`;
    const code = data && typeof data === "object" && "code" in data && typeof (data as { code: unknown }).code === "string" ? (data as { code: string }).code : undefined;
    throw new ApiError(res.status, detail, code, data);
  }
  const blob = await res.blob();
  return { blob, name: fileNameOf(res.headers.get("Content-Disposition"), url.split("/").pop() || "report") };
}

/** Saves a blob through a temporary link; the object URL is revoked straight after (part 66). */
export function saveBlob(blob: Blob, name: string): void {
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(href), 0);
}
