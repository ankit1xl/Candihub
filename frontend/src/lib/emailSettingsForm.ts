/* featureos:mail-summary@1.0.0 */
// Email settings: the form's pure logic (counts, the "all at once" state, dirty checks, schedules, recommended
// settings) and the words the Sent emails screens show. No React here, so every rule is unit tested.
import {
  DEFAULT_SCHEDULE, EVERY_HOURS, MINUTES,
  type Delivery, type DeliveryStatus, type DeliveryType, type EmailKind, type KindChoice, type ScheduleValue,
  type SentEmail, type SentFilters, type SettingsSave,
} from "@/lib/emailSettings";

/* ---------------------------------------------------------------- the form */

/** What the form edits: the zone and one choice per kind, in the catalogue's order. */
export interface FormState {
  zone: string;
  kinds: KindChoice[];
}

export const DELIVERIES: readonly Delivery[] = ["IMMEDIATE", "CONSOLIDATED", "DISABLED"];
export const DELIVERY_LABEL: Record<Delivery, string> = { IMMEDIATE: "Now", CONSOLIDATED: "Summary", DISABLED: "Off" };
const FREQUENCIES = ["HOURLY", "EVERY_N_HOURS", "DAILY", "WEEKLY"];

const sortedDays = (days: readonly number[]) => [...new Set(days)].sort((a, b) => a - b);

/** Only the schedule fields of a kind, with the days sorted. */
export function scheduleOf(s: ScheduleValue): ScheduleValue {
  return { frequency: s.frequency, everyHours: s.everyHours, timeOfDay: s.timeOfDay, weekdays: sortedDays(s.weekdays ?? []), sendWhenEmpty: !!s.sendWhenEmpty };
}

/** A schedule the server would accept (§16). */
export function validSchedule(s: Partial<ScheduleValue> | null | undefined): s is ScheduleValue {
  if (!s || !FREQUENCIES.includes(s.frequency as string)) return false;
  if (!(EVERY_HOURS as readonly number[]).includes(s.everyHours as number)) return false;
  const m = /^([01]\d|2[0-3]):(\d\d)$/.exec(s.timeOfDay ?? "");
  if (!m || !(MINUTES as readonly number[]).includes(Number(m[2]))) return false;
  if (!Array.isArray(s.weekdays) || s.weekdays.some((d) => !Number.isInteger(d) || d < 1 || d > 7)) return false;
  if (s.frequency === "WEEKLY" && s.weekdays.length === 0) return false;
  return typeof s.sendWhenEmpty === "boolean";
}

/** The schedule a kind gets when it is set to Summary: the one it kept, or daily at 6:00 PM the first time. */
export function restoreSchedule(k: Partial<ScheduleValue>): ScheduleValue {
  return validSchedule(k) ? scheduleOf(k) : scheduleOf(DEFAULT_SCHEDULE);
}

/** The form for kinds as the server sent them (extra fields such as name or nextRuns are left out). */
export function formFrom(kinds: readonly KindChoice[], zone: string): FormState {
  return { zone, kinds: kinds.map((k) => ({ key: k.key, delivery: k.delivery, ...scheduleOf(k) })) };
}

export const isEditable = (meta: EmailKind | undefined): meta is EmailKind => !!meta && !meta.offForEveryone;
const allows = (meta: EmailKind | undefined, d: Delivery): meta is EmailKind => isEditable(meta) && meta.allowed.includes(d);
const metaMap = (metas: readonly EmailKind[]) => new Map(metas.map((m) => [m.key, m]));

const sameDays = (a: readonly number[], b: readonly number[]) => {
  const x = sortedDays(a), y = sortedDays(b);
  return x.length === y.length && x.every((d, i) => d === y[i]);
};

/** Two choices store the same thing. */
export function sameChoice(a: KindChoice, b: KindChoice): boolean {
  return a.key === b.key && a.delivery === b.delivery && a.frequency === b.frequency && a.everyHours === b.everyHours
    && a.timeOfDay === b.timeOfDay && sameDays(a.weekdays, b.weekdays) && a.sendWhenEmpty === b.sendWhenEmpty;
}

