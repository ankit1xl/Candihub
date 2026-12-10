/* featureos:scheduled-reports-module@1.0.10 */
// Scheduled reports: the builder's form logic, kept apart from the screens so it can be tested. The server checks
// everything again on save (validate.py); these checks are for the person typing, and use the same sentences.
import {
  CADENCE_WORD, LIMITS, ROW_LIMITS, stepOfField,
  type Cadence, type CompanyChoice, type ExtraSheet, type Mode, type Recipient, type RecipientPick, type ReportDefinition,
  type ReportOptions,
} from "@/lib/reports";
import { customDatesErrors, timeParts } from "@/lib/reportsSchedule";

export type FieldErrors = Record<string, string>;
export type Step = 1 | 2 | 3 | 4;

export const STEPS: { n: Step; title: string; hint: (zoneLabel: string) => string }[] = [
  { n: 1, title: "What's in it", hint: () => "Answer three questions: who the report is about, what it shows, and which extra Excel sheets it adds." },
  { n: 2, title: "Who gets it", hint: () => "Choose who receives this report by email. You can type any address or pick people you already have." },
  { n: 3, title: "When", hint: (z) => `Choose how often it goes out and when. All times are ${z}.` },
  { n: 4, title: "Format & delivery", hint: () => "Name the report, write the subject people see, and choose the files." },
];

// The four format sentences (part 57), verbatim from the contract.
export const MSG = {
  nothing: "Choose at least one part or one Excel breakdown.",
  noFormat: "Choose PDF, Excel, or both.",
  sheetsNeedExcel: "The breakdowns are Excel sheets — tick Excel.",
  pdfNeedsPart: "The PDF needs at least one part. Tick a part in step 1, or untick PDF in step 4 to send Excel only.",
  excelOnly: "Only Excel sheets are ticked, so this report sends the Excel file only — tick a part to get a PDF back.",
  loginOnlyCompanies: "Login history is only for a report about chosen companies.",
} as const;

const SHEET_NAMES: Record<ExtraSheet, string> = { by_job: "By job", by_company: "By company", by_person: "By person", login_history: "Login history" };
export const COMPANY_ONLY: readonly ExtraSheet[] = ["by_company", "by_person", "login_history"];
export const sheetName = (k: ExtraSheet, options?: ReportOptions | null) => options?.sheets.find((s) => s.key === k)?.label ?? SHEET_NAMES[k];

