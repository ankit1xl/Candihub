/* featureos:multi-smtp@1.0.0 */
// Settings → Outgoing email: the types the API answers with, and the rules the screen applies before it asks. The
// server decides everything; these mirror its checks so errors show on the field, never stricter than the server.
import { api, ApiError } from "@/lib/api";

export type Encryption = "STARTTLS" | "SSL_TLS" | "NONE";
export type ServerStatus = "WORKING" | "FAILING" | "NOT_TESTED" | "INACTIVE";
export type FailureClass = "TRANSIENT" | "SERVER_FATAL" | "MESSAGE_FATAL";
export type FailedStep = "connect" | "encryption" | "sign_in";

export interface MailServer {
  id: number;
  name: string;
  priority: number;
  enabled: boolean;
  provider: string;
  host: string;
  port: number;
  encryption: Encryption;
  username: string | null;
  fromName: string;
  fromEmail: string;
  hasPassword: boolean;
  passwordUnreadable: boolean;
  status: ServerStatus | string;
  /** Place in the sending order (1 = Primary); null when inactive. */
  position: number | null;
  lastSuccessAt: string | null;
  lastFailureAt: string | null;
  lastError: string | null;
  consecutiveFailures: number;
  createdAt: string;
  updatedAt: string;
}

export interface Region { value: string; label: string; host: string }
export interface Provider {
  id: string;
  label: string;
  host: string | null;
  port: number | null;
  encryption: Encryption | null;
  usernameHint: string;
  notice: string | null;
  regions?: Region[];
  /** Other hosts that belong to this provider. */
  hosts?: string[];
  /** For a provider with a host per region (Amazon SES). */
  hostPattern?: string;
  tile: { color: string; initials: string };
}

export interface Failure { reason: string; classification: FailureClass; failedStep: FailedStep }
export interface CheckResult extends Partial<Failure> { ok: boolean; checkedAt: string; server: MailServer }
export interface TestResult extends Partial<Failure> {
  ok: boolean;
  sentAt: string;
  subject: string;
  to: string;
  server: { name: string; host: string; port: number };
}

export type Outcome = "OK" | "TIMEOUT" | "UNAVAILABLE_421" | "AUTH_535" | "TLS" | "RECIPIENT_550";
export interface SimAttempt {
  serverId: number;
  name: string;
  host: string;
  port: number;
  provider: string;
  position: number;
  outcome: Outcome;
  classification: FailureClass | null;
  reason: string | null;
  next: "DELIVERED" | "NEXT" | "STOP";
  nextName: string | null;
  why: string | null;
}
export interface SimResult {
  result: "DELIVERED" | "REJECTED" | "ALL_FAILED" | "NO_SERVERS";
  deliveredBy: number | null;
  attempts: SimAttempt[];
  skipped: { serverId: number; name: string }[];
  verdict: { title: string; body: string };
}

export type EventType = "CONNECTION_CHECK" | "TEST_EMAIL" | "FAILOVER" | "DELIVERED" | "DELIVERY_FAILED" | "SIMULATION" | "SETTINGS";
export type EventFilter = "all" | "tests_ok" | "tests_failed" | "failover" | "simulations";
export interface MailEvent {
  id: number;
  type: EventType | string;
  ok: boolean | null;
  serverId: number | null;
  serverName: string;
  classification: FailureClass | null;
  position: number | null;
  detail: string;
  recipient: string | null;
  createdAt: string;
}
export interface EventsPage { items: MailEvent[]; nextCursor: number | null; counts?: Record<EventFilter, number> }

export const BASE = "/settings/email";
export const KEYS = {
  servers: ["mail-servers"] as const,
  providers: ["mail-providers"] as const,
  capabilities: ["mail-capabilities"] as const,
  events: ["mail-events"] as const,
};

/* ---------------------------------------------------------------- words */
export const STATUS_LABEL: Record<ServerStatus, string> = {
  WORKING: "Working", FAILING: "Failing", NOT_TESTED: "Not tested", INACTIVE: "Inactive",
};
export const statusLabel = (s: string) => STATUS_LABEL[s as ServerStatus] ?? s;
export const statusTone = (s: string): "success" | "danger" | "neutral" | "warning" =>
  s === "WORKING" ? "success" : s === "FAILING" ? "danger" : "neutral";

export function ordinal(n: number): string {
  const tens = n % 100;
  const suffix = tens >= 11 && tens <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th";
  return `${n}${suffix}`;
}