/** Something in the form differs from what is stored. */
export function isDirty(base: FormState | null | undefined, form: FormState | null | undefined): boolean {
  if (!base || !form) return false;
  if (base.zone !== form.zone || base.kinds.length !== form.kinds.length) return true;
  return base.kinds.some((k, i) => !sameChoice(k, form.kinds[i]!));
}

/** One row set to Now, Summary or Off. A row that does not allow the value, or is turned off for everyone, stays. */
export function setDelivery(form: FormState, metas: readonly EmailKind[], key: string, d: Delivery): FormState {
  const meta = metaMap(metas).get(key);
  if (!allows(meta, d)) return form;
  return { ...form, kinds: form.kinds.map((k) => (k.key === key ? withDelivery(k, d) : k)) };
}

function withDelivery(k: KindChoice, d: Delivery): KindChoice {
  if (k.delivery === d) return k;
  return d === "CONSOLIDATED" ? { ...k, ...restoreSchedule(k), delivery: d } : { ...k, delivery: d };
}

/** "All emails at once": every row that allows the value. */
export function setAll(form: FormState, metas: readonly EmailKind[], d: Delivery): FormState {
  const by = metaMap(metas);
  return { ...form, kinds: form.kinds.map((k) => (allows(by.get(k.key), d) ? withDelivery(k, d) : k)) };
}

export interface Counts { now: number; summary: number; off: number }

/** How many rows a person can change are on each value. */
export function countChoices(form: FormState, metas: readonly EmailKind[]): Counts {
  const by = metaMap(metas);
  const c: Counts = { now: 0, summary: 0, off: 0 };
  for (const k of form.kinds) {
    if (!isEditable(by.get(k.key))) continue;
    if (k.delivery === "IMMEDIATE") c.now++;
    else if (k.delivery === "CONSOLIDATED") c.summary++;
    else c.off++;
  }
  return c;
}

/** "5 now · 2 in summaries · 1 off", or "Every email below is set to Summary." */
export function summaryLine(c: Counts): string {
  const total = c.now + c.summary + c.off;
  if (total === 0) return "No emails to change.";
  if (c.now === total) return "Every email below is set to Now.";
  if (c.summary === total) return "Every email below is set to Summary.";
  if (c.off === total) return "Every email below is set to Off.";
  return [
    c.now ? `${c.now} now` : "",
    c.summary ? `${c.summary} in ${c.summary === 1 ? "a summary" : "summaries"}` : "",
    c.off ? `${c.off} off` : "",
  ].filter(Boolean).join(" · ");
}

/** The value "All emails at once" shows as chosen: the one every row has (rows that cannot take it aside), else null. */
export function allChoice(form: FormState, metas: readonly EmailKind[]): Delivery | null {
  const by = metaMap(metas);
  const rows = form.kinds.filter((k) => isEditable(by.get(k.key)));
  if (!rows.length) return null;
  for (const d of DELIVERIES) {
    const fits = rows.every((k) => k.delivery === d || !by.get(k.key)!.allowed.includes(d));
    if (fits && rows.some((k) => k.delivery === d)) return d;
  }
  return null;
}

/** How many rows "Off" in All emails at once would turn off. */
export function offCount(form: FormState, metas: readonly EmailKind[]): number {
  const by = metaMap(metas);
  return form.kinds.filter((k) => k.delivery !== "DISABLED" && allows(by.get(k.key), "DISABLED")).length;
}

/** The keys of the rows a person can change that are on Summary, in order. */
export function summaryKeys(form: FormState, metas: readonly EmailKind[]): string[] {
  const by = metaMap(metas);
  return form.kinds.filter((k) => k.delivery === "CONSOLIDATED" && isEditable(by.get(k.key))).map((k) => k.key);
}

/** Two schedules send at the same times ("Send even when nothing happened" aside; fields a frequency ignores aside). */
export function sameSchedule(a: ScheduleValue, b: ScheduleValue): boolean {
  if (a.frequency !== b.frequency) return false;
  if (a.frequency === "EVERY_N_HOURS") return a.everyHours === b.everyHours;
  if (a.frequency === "DAILY") return a.timeOfDay === b.timeOfDay;
  if (a.frequency === "WEEKLY") return a.timeOfDay === b.timeOfDay && sameDays(a.weekdays, b.weekdays);
  return true;
}