/** "a, b and c". */
export function listWords(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

// ---------------------------------------------------------------- comparing and loading
/** The form as the server will read it: what is compared to decide whether anything changed. */
export function canonical(d: ReportDefinition): string {
  return JSON.stringify({
    ...d,
    parts: [...d.parts].sort(),
    sheets: [...d.sheets].sort(),
    schedule: { ...d.schedule, weekdays: [...d.schedule.weekdays].sort((a, b) => a - b) },
    login: { ...d.login, columns: [...d.login.columns].sort() },
  });
}

export const isDirty = (base: ReportDefinition, form: ReportDefinition) => canonical(base) !== canonical(form);

/** Every part key the role is offered (ticked or not), in catalogue order. */
export function partKeys(options: ReportOptions): string[] {
  return options.groups.flatMap((g) => g.parts.map((p) => p.key));
}

/**
 * A saved definition, or a start, made fit for the form: a part that no longer exists is dropped (and named once), a
 * row limit that is not offered falls back to 10, and an unknown sheet is dropped.
 */
export function fitToOptions(d: ReportDefinition, options: ReportOptions): { def: ReportDefinition; dropped: string[] } {
  const known = new Set(partKeys(options));
  const sheets = new Set(options.sheets.map((s) => s.key));
  const dropped = d.parts.filter((k) => !known.has(k));
  const def: ReportDefinition = {
    ...d,
    parts: d.parts.filter((k) => known.has(k)),
    sheets: d.sheets.filter((s) => sheets.has(s)),
    row_limit: (ROW_LIMITS as readonly number[]).includes(d.row_limit) ? d.row_limit : 10,
    schedule: { ...d.schedule, zone: d.schedule.zone || options.zone },
  };
  return { def, dropped };
}

/** Parts kept in catalogue order, whatever order they were ticked in. */
export function inCatalogueOrder(keys: string[], options: ReportOptions): string[] {
  const set = new Set(keys);
  return partKeys(options).filter((k) => set.has(k));
}

// ---------------------------------------------------------------- step 1
export interface Stash {
  companies: CompanyChoice[];
  sheets: ExtraSheet[];
}
export const EMPTY_STASH: Stash = { companies: [], sheets: [] };

/**
 * Switching who the report is about (part 157). Leaving "Chosen companies" takes out the company-only sheets and
 * says which; coming back puts them back, with the companies chosen before. A developer's company report is always
 * its own company.
 */
export function switchMode(def: ReportDefinition, mode: Mode, stash: Stash, options: ReportOptions): { def: ReportDefinition; stash: Stash; message: string | null } {
  if (def.mode === mode) return { def, stash, message: null };
  if (mode === "business") {
    const out = def.sheets.filter((s) => COMPANY_ONLY.includes(s));
    const next = { ...def, mode, companies: [], sheets: def.sheets.filter((s) => !COMPANY_ONLY.includes(s)) };
    const message = out.length
      ? `Taken out, because ${out.length === 1 ? "it is" : "they are"} only for a report about chosen companies: ${listWords(out.map((s) => sheetName(s, options)))}. Choose Chosen companies again to put ${out.length === 1 ? "it" : "them"} back.`
      : null;
    return { def: next, stash: { companies: def.companies, sheets: out }, message };
  }
  let companies = stash.companies;
  if (options.role === "developer" && options.own_company) {
    const mine = companies.find((c) => c.id === options.own_company!.id);
    companies = [{ id: options.own_company.id, people: mine?.people ?? "all" }];
  }
  const back = stash.sheets.filter((s) => !def.sheets.includes(s));
  const next = { ...def, mode, companies, sheets: [...def.sheets, ...back] };
  const message = back.length ? `Put back: ${listWords(back.map((s) => sheetName(s, options)))}.` : null;
  return { def: next, stash: EMPTY_STASH, message };
}

export const pickedPeople = (companies: CompanyChoice[]) => companies.reduce((n, c) => n + (c.people === "all" ? 0 : c.people.length), 0);

/** "· 2 companies · 3 people picked", the same words the list row adds (part 160). */
export function coversWords(def: ReportDefinition): string {
  if (def.mode !== "companies") return "";
  const n = def.companies.length, p = pickedPeople(def.companies);
  return `${n} ${n === 1 ? "company" : "companies"}${p ? ` · ${p} ${p === 1 ? "person" : "people"} picked` : ""}`;
}

/**
 * Part 187: only Excel sheets ticked and no part → PDF off and Excel on, said in a note; ticking a part again turns
 * the PDF back on when it was this that turned it off.
 */
export function reconcileFormats(def: ReportDefinition, autoPdfOff: boolean): { def: ReportDefinition; autoPdfOff: boolean } {
  if (def.parts.length === 0 && def.sheets.length > 0 && def.formats.pdf) {
    return { def: { ...def, formats: { ...def.formats, pdf: false, xlsx: true } }, autoPdfOff: true };
  }
  if (autoPdfOff && def.parts.length > 0) {
    return { def: def.formats.pdf ? def : { ...def, formats: { ...def.formats, pdf: true } }, autoPdfOff: false };
  }
  if (autoPdfOff && def.sheets.length === 0) return { def, autoPdfOff: false };
  return { def, autoPdfOff };
}

/** Ticking or unticking an extra sheet. Ticking one turns Excel on, because a sheet has nowhere else to go. */
export function toggleSheet(def: ReportDefinition, key: ExtraSheet, on: boolean): { def: ReportDefinition; excelTurnedOn: boolean } {
  const sheets = on ? (def.sheets.includes(key) ? def.sheets : [...def.sheets, key]) : def.sheets.filter((s) => s !== key);
  const excelTurnedOn = on && !def.formats.xlsx;
  return { def: { ...def, sheets, formats: excelTurnedOn ? { ...def.formats, xlsx: true } : def.formats }, excelTurnedOn };
}

/** The extra sheets that carry staff names (tagged "names", part 164). */
export const personalSheets = (def: ReportDefinition, options: ReportOptions) =>
  def.sheets.filter((s) => options.sheets.find((o) => o.key === s)?.personal);

/** Part 164: a "names" sheet is ticked and some recipients are not accounts of this workspace. */
export function outsideWarning(def: ReportDefinition, options: ReportOptions): string | null {
  const named = personalSheets(def, options);
  const outside = def.recipients.filter((r) => r.user_id === null).length;
  if (!named.length || !outside) return null;
  return `This report includes team members' names (${listWords(named.map((s) => sheetName(s, options)))}), and ${outside === 1 ? "1 recipient is not a" : `${outside} recipients are not`} ${options.product} ${outside === 1 ? "account" : "accounts"} of this workspace.`;
}

// ---------------------------------------------------------------- step 2: addresses
const ADDRESS = /^[^\s@,;<>"']+@[^\s@,;<>"'.]+(\.[^\s@,;<>"'.]+)+$/;
export const plausibleAddress = (s: string) => ADDRESS.test(s);

/** Bulk paste splits on commas, semicolons, spaces and newlines; "Ada <ada@acme.test>" keeps the address. */
export function splitAddresses(text: string): string[] {
  return text
    .split(/[\s,;]+/)
    .map((s) => s.trim().replace(/^<|>$/g, "").replace(/^mailto:/i, ""))
    .filter(Boolean);
}