/** Primary, Secondary, 3rd in line…, or Not in rotation. */
export function rankLabel(position: number | null | undefined): string {
  if (!position) return "Not in rotation";
  if (position === 1) return "Primary";
  if (position === 2) return "Secondary";
  return `${ordinal(position)} in line`;
}

/** A username partly hidden: o•••@example.com, ap•••ey, a••• */
export function maskUsername(u: string | null | undefined): string {
  if (!u) return "None";
  const at = u.lastIndexOf("@");
  if (at > 0) return `${u[0]}•••${u.slice(at)}`;
  if (u.length <= 4) return `${u[0]}•••`;
  return `${u.slice(0, 2)}•••${u.slice(-2)}`;
}

export const ENCRYPTION_LABEL: Record<Encryption, string> = {
  STARTTLS: "STARTTLS (587)", SSL_TLS: "SSL/TLS (465)", NONE: "None — this machine only",
};
export const ENCRYPTION_SHORT: Record<Encryption, string> = { STARTTLS: "STARTTLS", SSL_TLS: "SSL/TLS", NONE: "No encryption" };

export const CLASS_LINE: Record<FailureClass, string> = {
  TRANSIENT: "This is a temporary problem.",
  SERVER_FATAL: "This is a problem with this server's settings.",
  MESSAGE_FATAL: "The address itself was refused.",
};

export const EVENT_LABEL: Record<EventType, string> = {
  CONNECTION_CHECK: "Connection check", TEST_EMAIL: "Test email", FAILOVER: "Failover",
  DELIVERED: "Delivered after failover", DELIVERY_FAILED: "Delivery failed", SIMULATION: "Delivery simulation",
  SETTINGS: "Settings change",
};
export const eventLabel = (t: string) => EVENT_LABEL[t as EventType] ?? t;

export const FILTERS: { value: EventFilter; label: string }[] = [
  { value: "all", label: "All events" },
  { value: "tests_ok", label: "Successful tests" },
  { value: "tests_failed", label: "Failed tests" },
  { value: "failover", label: "Failover events" },
  { value: "simulations", label: "Delivery simulations" },
];

/** Succeeded, Failed, Moved on (a failover that went on to the next server) or Recorded (a settings change). */
export function resultLabel(e: Pick<MailEvent, "type" | "ok">): "Succeeded" | "Failed" | "Moved on" | "Recorded" {
  if (e.type === "SETTINGS" || e.ok === null) return "Recorded";
  if (e.type === "FAILOVER") return "Moved on";
  return e.ok ? "Succeeded" : "Failed";
}

/* ---------------------------------------------------------------- the form */
export interface ServerForm {
  name: string;
  enabled: boolean;
  provider: string;
  region: string;
  host: string;
  port: string;
  encryption: Encryption;
  username: string;
  password: string;
  fromName: string;
  fromEmail: string;
}
export type FormField = keyof ServerForm | "form";
export type FormErrors = Partial<Record<FormField, string>>;

export function emptyForm(): ServerForm {
  return { name: "", enabled: true, provider: "CUSTOM", region: "", host: "", port: "587", encryption: "STARTTLS",
    username: "", password: "", fromName: "Candihub", fromEmail: "" };
}

export function formOf(s: MailServer, providers: Provider[]): ServerForm {
  const p = providers.find((x) => x.id === s.provider);
  const region = p?.regions?.find((r) => r.host === s.host)?.value ?? "";
  return { name: s.name, enabled: s.enabled, provider: s.provider, region, host: s.host, port: String(s.port),
    encryption: s.encryption, username: s.username ?? "", password: "", fromName: s.fromName, fromEmail: s.fromEmail };
}

/** Every host that belongs to a provider. */
export function providerHosts(p: Provider | undefined): string[] {
  if (!p) return [];
  return Array.from(new Set([p.host, ...(p.regions ?? []).map((r) => r.host), ...(p.hosts ?? [])].filter(Boolean) as string[]));
}

export function hostMatches(p: Provider | undefined, host: string): boolean {
  const h = host.trim().toLowerCase();
  if (!p || p.id === "CUSTOM" || !h) return true;
  if (providerHosts(p).includes(h)) return true;
  return !!p.hostPattern && new RegExp(p.hostPattern).test(h);
}