export type SharedSchedule = { state: "none" } | { state: "same"; value: ScheduleValue } | { state: "differ"; value: ScheduleValue };

/** What the schedule button of "All emails at once" shows. `value` is what its dialog opens with. */
export function sharedSchedule(form: FormState, metas: readonly EmailKind[]): SharedSchedule {
  const keys = new Set(summaryKeys(form, metas));
  const rows = form.kinds.filter((k) => keys.has(k.key));
  if (!rows.length) return { state: "none" };
  const first = scheduleOf(rows[0]!);
  return rows.every((k) => sameSchedule(k, first)) ? { state: "same", value: first } : { state: "differ", value: first };
}

/**
 * "Set schedule" from the dialog. For one kind (`key`): that kind gets the whole value, and with `applyToOthers` the
 * other Summary rows get its frequency, hours, time and days (not "Send even when nothing happened"). For all
 * summaries (`key` null): every Summary row gets the whole value. The zone always comes along.
 */
export function applySchedule(
  form: FormState, metas: readonly EmailKind[], key: string | null, value: ScheduleValue, opts: { zone: string; applyToOthers: boolean },
): FormState {
  const v = scheduleOf(value);
  const onSummary = new Set(summaryKeys(form, metas));
  const kinds = form.kinds.map((k) => {
    if (key === null) return onSummary.has(k.key) ? { ...k, ...v } : k;
    if (k.key === key) return { ...k, ...v };
    if (opts.applyToOthers && onSummary.has(k.key)) {
      return { ...k, frequency: v.frequency, everyHours: v.everyHours, timeOfDay: v.timeOfDay, weekdays: [...v.weekdays] };
    }
    return k;
  });
  return { zone: opts.zone, kinds };
}

/** "Use recommended settings": each row takes the recommended choice (Summary rows its schedule). Nothing is stored. */
export function fillRecommended(form: FormState, metas: readonly EmailKind[], rec: readonly KindChoice[]): FormState {
  const by = metaMap(metas);
  const recBy = new Map(rec.map((r) => [r.key, r]));
  return {
    ...form,
    kinds: form.kinds.map((k) => {
      const r = recBy.get(k.key);
      if (!r || !allows(by.get(k.key), r.delivery)) return k;
      return r.delivery === "CONSOLIDATED" ? { ...k, ...restoreSchedule(r), delivery: r.delivery } : { ...k, delivery: r.delivery };
    }),
  };
}

/** The names of the rows "Use recommended settings" keeps on Now. */
export function keptOnNow(metas: readonly EmailKind[], rec: readonly KindChoice[]): string[] {
  const by = metaMap(metas);
  return rec.filter((r) => r.delivery === "IMMEDIATE" && allows(by.get(r.key), "IMMEDIATE")).map((r) => by.get(r.key)!.name);
}

/** How many rows "Use recommended settings" turns into a summary. */
export function summaryCount(metas: readonly EmailKind[], rec: readonly KindChoice[]): number {
  const by = metaMap(metas);
  return rec.filter((r) => r.delivery === "CONSOLIDATED" && allows(by.get(r.key), "CONSOLIDATED")).length;
}