export interface AddResult {
  recipients: Recipient[];
  added: string[];
  duplicates: string[];
  bad: string[];
  overCap: string[];
}

/** Adds what is good, and names what is not: duplicates by address, the rest as not addresses, and anything over the cap. */
export function addAddresses(current: Recipient[], text: string, known: RecipientPick[] = [], cap: number = LIMITS.recipients): AddResult {
  const out: AddResult = { recipients: [...current], added: [], duplicates: [], bad: [], overCap: [] };
  const have = new Set(current.map((r) => r.address));
  for (const raw of splitAddresses(text)) {
    const address = raw.toLowerCase();
    if (!plausibleAddress(address)) {
      if (!out.bad.includes(raw)) out.bad.push(raw);
    } else if (have.has(address)) {
      if (!out.duplicates.includes(address)) out.duplicates.push(address);
    } else if (out.recipients.length >= cap) {
      out.overCap.push(address);
    } else {
      const pick = known.find((k) => k.address.toLowerCase() === address);
      out.recipients.push({ address, name: pick?.name ?? null, user_id: pick?.user_id ?? null });
      out.added.push(address);
      have.add(address);
    }
  }
  return out;
}

/** The sentences for what was not added (Validation → Recipients). Empty when everything went in. */
export function addMessages(r: Pick<AddResult, "duplicates" | "bad" | "overCap">, cap: number = LIMITS.recipients): string[] {
  const out = r.duplicates.map((a) => `<${a}> is already on the list.`);
  if (r.bad.length) out.push(`${r.bad.length === 1 ? "This is" : "These are"} not an email address, so ${r.bad.length === 1 ? "it was" : "they were"} not added: ${r.bad.join(", ")}.`);
  if (r.overCap.length) out.push(`A report goes to at most ${cap} addresses, so ${r.overCap.length === 1 ? "this one was" : "these were"} not added: ${r.overCap.join(", ")}. For more people, send it to a mailing list.`);
  return out;
}

// ---------------------------------------------------------------- step 3
/** Switching the cadence turns the old cadence word into the new one in a text, case kept (part 63). */
export function followCadence(text: string, from: Cadence, to: Cadence): { text: string; changed: boolean } {
  if (from === to) return { text, changed: false };
  const word = CADENCE_WORD[to];
  let changed = false;
  const next = text.replace(new RegExp(`\\b${from}\\b`, "gi"), (m) => {
    changed = true;
    if (m === m.toUpperCase()) return word.toUpperCase();
    if (m[0] === m[0]!.toUpperCase()) return word;
    return word.toLowerCase();
  });
  return { text: next, changed };
}

/** Changing the cadence: the days follow it, and so do the cadence words in the name and the subject. */
export function changeCadence(def: ReportDefinition, to: Cadence): { def: ReportDefinition; notice: string | null } {
  const from = def.schedule.cadence;
  if (from === to) return { def, notice: null };
  const name = followCadence(def.name, from, to);
  const subject = followCadence(def.subject, from, to);
  const weekdays = to === "weekly"
    ? [def.schedule.weekdays[0] ?? 1]
    : to === "daily" && def.schedule.weekdays.length <= 1 ? [1, 2, 3, 4, 5] : def.schedule.weekdays;
  const where = [name.changed && "the name", subject.changed && "the subject"].filter(Boolean) as string[];
  const notice = where.length ? `“${CADENCE_WORD[from]}” is now “${CADENCE_WORD[to]}” in ${listWords(where)}, to match the schedule.` : null;
  return { def: { ...def, name: name.text, subject: subject.text, schedule: { ...def.schedule, cadence: to, weekdays } }, notice };
}

// ---------------------------------------------------------------- the rules
/** The format rules (part 57): at most one sentence, on `formats`, or the "nothing ticked" one on `parts`. */
export function formatErrors(def: ReportDefinition): FieldErrors {
  const out: FieldErrors = {};
  if (!def.parts.length && !def.sheets.length) out.parts = MSG.nothing;
  if (!def.formats.pdf && !def.formats.xlsx) out.formats = MSG.noFormat;
  else if (def.sheets.length && !def.formats.xlsx) out.formats = MSG.sheetsNeedExcel;
  else if (def.formats.pdf && !def.parts.length && def.sheets.length) out.formats = MSG.pdfNeedsPart;
  return out;
}