/** The host to suggest when the host typed is not this provider's, else null. */
export function mismatchHost(p: Provider | undefined, host: string, region = ""): string | null {
  if (!p || p.id === "CUSTOM" || !host.trim() || hostMatches(p, host)) return null;
  return p.regions?.find((r) => r.value === region)?.host ?? p.host;
}

export function portAdvice(port: string, encryption: Encryption): string | null {
  if (port === "465" && encryption === "STARTTLS") return "Port 465 normally needs SSL/TLS, not STARTTLS.";
  if (port === "587" && encryption === "SSL_TLS") return "Port 587 normally needs STARTTLS, not SSL/TLS.";
  return null;
}

/**
 * Choosing a provider fills Host, Port and Encryption only where a field is empty or still holds the previous
 * provider's preset value: something the super admin typed is never overwritten. SendGrid fills the username.
 */
export function applyProvider(form: ServerForm, nextId: string, providers: Provider[]): ServerForm {
  const prev = providers.find((p) => p.id === form.provider);
  const next = providers.find((p) => p.id === nextId);
  const out: ServerForm = { ...form, provider: nextId, region: "" };
  if (!next) return out;
  const prevHosts = providerHosts(prev);
  const hostIsPreset = !form.host.trim() || prevHosts.includes(form.host.trim().toLowerCase())
    || (!!prev?.hostPattern && new RegExp(prev.hostPattern).test(form.host.trim().toLowerCase()));
  if (next.host && hostIsPreset) out.host = next.host;
  const portIsPreset = !form.port.trim() || (prev?.port != null && form.port === String(prev.port)) || (!prev?.port && form.port === "587");
  if (next.port != null && portIsPreset) out.port = String(next.port);
  const encIsPreset = (prev?.encryption ?? "STARTTLS") === form.encryption;
  if (next.encryption && encIsPreset) out.encryption = next.encryption;
  if (next.id === "SENDGRID" && !form.username.trim()) out.username = "apikey";
  if (next.regions?.length && out.host) out.region = next.regions.find((r) => r.host === out.host)?.value ?? "";
  return out;
}

export function applyRegion(form: ServerForm, region: string, providers: Provider[]): ServerForm {
  const p = providers.find((x) => x.id === form.provider);
  const r = p?.regions?.find((x) => x.value === region);
  return r ? { ...form, region, host: r.host } : { ...form, region };
}

const EMAIL = /^[^@\s<>"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$/;
export const validEmail = (v: string) => EMAIL.test(v.trim()) && v.trim().length <= 320;
const LABEL = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;

export function hostError(raw: string): string | null {
  const host = raw.trim().toLowerCase().replace(/\.$/, "");
  if (!host) return "Enter the server's host name.";
  if (host.length > 255) return "That does not look like a server address, e.g. smtp.example.com.";
  if (host.includes("://")) return "Enter just the host name, without smtp:// or https://.";
  if (/\s/.test(host)) return "A host name cannot contain spaces.";
  if (/[/@]/.test(host)) return "That does not look like a server address, e.g. smtp.example.com.";
  if (host === "localhost" || host === "::1") return null;
  if (/^[^:]+:\d+$/.test(host)) return "Put the port in the Port field, not on the end of the host.";
  if (/^[\d.]+$/.test(host)) {
    const parts = host.split(".");
    return parts.length === 4 && parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255)
      ? null : "That does not look like a server address, e.g. smtp.example.com.";
  }
  const labels = host.split(".");
  return labels.length >= 2 && labels.every((l) => LABEL.test(l)) && !/^\d+$/.test(labels[labels.length - 1])
    ? null : "That does not look like a server address, e.g. smtp.example.com.";
}

