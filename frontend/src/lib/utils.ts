import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatMonths(m: number | null | undefined): string {
  if (m === null || m === undefined) return "Unknown";
  const y = Math.floor(m / 12);
  const mo = m % 12;
  if (!y) return `${mo} mo`;
  return mo ? `${y} yr ${mo} mo` : `${y} yr${y === 1 ? "" : "s"}`;
}

export function formatDate(s: string | null | undefined, withTime = false): string {
  if (!s) return "No date";
  const d = new Date(s);
  return withTime
    ? d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
    : d.toLocaleDateString(undefined, { dateStyle: "medium" });
}

/** "Nov 21 to 23, 2026", or one date when both fall on the same day, in the reader's time zone (``timeZone`` for tests). */
export function formatDateRange(from: string, until?: string | null, locale?: string, timeZone?: string): string {
  const a = new Date(from);
  const b = until ? new Date(until) : a;
  if (Number.isNaN(a.getTime())) return "No date";
  const f = new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeZone });
  if (Number.isNaN(b.getTime())) return f.format(a);
  const [lo, hi] = a <= b ? [a, b] : [b, a];
  // The browser's own range, with the dash between the two ends spelled "to".
  if (typeof f.formatRangeToParts === "function") {
    return f.formatRangeToParts(lo, hi)
      .map((p) => (p.type === "literal" && p.source === "shared" && /^\s*[–—-]\s*$/.test(p.value) ? " to " : p.value))
      .join("");
  }
  const x = f.format(lo), y = f.format(hi);
  return x === y ? x : `${x} to ${y}`;
}

export function formatMonthYear(s: string | null | undefined): string {
  if (!s) return "?";
  const d = new Date(s);
  return d.toLocaleDateString(undefined, { month: "short", year: "numeric" });
}

export function relativeTime(s: string | null | undefined): string {
  if (!s) return "Unknown";
  const diff = (Date.now() - new Date(s).getTime()) / 1000;
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
  if (diff < 86400 * 30) return `${Math.floor(diff / 86400)} d ago`;
  return formatDate(s);
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function initials(name: string | null | undefined): string {
  if (!name) return "?";
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join("");
}
