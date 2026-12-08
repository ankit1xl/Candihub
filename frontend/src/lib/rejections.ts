/* Rejection e-mails: the types, the template (filled in exactly as the server does) and the words the Settings tab
 * and the Pipeline use. The rules themselves run on the server (backend/app/mail/rejections.py). */
import { formatDate } from "./utils";

export type RejectionBand = "weak" | "partial" | "good";
export type RejectionState =
  | "planned" | "not_planned" | "waiting" | "held" | "sending" | "sent" | "skipped" | "failed" | "off" | "not_covered";

export interface RejectionInbox {
  id: number;
  email: string | null;
  label: string | null;
  can_send: boolean;
  /** Why rejection e-mails cannot go out from it now, or null. */
  problem: string | null;
}

export interface RejectionSettings {
  enabled: boolean;
  /** Only e-mails received from this moment count. */
  enabled_since: string | null;
  days: number;
  bands: RejectionBand[];
  company: string;
  subject: string;
  body: string;
  defaults: { subject: string; body: string };
  placeholders: { key: string; label: string }[];
  band_options: { key: RejectionBand; label: string; min: number; max: number }[];
  days_range: [number, number];
  limits: { subject: number; body: number; company: number; daily: number };
  inboxes: RejectionInbox[];
  roles: { id: number; title: string }[];
  counts: Record<"planned" | "waiting" | "held" | "not_planned" | "sending" | "sent" | "skipped" | "failed", number>;
  /** The signed-in recruiter's own address: where a test e-mail goes. */
  test_to: string;
}

/** One application e-mail and its rejection: what is planned (from the current data) or what happened. */
export interface RejectionItem {
  message_id: number;
  state: RejectionState;
  reason: string | null;
  due_at?: string | null;
  received_at: string | null;
  mailbox_id: number | null;
  mailbox: string | null;
  to_address: string | null;
  to_name: string | null;
  candidate_id: number | null;
  candidate_name: string | null;
  job_id: number | null;
  role: string | null;
  role_source?: "recruiter" | "subject" | "best" | null;
  chosen_by?: string | null;
  score: number | null;
  band: string | null;
  band_label: string | null;
  sent_at: string | null;
  subject: string | null;
  attempts: number;
  last_error: string | null;
  held_by?: string | null;
  held_at?: string | null;
  decided_at?: string | null;
}

/** One e-mail as the Pipeline's detail panel shows it. */
export interface RejectionDetail extends RejectionItem {
  can_manage: boolean;
  roles: { id: number; title: string }[];
  settings: { enabled: boolean; days: number };
}

export interface RejectionDraft {
  enabled: boolean;
  days: string;
  bands: RejectionBand[];
  company: string;
  subject: string;
  body: string;
}

const FILL = /\{([^{}]*)\}/g;

/** Put the values in: {first_name} and so on. Unknown names stay as they are (the checks below catch them). */
export function renderTemplate(text: string, values: Record<string, string>): string {
  return text.replace(FILL, (whole, name: string) => (name in values ? values[name]! : whole));
}

/** The fill-ins used in the text that this template does not know, each once. */
export function unknownFillIns(text: string, known: readonly string[]): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(FILL)) {
    const name = m[1] ?? "";
    if (!known.includes(name) && !out.includes(name)) out.push(name);
  }
  return out;
}

/** "21 November 2026", as the server writes {applied_date}. */
export function dayText(d: Date): string {
  return `${d.getUTCDate()} ${d.toLocaleString("en-GB", { month: "long", timeZone: "UTC" })} ${d.getUTCFullYear()}`;
}

export function sampleValues(company: string, role?: string | null, now = new Date()): Record<string, string> {
  return {
    first_name: "Alex", full_name: "Alex Morgan", role: role || "Software Engineer", company: company.trim(),
    applied_date: dayText(new Date(now.getTime() - 14 * 86_400_000)),
  };
}