/** The same rules as the server (app/services/mail_servers.py validate). */
export function validateForm(f: ServerForm, opts: { editing?: MailServer | null; development?: boolean; forTest?: boolean }): FormErrors {
  const e: FormErrors = {};
  const editing = opts.editing ?? null;
  if (!opts.forTest) {
    if (!f.name.trim()) e.name = "Give this server a name.";
    else if (f.name.trim().length > 120) e.name = "The name can be at most 120 characters.";
  }
  const h = hostError(f.host);
  if (h) e.host = h;
  if (!f.port.trim()) e.port = "Enter a port.";
  else if (!/^\d+$/.test(f.port.trim())) e.port = "Port must be a whole number.";
  else if (Number(f.port) < 1 || Number(f.port) > 65535) e.port = "Port must be between 1 and 65535.";
  if (f.encryption === "NONE" && !opts.development) {
    e.encryption = "No encryption is only allowed in development, for a server on this machine (localhost). Choose STARTTLS or SSL/TLS.";
  }
  const user = f.username.trim();
  if (user.length > 320) e.username = "The username can be at most 320 characters.";
  else if (f.provider === "SENDGRID" && user !== "apikey") e.username = "For SendGrid the username is the word apikey. Put the API key in the password box.";
  if (f.password.length > 512) e.password = "The password can be at most 512 characters.";
  else if (user && !f.password) {
    if (opts.forTest) e.password = "Enter the password before testing. Unlike saving, a test cannot use the stored one.";
    else if (!editing || !editing.hasPassword) e.password = "Enter the SMTP password.";
    else if (user !== (editing.username ?? "")) e.password = "Enter the password for the new username.";
    else if (f.host.trim().toLowerCase().replace(/\.$/, "") !== editing.host) e.password = "Enter the password again. A stored password is only ever sent to the host it was saved for.";
  }
  if (!f.fromName.trim()) e.fromName = "Sender name is required.";
  else if (f.fromName.trim().length > 120) e.fromName = "The sender name can be at most 120 characters.";
  if (!f.fromEmail.trim()) e.fromEmail = "Enter the address mail is sent from.";
  else if (!validEmail(f.fromEmail)) e.fromEmail = "That does not look like an email address.";
  return e;
}

/** What the API takes: on edit only what changed (a blank password keeps the stored one). */
export function payloadOf(f: ServerForm, editing?: MailServer | null): Record<string, unknown> {
  const full: Record<string, unknown> = {
    name: f.name.trim(), enabled: f.enabled, provider: f.provider, host: f.host.trim().toLowerCase().replace(/\.$/, ""),
    port: Number(f.port), encryption: f.encryption, username: f.username.trim() || null,
    fromName: f.fromName.trim(), fromEmail: f.fromEmail.trim(),
  };
  if (f.password) full.password = f.password;
  if (!editing) return full;
  const before = payloadOf(formOf(editing, []), null);
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(full)) if (k === "password" || before[k] !== v) out[k] = v;
  return out;
}

export function formChanged(a: ServerForm, b: ServerForm): boolean {
  return (Object.keys(a) as (keyof ServerForm)[]).some((k) => k !== "region" && a[k] !== b[k]);
}

/** Field errors and the summary from an API refusal. */
export function apiErrors(err: unknown): { fields: FormErrors; summary: string | null; check: Failure | null } {
  if (!(err instanceof ApiError)) return { fields: {}, summary: err instanceof Error ? err.message : "Request failed", check: null };
  const d = (err.data ?? {}) as { fields?: Record<string, string>; reason?: string; classification?: FailureClass; failedStep?: FailedStep };
  const fields: FormErrors = {};
  for (const [k, v] of Object.entries(d.fields ?? {})) {
    if (k in emptyForm()) fields[k as keyof ServerForm] = v;
  }
  const check = err.code === "CHECK_FAILED" && d.reason && d.classification && d.failedStep
    ? { reason: d.reason, classification: d.classification, failedStep: d.failedStep } : null;
  const n = Object.keys(fields).length;
  const summary = n > 1 ? `${n} fields need attention before this server can be saved.` : n === 1 ? null : err.message;
  return { fields, summary, check };
}

/* ---------------------------------------------------------------- the sending order */
export function moveItem<T>(list: T[], from: number, to: number): T[] {
  if (from === to || from < 0 || to < 0 || from >= list.length || to >= list.length) return list;
  const out = list.slice();
  const [it] = out.splice(from, 1);
  out.splice(to, 0, it);
  return out;
}

export const sameIds = (a: number[], b: number[]) => a.length === b.length && a.every((x, i) => x === b[i]);
export const sameSet = (a: number[], b: number[]) => a.length === b.length && [...a].sort((x, y) => x - y).every((x, i) => x === [...b].sort((p, q) => p - q)[i]);

/** Which server took a rank after a change: "Relay 3 is now Primary." or "" when the first two did not change. */
export function whoMoved(before: { id: number; name: string }[], after: { id: number; name: string }[]): string {
  if (after.length && before[0]?.id !== after[0].id) return `${after[0].name} is now Primary.`;
  if (after.length > 1 && before[1]?.id !== after[1].id) return `${after[1].name} is now Secondary.`;
  return "";
}

