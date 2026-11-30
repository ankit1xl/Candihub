/* featureos:export-anywhere@1.0.1 */
import type { Column, Dataset, DateFormat, ExportSummary, Value } from "./types";

/** The wall-clock parts of an instant in a time zone, and that zone's offset at that instant. */
export function zoned(iso: string, timezone: string) {
  const d = new Date(iso);
  let zone = timezone;
  let parts: Intl.DateTimeFormatPart[];
  try {
    parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
    }).formatToParts(d);
  } catch {
    zone = "UTC";
    parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: "UTC", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
    }).formatToParts(d);
  }
  const get = (t: string) => Number(parts.find((p) => p.type === t)?.value ?? 0);
  const y = get("year"), mo = get("month"), da = get("day"), h = get("hour") % 24, mi = get("minute"), s = get("second");
  const offsetMin = Math.round((Date.UTC(y, mo - 1, da, h, mi, s) - Math.floor(d.getTime() / 1000) * 1000) / 60000);
  return { y, mo, da, h, mi, s, offsetMin, zone };
}

const p2 = (n: number) => String(n).padStart(2, "0");

function offsetText(min: number): string {
  const sign = min < 0 ? "-" : "+";
  const a = Math.abs(min);
  return `${sign}${p2(Math.floor(a / 60))}:${p2(a % 60)}`;
}

/** ISO 8601 with the exporter's offset: 2026-11-30T14:38:05+04:00 */
export function isoWithOffset(iso: string, timezone: string): string {
  const z = zoned(iso, timezone);
  return `${z.y}-${p2(z.mo)}-${p2(z.da)}T${p2(z.h)}:${p2(z.mi)}:${p2(z.s)}${offsetText(z.offsetMin)}`;
}

/** A date written as the chosen date format, in the exporter's time zone. */
export function formatDate(iso: string, fmt: DateFormat, timezone: string): string {
  if (fmt === "iso") return isoWithOffset(iso, timezone);
  const z = zoned(iso, timezone);
  const time = `${p2(z.h)}:${p2(z.mi)}`;
  return fmt === "dmy" ? `${p2(z.da)}/${p2(z.mo)}/${z.y} ${time}` : `${p2(z.mo)}/${p2(z.da)}/${z.y} ${time}`;
}

/** A date for reading (PDF, HTML): ISO without the "T" and the offset, to the minute; the zone is stated once nearby. */
export function readableDate(iso: string, fmt: DateFormat, timezone: string): string {
  return fmt === "iso" ? isoWithOffset(iso, timezone).slice(0, 16).replace("T", " ") : formatDate(iso, fmt, timezone);
}

/** The value as text for the text formats: full, never truncated; empty is empty; lists joined on "; ". */
export function asText(v: Value, col: Column, fmt: DateFormat, timezone: string): string {
  if (v === null || v === undefined) return "";
  if (Array.isArray(v)) return v.join("; ");
  if (col.type === "datetime" && typeof v === "string") return formatDate(v, fmt, timezone);
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number") return Number.isFinite(v) ? String(v) : "";
  return String(v);
}

/** A cell that a spreadsheet would run as a formula is written with a leading single quote. */
export function neutraliseFormula(s: string): string {
  return /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
}

export const isNumeric = (c: Column) => c.type === "int" || c.type === "number" || c.type === "percent";
export const alignRight = (c: Column) => isNumeric(c) || c.type === "datetime";

/** The filter summary as lines of "Label: value" (export-info.txt, -info.txt, comments, cover sheets). */
export function summaryPairs(s: ExportSummary, dateFormat: DateFormat): [string, string][] {
  const pairs: [string, string][] = [["Source", s.source], ["Scope", s.scope]];
  if (s.filters.length) for (const f of s.filters) pairs.push([`Filter: ${f.label}`, f.value]);
  else pairs.push(["Filters", "None"]);
  pairs.push(["Sort", s.sort], ["Rows", String(s.rows)], ["Columns", s.columns.join(", ")], ["Exported by", s.exportedBy],
    ["Exported at", `${formatDate(s.generatedAt, dateFormat === "iso" ? "iso" : dateFormat, s.timezone)} (${s.timezone})`],
    ["App version", `Candihub ${s.appVersion}`]);
  return pairs;
}

export function summaryText(ds: Dataset, dateFormat: DateFormat): string {
  return summaryPairs(ds.summary, dateFormat).map(([k, v]) => `${k}: ${v}`).join("\r\n") + "\r\n";
}

const CP1252: Record<number, number> = {
  0x20ac: 0x80, 0x201a: 0x82, 0x0192: 0x83, 0x201e: 0x84, 0x2026: 0x85, 0x2020: 0x86, 0x2021: 0x87, 0x02c6: 0x88, 0x2030: 0x89,
  0x0160: 0x8a, 0x2039: 0x8b, 0x0152: 0x8c, 0x017d: 0x8e, 0x2018: 0x91, 0x2019: 0x92, 0x201c: 0x93, 0x201d: 0x94, 0x2022: 0x95,
  0x2013: 0x96, 0x2014: 0x97, 0x02dc: 0x98, 0x2122: 0x99, 0x0161: 0x9a, 0x203a: 0x9b, 0x0153: 0x9c, 0x017e: 0x9e, 0x0178: 0x9f,
};

/** Windows-1252, for systems that cannot read UTF-8; a character it cannot hold becomes "?". */
export function encodeWindows1252(text: string): Uint8Array {
  const out = new Uint8Array(text.length);
  let n = 0;
  for (const ch of text) {
    const c = ch.codePointAt(0)!;
    out[n++] = c < 0x80 || (c >= 0xa0 && c <= 0xff) ? c : CP1252[c] ?? 0x3f;
  }
  return out.slice(0, n);
}

export function encodeText(text: string, encoding: "utf-8-bom" | "utf-8" | "windows-1252" = "utf-8"): Uint8Array {
  if (encoding === "windows-1252") return encodeWindows1252(text);
  const body = new TextEncoder().encode(text);
  if (encoding === "utf-8") return body;
  const out = new Uint8Array(body.length + 3);
  out.set([0xef, 0xbb, 0xbf]);
  out.set(body, 3);
  return out;
}