/** "A", "A and B", "A, B and C". */
export function listNames(names: readonly string[]): string {
  if (names.length <= 1) return names[0] ?? "";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** What "Use recommended settings" will do, in words: how many rows become a summary and which stay on Now. */
export function recommendedText(kept: readonly string[], summaries: number): string {
  const parts: string[] = [];
  if (summaries > 0) parts.push(`${summaries} ${summaries === 1 ? "email becomes" : "emails become"} a daily summary at 6:00 PM.`);
  if (kept.length) parts.push(`${listNames(kept)} ${kept.length === 1 ? "stays" : "stay"} on Now.`);
  parts.push("You can check everything before you save.");
  return parts.join(" ");
}

export function turnOffText(n: number, scope: "me" | "default"): string {
  const kinds = `${n} ${n === 1 ? "kind" : "kinds"} of email`;
  return scope === "me"
    ? `You will stop getting ${kinds}. Important emails, like sign-in codes, still arrive.`
    : `People on the default will stop getting ${kinds}. Important emails, like sign-in codes, still arrive.`;
}

export function importantLine(n: number): string {
  return n === 1
    ? "1 important email. It cannot wait, so it is not part of summaries."
    : `${n} important emails. These cannot wait, so they are not part of summaries.`;
}

/** What Save changes sends. */
export function toSave(form: FormState): SettingsSave {
  return { timeZone: form.zone, kinds: form.kinds.map((k) => ({ key: k.key, delivery: k.delivery, ...scheduleOf(k) })) };
}

/** The groups of rows, in the catalogue's order. */
export function groupKinds<T extends { group: string }>(metas: readonly T[]): { group: string; kinds: T[] }[] {
  const out: { group: string; kinds: T[] }[] = [];
  for (const m of metas) {
    const g = out.find((x) => x.group === m.group);
    if (g) g.kinds.push(m);
    else out.push({ group: m.group, kinds: [m] });
  }
  return out;
}

/* ---------------------------------------------------------------- the page's address */

export type EmailTab = "me" | "sent" | "default";

/** Which tab an address opens; null for an address the page does not know. */
export function tabOf(pathname: string): EmailTab | null {
  const p = pathname.replace(/\/+$/, "") || "/";
  if (p === "/email-settings") return "me";
  if (p === "/email-settings/default") return "default";
  if (p === "/email-settings/sent" || /^\/email-settings\/sent\/\d+$/.test(p)) return "sent";
  return null;
}

/** The email whose details are open (/email-settings/sent/:id). */
export function sentIdOf(pathname: string): number | null {
  const m = /^\/email-settings\/sent\/(\d+)\/?$/.exec(pathname);
  const id = m ? Number(m[1]) : NaN;
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

/** Leaving these addresses leaves the page (and its unsaved changes). */
export const onEmailSettings = (pathname: string) => /^\/email-settings(\/|$)/.test(pathname);

/* ---------------------------------------------------------------- Sent emails */

const TYPES: DeliveryType[] = ["IMMEDIATE", "CONSOLIDATED"];
const STATUSES: DeliveryStatus[] = ["PENDING", "SENT", "RETRYING", "FAILED", "SKIPPED"];

/** The filters in the address (?q&type&status&person&page); anything unknown is dropped. */
export function parseFilters(search: URLSearchParams, isTopAdmin: boolean): Required<SentFilters> {
  const type = search.get("type") ?? "";
  const status = search.get("status") ?? "";
  const page = Number(search.get("page"));
  return {
    q: (search.get("q") ?? "").slice(0, 200),
    type: (TYPES as string[]).includes(type) ? (type as DeliveryType) : "",
    status: (STATUSES as string[]).includes(status) ? (status as DeliveryStatus) : "",
    person: isTopAdmin && search.get("person") === "all" ? "all" : "me",
    page: Number.isSafeInteger(page) && page > 1 ? page : 1,
  };
}

/** The address part for filters; defaults are left out so the plain address stays plain. */
export function filtersToSearch(f: SentFilters): string {
  const q = new URLSearchParams();
  if (f.q?.trim()) q.set("q", f.q.trim());
  if (f.type) q.set("type", f.type);
  if (f.status) q.set("status", f.status);
  if (f.person === "all") q.set("person", "all");
  if (f.page && f.page > 1) q.set("page", String(f.page));
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const hasFilters = (f: SentFilters) => !!(f.q?.trim() || f.type || f.status || f.person === "all");

export const TYPE_LABEL: Record<DeliveryType, string> = { IMMEDIATE: "Now", CONSOLIDATED: "Summary" };
export const STATUS_WORD: Record<DeliveryStatus, string> = { PENDING: "Pending", SENT: "Sent", RETRYING: "Retrying", FAILED: "Failed", SKIPPED: "Skipped" };

/** The status in words: "Retrying · 2 of 4". */
export function statusLabel(s: Pick<SentEmail, "status" | "attempts" | "maxAttempts">): string {
  if (s.status === "RETRYING") return `Retrying · ${Math.max(1, s.attempts)} of ${s.maxAttempts}`;
  return STATUS_WORD[s.status] ?? s.status;
}

export function statusTone(status: DeliveryStatus): "neutral" | "success" | "warning" | "danger" {
  return status === "SENT" ? "success" : status === "RETRYING" ? "warning" : status === "FAILED" ? "danger" : "neutral";
}

/** "from 87 people" when the number of distinct people (or records) differs from the number of events. */
export function fromLine(s: Pick<SentEmail, "eventCount" | "uniqueCount" | "uniqueLabel">): string | null {
  if (s.uniqueCount === s.eventCount || !s.uniqueLabel) return null;
  const label = s.uniqueCount === 1 ? singular(s.uniqueLabel) : s.uniqueLabel;
  return `from ${s.uniqueCount.toLocaleString("en-US")} ${label}`;
}

function singular(label: string): string {
  if (label === "people") return "person";
  return label.endsWith("s") ? label.slice(0, -1) : label;
}

/** "Showing 8 of 31" on one page; "Showing 26–50 of 87" across pages. */
export function showingText(page: number, pageSize: number, shown: number, total: number): string {
  if (total <= pageSize) return `Showing ${shown} of ${total}`;
  const from = (page - 1) * pageSize + 1;
  return `Showing ${from}–${from + shown - 1} of ${total}`;
}

export const pageCount = (total: number, pageSize: number) => Math.max(1, Math.ceil(total / Math.max(1, pageSize)));

/* ---------------------------------------------------------------- times */

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

interface Parts { y: number; mo: number; d: number; h: number; mi: number }

function partsIn(date: Date, zone: string | null | undefined): Parts {
  let fmt: Intl.DateTimeFormat;
  const opts: Intl.DateTimeFormatOptions = { year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", hourCycle: "h23" };
  try {
    fmt = new Intl.DateTimeFormat("en-US", { ...opts, timeZone: zone || undefined });
  } catch {
    fmt = new Intl.DateTimeFormat("en-US", opts); // an unknown zone: the reader's own
  }
  const get = (t: string) => Number(fmt.formatToParts(date).find((p) => p.type === t)?.value);
  return { y: get("year"), mo: get("month"), d: get("day"), h: get("hour") % 24, mi: get("minute") };
}

const clock12 = (p: Parts) => `${p.h % 12 || 12}:${String(p.mi).padStart(2, "0")} ${p.h < 12 ? "AM" : "PM"}`;

/** "25 Nov 2026, 6:00 PM" in the zone. */
export function formatAt(iso: string | null | undefined, zone: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const p = partsIn(date, zone);
  return `${p.d} ${MONTHS[p.mo - 1]} ${p.y}, ${clock12(p)}`;
}

/** The period a summary covers, in its zone: "25 Nov 2026, 5:00 PM – 6:00 PM", "24 Nov, 6:00 PM – 25 Nov 2026, 6:00 PM". */
export function formatCovers(start: string | null | undefined, end: string | null | undefined, zone: string | null | undefined): string {
  if (!start || !end) return "—";
  const a = new Date(start), b = new Date(end);
  if (Number.isNaN(a.getTime()) || Number.isNaN(b.getTime())) return "—";
  const p = partsIn(a, zone), q = partsIn(b, zone);
  if (p.y === q.y && p.mo === q.mo && p.d === q.d) return `${q.d} ${MONTHS[q.mo - 1]} ${q.y}, ${clock12(p)} – ${clock12(q)}`;
  const first = p.y === q.y ? `${p.d} ${MONTHS[p.mo - 1]}` : `${p.d} ${MONTHS[p.mo - 1]} ${p.y}`;
  return `${first}, ${clock12(p)} – ${q.d} ${MONTHS[q.mo - 1]} ${q.y}, ${clock12(q)}`;
}
