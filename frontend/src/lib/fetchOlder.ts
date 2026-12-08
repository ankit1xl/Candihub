/* "Fetch older CVs": the rules and the words shared by the dialog and the progress strip on the Pipeline page. */
import type { Mailbox, MailFetch } from "./types";
import { formatDateRange } from "./utils";

export const FETCH_MAX = 2000;
export const FETCH_PRESETS = [50, 100, 250, 500, 1000, 2000] as const;
export const FETCH_DEFAULT = 100;

export const isActive = (f: Pick<MailFetch, "status">) => f.status === "queued" || f.status === "running";

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
}

/** The number typed in the dialog: a whole number from 1 to 2,000, else null. */
export function parseCount(text: string): number | null {
  const t = text.trim();
  if (!/^\d+$/.test(t)) return null;
  const n = Number(t);
  return n >= 1 && n <= FETCH_MAX ? n : null;
}

/** Why older e-mails cannot be fetched from this inbox now, or null when they can. */
export function fetchBlocker(m: Mailbox, fetches: readonly MailFetch[]): string | null {
  if (!m.connected) return m.status === "reauth_required" ? "Needs to be reconnected" : "Not connected";
  if (!m.enabled) return "Switched off in Settings → Gmail";
  if (fetches.some((f) => f.mailbox_id === m.id && isActive(f))) return "Fetching now";
  return null;
}

/** The inbox to preselect: the one asked for if it can be fetched from, else the first that can. */
export function defaultMailbox(mailboxes: readonly Mailbox[], fetches: readonly MailFetch[], wanted?: number | null): number | null {
  const free = mailboxes.filter((m) => !fetchBlocker(m, fetches));
  if (wanted != null && mailboxes.some((m) => m.id === wanted)) return wanted;
  return (free[0] ?? mailboxes[0])?.id ?? null;
}

/** The headline of one fetch in the strip. */
export function fetchTitle(f: MailFetch, name: string): string {
  switch (f.status) {
    case "queued":
    case "running":
      return `Fetching older e-mails from ${name}`;
    case "completed":
      return f.checked === 0 && f.exhausted ? `No older e-mails left in ${name}` : `Fetched older e-mails from ${name}`;
    case "cancelled":
      return `Stopped fetching older e-mails from ${name}`;
    default:
      return `Fetching older e-mails from ${name} stopped`;
  }
}

/** The counts of one fetch: "40 of 100 e-mails checked · 6 new CVs · 2 already on file". */
export function fetchCounts(f: MailFetch): string {
  if (f.status === "queued" && f.checked === 0) return `Waiting to start · ${plural(f.requested, "e-mail")} to check`;
  const parts = [isActive(f) || f.status === "cancelled"
    ? `${f.checked.toLocaleString("en-US")} of ${plural(f.requested, "e-mail")} checked`
    : `${plural(f.checked, "e-mail")} checked`];
  if (f.checked > 0 || f.imported > 0) parts.push(plural(f.imported, "new CV"));
  if (f.duplicates) parts.push(`${f.duplicates.toLocaleString("en-US")} already on file`);
  if (f.no_cv) parts.push(`${f.no_cv.toLocaleString("en-US")} without a CV`);
  if (f.failed) parts.push(`${f.failed.toLocaleString("en-US")} could not be read`);
  if (f.status === "completed" && f.exhausted && f.checked > 0) parts.push("no older e-mails left");
  return parts.join(" · ");
}

/** The dates of the e-mails a fetch checked: "E-mails received Nov 21 to 23, 2026" (so far, while it runs). Null
 * before the first e-mail is checked. ``locale`` and ``timeZone`` are for tests; the reader's own are the default. */
export function fetchRange(f: Pick<MailFetch, "oldest" | "newest">, locale?: string, timeZone?: string): string | null {
  if (!f.oldest) return null;
  return `E-mails received ${formatDateRange(f.oldest, f.newest, locale, timeZone)}`;
}

/** Share of the requested e-mails checked, 0 to 100. */
export function fetchProgress(f: MailFetch): number {
  if (f.status === "completed") return 100;
  return f.requested > 0 ? Math.min(100, Math.round((f.checked / f.requested) * 100)) : 0;
}