/* ---------------------------------------------------------------- the simulator */
export type Scenario = "primary_ok" | "secondary" | "third" | "all_but_last" | "all_fail" | "recipient" | "custom";
export const SCENARIOS: { value: Scenario; label: string; needs: number }[] = [
  { value: "primary_ok", label: "Primary delivers", needs: 1 },
  { value: "secondary", label: "Primary fails, secondary delivers", needs: 2 },
  { value: "third", label: "Primary and secondary fail, 3rd delivers", needs: 3 },
  { value: "all_but_last", label: "Every server fails except the last", needs: 2 },
  { value: "all_fail", label: "Every server fails", needs: 1 },
  { value: "recipient", label: "Recipient address is refused (550)", needs: 1 },
  { value: "custom", label: "Custom — choose each server's outcome", needs: 1 },
];
export const OUTCOMES: { value: Outcome; label: string }[] = [
  { value: "OK", label: "Delivers" },
  { value: "TIMEOUT", label: "Times out" },
  { value: "UNAVAILABLE_421", label: "Server unavailable (421)" },
  { value: "AUTH_535", label: "Sign-in refused (535)" },
  { value: "TLS", label: "Encryption handshake fails" },
  { value: "RECIPIENT_550", label: "Recipient rejected (550)" },
];
const CYCLE: Outcome[] = ["TIMEOUT", "AUTH_535", "UNAVAILABLE_421", "TLS"];

export function scenarioOutcomes(s: Scenario, ids: number[], current: Record<number, Outcome> = {}): Record<number, Outcome> {
  const out: Record<number, Outcome> = {};
  ids.forEach((id, i) => {
    let o: Outcome = "OK";
    if (s === "secondary") o = i === 0 ? "TIMEOUT" : "OK";
    else if (s === "third") o = i === 0 ? "UNAVAILABLE_421" : i === 1 ? "AUTH_535" : "OK";
    else if (s === "all_but_last") o = i === ids.length - 1 ? "OK" : CYCLE[i % CYCLE.length];
    else if (s === "all_fail") o = CYCLE[i % CYCLE.length];
    else if (s === "recipient") o = i === 0 ? "RECIPIENT_550" : "OK";
    else if (s === "custom") o = current[id] ?? "OK";
    out[id] = o;
  });
  return out;
}

/* ---------------------------------------------------------------- requests */
export const mailApi = {
  servers: () => api.get<MailServer[]>(`${BASE}/servers`),
  providers: () => api.get<Provider[]>(`${BASE}/providers`),
  capabilities: () => api.get<{ encryptionAvailable: boolean; development: boolean }>(`${BASE}/capabilities`),
  create: (body: Record<string, unknown>) => api.post<MailServer>(`${BASE}/servers`, body),
  update: (id: number, body: Record<string, unknown>) => api.patch<MailServer>(`${BASE}/servers/${id}`, body),
  remove: (id: number) => api.del<null>(`${BASE}/servers/${id}`),
  check: (id: number) => api.post<CheckResult>(`${BASE}/servers/${id}/check`),
  test: (id: number, body: { to: string; subject?: string; message?: string }) => api.post<TestResult>(`${BASE}/servers/${id}/test`, body),
  testConfig: (body: Record<string, unknown>) => api.post<TestResult>(`${BASE}/servers/test`, body),
  order: (ids: number[], disableId?: number) => api.put<MailServer[]>(`${BASE}/servers/order`, disableId ? { ids, disableId } : { ids }),
  simulate: (to: string, outcomes: Record<number, Outcome>) => api.post<SimResult>(`${BASE}/simulate`, { to, outcomes }),
  events: (filter: EventFilter, cursor?: number | null) =>
    api.get<EventsPage>(`${BASE}/events?filter=${filter}&limit=50${cursor ? `&cursor=${cursor}` : ""}`),
  /** How many events the history holds, for the Activity tab's count (one row fetched). */
  eventCount: () => api.get<EventsPage>(`${BASE}/events?filter=all&limit=1`).then((p) => p.counts?.all ?? 0),
};

/** A test that reached the server but was refused comes back as 502 with the details: turn it into a result. */
export function testOutcome(err: unknown): TestResult | null {
  if (err instanceof ApiError && err.code === "EMAIL_SEND_FAILED" && err.data && typeof err.data === "object") return err.data as TestResult;
  return null;
}
