/* featureos:mail-summary@1.0.0 */
// Email settings: the shapes the API answers with (backend/app/api/email_settings.py) and the calls the screens make.
// The server decides and checks everything; the screen only mirrors it.
import { api } from "@/lib/api";

export type Delivery = "IMMEDIATE" | "CONSOLIDATED" | "DISABLED";
export type Frequency = "HOURLY" | "EVERY_N_HOURS" | "DAILY" | "WEEKLY";
export type DeliveryType = "IMMEDIATE" | "CONSOLIDATED";
/** SENDING is answered as PENDING. */
export type DeliveryStatus = "PENDING" | "SENT" | "RETRYING" | "FAILED" | "SKIPPED";

export const EVERY_HOURS = [2, 3, 4, 6, 8, 12] as const;
export const MINUTES = [0, 15, 30, 45] as const;
export const MAX_ATTEMPTS = 4;

/** One kind's schedule. Kept when the kind is not on Summary, so switching back restores it. */
export interface ScheduleValue {
  frequency: Frequency;
  everyHours: number;
  /** "HH:MM", minutes 00/15/30/45, 24-hour. */
  timeOfDay: string;
  /** 1 = Monday … 7 = Sunday, sorted, no repeats. */
  weekdays: number[];
  sendWhenEmpty: boolean;
}

/** Daily at 6:00 PM: what a kind gets the first time it is set to Summary. */
export const DEFAULT_SCHEDULE: ScheduleValue = { frequency: "DAILY", everyHours: 4, timeOfDay: "18:00", weekdays: [1, 2, 3, 4, 5], sendWhenEmpty: false };

export interface KindChoice extends ScheduleValue {
  key: string;
  delivery: Delivery;
}

export interface EmailKind extends KindChoice {
  name: string;
  description: string;
  group: string;
  /** The choices this kind allows (normally all three). */
  allowed: Delivery[];
  /** What "Use recommended settings" sets. */
  recommended: Delivery;
  /** Turned off for everyone by an admin: read-only. */
  offForEveryone: boolean;
  /** Where the current value comes from: the person's own row, the default, or the shipped mode. */
  source: "own" | "default" | "mode";
  /** The next three summaries (ISO, UTC) when on Summary, in the stored zone; [] otherwise. */
  nextRuns: string[];
}

export interface ImportantKind {
  key: string;
  name: string;
  description: string;
}

export interface EmailSettings {
  product: string;
  /** The signed-in person's address: tests go here only. */
  email: string;
  isTopAdmin: boolean;
  /** The stored zone; null until the person first saves (the screen then starts from the browser's zone). */
  timeZone: string | null;
  hasOwnSettings: boolean;
  kinds: EmailKind[];
  important: ImportantKind[];
}

/** Default for everyone (top admin): every kind with a choice, its own zone, and how many people use it now. */
export interface DefaultSettings {
  product: string;
  timeZone: string | null;
  peopleOnDefault: number;
  kinds: EmailKind[];
}

export interface SettingsSave {
  timeZone: string;
  kinds: KindChoice[];
}

export interface SentEmail {
  id: number;
  kindKey: string;
  kindName: string;
  type: DeliveryType;
  subject: string;
  periodStart: string | null;
  periodEnd: string | null;
  timeZone: string | null;
  eventCount: number;
  uniqueCount: number;
  /** "people", "pages": shown as "from 87 people" when different from the count. */
  uniqueLabel: string;
  status: DeliveryStatus;
  attempts: number;
  maxAttempts: number;
  scheduledFor: string | null;
  sentAt: string | null;
  createdAt: string;
  to: string;
  /** Who it went to; shown with "Sent to everyone". Null when the account was deleted. */
  person: { id: number; name: string } | null;
}

export interface SentEventRow {
  id: number;
  occurredAt: string;
  /** Column key → the value as shown in the email. */
  values: Record<string, string>;
  /** The record's page in Candihub; null when it has none or the record was deleted. */
  linkPath: string | null;
}

export interface SentEmailDetail extends SentEmail {
  lastError: string | null;
  skipReason: string | null;
  nextAttemptAt: string | null;
  columns: { label: string; key: string }[];
  events: { items: SentEventRow[]; total: number; page: number; pageSize: number };
}

export interface SentPage {
  items: SentEmail[];
  total: number;
  page: number;
  pageSize: number;
}

export interface SentFilters {
  q?: string;
  type?: DeliveryType | "";
  status?: DeliveryStatus | "";
  /** "all" for the top admin only ("Sent to everyone"). */
  person?: "me" | "all";
  page?: number;
}

export interface Preview {
  subject: string;
  /** The whole email as HTML; shown in a sandboxed frame without scripts. */
  html: string;
  to: string;
  /** True when the person had no events in the last 24 hours, so the rows are marked "Example". */
  example: boolean;
}

export interface TestRequest extends ScheduleValue {
  timeZone: string;
}

/** Field errors from a 422: "timeZone", "kinds.0.weekdays" … */
export type FieldErrors = Record<string, string>;

export const EMAIL_KEYS = {
  settings: ["email-settings"] as const,
  defaults: ["email-settings", "default"] as const,
  recommended: (scope: "me" | "default") => ["email-settings", "recommended", scope] as const,
  sent: (f: SentFilters) => ["email-settings", "sent", f] as const,
  sentOne: (id: number, page: number) => ["email-settings", "sent", "one", id, page] as const,
  preview: (key: string, body: TestRequest) => ["email-settings", "preview", key, body] as const,
};

function query(params: Record<string, string | number | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const emailSettingsApi = {
  get: () => api.get<EmailSettings>("/email-settings"),
  save: (body: SettingsSave) => api.put<EmailSettings>("/email-settings", body),
  recommended: (scope: "me" | "default" = "me") =>
    api.get<{ kinds: KindChoice[] }>(`/email-settings/recommended${scope === "default" ? "?scope=default" : ""}`),
  getDefault: () => api.get<DefaultSettings>("/email-settings/default"),
  saveDefault: (body: SettingsSave) => api.put<DefaultSettings>("/email-settings/default", body),
  preview: (key: string, body: TestRequest) =>
    api.get<Preview>(`/email-settings/kinds/${encodeURIComponent(key)}/preview${query({
      frequency: body.frequency, everyHours: body.everyHours, timeOfDay: body.timeOfDay,
      weekdays: body.weekdays.join(","), sendWhenEmpty: String(body.sendWhenEmpty), timeZone: body.timeZone,
    })}`),
  test: (key: string, body: TestRequest) => api.post<{ to: string }>(`/email-settings/kinds/${encodeURIComponent(key)}/test`, body),
  sent: (f: SentFilters) =>
    api.get<SentPage>(`/email-settings/sent${query({ q: f.q?.trim(), type: f.type, status: f.status, person: f.person, page: f.page })}`),
  sentOne: (id: number, page = 1) => api.get<SentEmailDetail>(`/email-settings/sent/${id}${query({ page })}`),
  retry: (id: number) => api.post<SentEmail>(`/email-settings/sent/${id}/retry`),
};