/** Every check the form can make by itself, keyed as the server keys its fields. */
export function localErrors(def: ReportDefinition, options: ReportOptions | null): FieldErrors {
  const out: FieldErrors = { ...formatErrors(def) };
  if (def.mode === "companies") {
    if (!def.companies.length) out.companies = "Choose at least one company.";
    else if (def.companies.length > LIMITS.companies) out.companies = `A report covers at most ${LIMITS.companies} companies. This one has ${def.companies.length}.`;
    const picked = pickedPeople(def.companies);
    if (picked > LIMITS.pickedPeople) out.people = `A report has at most ${LIMITS.pickedPeople} picked people. This one has ${picked.toLocaleString("en-US")}.`;
    if (def.companies.some((c) => c.people !== "all" && c.people.length === 0)) out.people = "Tick at least one person, or choose All people.";
  } else {
    const wrong = def.sheets.filter((s) => COMPANY_ONLY.includes(s));
    if (wrong.includes("login_history")) out.sheets = MSG.loginOnlyCompanies;
    else if (wrong.length) out.sheets = `${listWords(wrong.map((s) => sheetName(s, options)))} ${wrong.length === 1 ? "is" : "are"} only for a report about chosen companies.`;
  }
  if (def.sheets.includes("login_history") && def.login.dates === "custom") {
    Object.assign(out, customDatesErrors(def.login.date_from, def.login.date_to, LIMITS.loginCustomMaxDays));
  }
  if (!def.recipients.length) out.recipients = "Add at least one email address.";
  else if (def.recipients.length > LIMITS.recipients) out.recipients = `A report goes to at most ${LIMITS.recipients} addresses. For more people, send it to a mailing list.`;
  def.recipients.forEach((r, i) => {
    if (!plausibleAddress(r.address)) out[`recipients.${i}`] = `<${r.address}> is not an email address.`;
  });
  const s = def.schedule;
  if (s.cadence === "daily" && !s.weekdays.length) out["schedule.weekdays"] = "Tick at least one day.";
  if (s.cadence === "weekly" && s.weekdays.length !== 1) out["schedule.weekdays"] = "Choose the day it goes out.";
  if (s.cadence === "monthly" && !(s.month_day >= 1 && s.month_day <= 31)) out["schedule.month_day"] = "Choose a day of the month.";
  const t = /^(\d{2}):(\d{2})$/.exec(s.time);
  if (!t || timeParts(s.time).minute % 15 !== 0 || Number(t[1]) > 23) out["schedule.time"] = "Choose a time on the quarter hour.";
  if (!def.name.trim()) out.name = "Give the report a name.";
  else if (def.name.trim().length > LIMITS.name) out.name = `The name is at most ${LIMITS.name} characters.`;
  if (def.subject.length > LIMITS.subject) out.subject = `The subject is at most ${LIMITS.subject} characters. The date and time are added after it.`;
  if (def.note.length > LIMITS.note) out.note = `The message is at most ${LIMITS.note} characters.`;
  return out;
}

/** The field errors in an API answer ({detail, code, fields}). */
export function fieldsOf(data: unknown): FieldErrors {
  if (!data || typeof data !== "object" || !("fields" in data)) return {};
  const f = (data as { fields: unknown }).fields;
  if (!f || typeof f !== "object") return {};
  return Object.fromEntries(Object.entries(f as Record<string, unknown>).filter(([, v]) => typeof v === "string")) as FieldErrors;
}

/** The step a set of errors sends the person to first. */
export function firstStep(errors: FieldErrors): Step | null {
  const steps = Object.keys(errors).map((k) => stepOfField(k));
  return steps.length ? (Math.min(...steps) as Step) : null;
}

export const errorsOfStep = (errors: FieldErrors, step: Step) => Object.entries(errors).filter(([k]) => stepOfField(k) === step);

/** The DOM id of the field an error key points at, so a message can take the person there. */
export function fieldDomId(key: string): string {
  if (key.startsWith("recipients")) return "rp-recipients";
  if (key === "people" || key === "companies") return "rp-companies";
  if (key === "parts" || key === "row_limit") return "rp-parts";
  if (key === "sheets") return "rp-sheets";
  if (key === "mode") return "rp-mode";
  if (key.startsWith("login.")) return `rp-${key.replace(".", "-")}`;
  if (key.startsWith("schedule.")) return `rp-${key.replace(".", "-")}`;
  return `rp-${key}`;
}

/** Is a step complete? Said in words beside the step, not only by a mark (Accessibility). */
export function stepDone(def: ReportDefinition, step: Step, options: ReportOptions | null): boolean {
  const errs = localErrors(def, options);
  if (step === 1) return !errs.parts && !errs.companies && !errs.people && !errs.sheets && !Object.keys(errs).some((k) => k.startsWith("login."));
  return errorsOfStep(errs, step).length === 0;
}

/** The save bar's status line (part 55). */
export function statusLine(isNew: boolean, dirty: boolean): string {
  if (dirty) return "You have unsaved changes.";
  return isNew ? "Nothing is sent until you save." : "No changes yet.";
}