/** The first problem that keeps the settings from being saved, or null. Mirrors the server's checks. */
export function draftProblem(d: RejectionDraft, s: Pick<RejectionSettings, "days_range" | "limits" | "placeholders">): string | null {
  const [lo, hi] = s.days_range;
  const days = d.days.trim();
  if (!/^\d+$/.test(days) || Number(days) < lo || Number(days) > hi) return `Choose a number of days from ${lo} to ${hi}`;
  if (!d.bands.length) return "Choose at least one of Weak, Partial or Good match";
  const subject = d.subject.trim();
  if (!subject) return "Enter a subject";
  if (subject.replace(/\s+/g, " ").length > s.limits.subject) return `The subject can be at most ${s.limits.subject} characters`;
  if (!d.body.trim()) return "Enter the message";
  if (d.body.length > s.limits.body) return `The message can be at most ${s.limits.body.toLocaleString("en-US")} characters`;
  if (d.company.trim().length > s.limits.company) return `The company name can be at most ${s.limits.company} characters`;
  const unknown = unknownFillIns(`${d.subject}\n${d.body}`, s.placeholders.map((p) => p.key));
  if (unknown.length) return `{${unknown[0]}} is not a fill-in this template knows`;
  if (!d.company.trim() && `${d.subject}${d.body}`.includes("{company}")) return "Enter your company name: the template uses {company}";
  return null;
}

export function draftFrom(s: RejectionSettings): RejectionDraft {
  return { enabled: s.enabled, days: String(s.days), bands: [...s.bands], company: s.company, subject: s.subject, body: s.body };
}

/** What would be saved, as the server stores it (so "unchanged" compares like with like). */
export function draftBody(d: RejectionDraft) {
  return {
    enabled: d.enabled, days: Number(d.days.trim()), bands: d.bands, company: d.company.replace(/\s+/g, " ").trim(),
    subject: d.subject.replace(/\s+/g, " ").trim(),
    body: d.body.replace(/\r\n?/g, "\n").split("\n").map((l) => l.trimEnd()).join("\n").replace(/^\n+|\n+$/g, ""),
  };
}

export function sameDraft(a: RejectionDraft, b: RejectionDraft): boolean {
  const x = draftBody(a), y = draftBody(b);
  return x.enabled === y.enabled && x.days === y.days && x.bands.join() === y.bands.join() && x.company === y.company
    && x.subject === y.subject && x.body === y.body;
}

/** "Weak or Partial match" */
export function bandsText(bands: readonly string[], options: RejectionSettings["band_options"]): string {
  const names = options.filter((o) => bands.includes(o.key)).map((o) => o.label.replace(/ match$/, ""));
  if (!names.length) return "no";
  return `${names.length > 1 ? `${names.slice(0, -1).join(", ")} or ${names[names.length - 1]}` : names[0]} match`;
}

export function roleSourceText(item: Pick<RejectionItem, "role_source" | "chosen_by">): string | null {
  switch (item.role_source) {
    case "recruiter": return item.chosen_by ? `Role chosen by ${item.chosen_by}` : "Role chosen by a recruiter";
    case "subject": return "Role named in the e-mail subject";
    case "best": return "No role in the subject: the open role the CV scores best for";
    default: return null;
  }
}

export type Tone = "neutral" | "success" | "warning" | "danger" | "info";

/** The headline of one e-mail's rejection, for the Pipeline and the lists. */
export function rejectionHeadline(item: RejectionItem, now = new Date()): { text: string; tone: Tone } {
  const due = item.due_at ? new Date(item.due_at) : null;
  const when = due ? (due <= now ? "within a minute" : `on ${formatDate(item.due_at)}`) : "";
  switch (item.state) {
    case "planned": return { text: `Goes out ${when}`.trim(), tone: "info" };
    case "waiting": return { text: due && due <= now ? "Waiting to go out" : `Due ${when}`.trim(), tone: "warning" };
    case "held": return { text: "Not sent: a recruiter said don't send", tone: "neutral" };
    case "not_planned": return { text: "No rejection e-mail planned", tone: "neutral" };
    case "sending": return { text: "Being sent now", tone: "info" };
    case "sent": return { text: `Sent on ${formatDate(item.sent_at)}`, tone: "success" };
    case "skipped": return { text: "Not sent", tone: "neutral" };
    case "failed": return { text: "Could not be sent", tone: "danger" };
    case "not_covered": return { text: "Not included: received before rejection e-mails were switched on", tone: "neutral" };
    default: return { text: "Rejection e-mails are switched off", tone: "neutral" };
  }
}

/** "Java Developer · Weak match (40)" */
export function roleLine(item: Pick<RejectionItem, "role" | "band_label" | "score">): string | null {
  if (!item.role) return null;
  const band = item.band_label ? ` · ${item.band_label}${item.score != null ? ` (${Math.round(item.score)})` : ""}` : "";
  return `${item.role}${band}`;
}
