/* featureos:export-anywhere@1.0.1 */
/** The text formats. Every one starts from the same Dataset; none truncates a value. */
import type { Column, Dataset, ExportOptions, Value } from "../types";
import { alignRight, asText, encodeText, formatDate, isNumeric, isoWithOffset, neutraliseFormula, readableDate, summaryPairs } from "../values";
import { BRAND_NAME, BRAND_NAVY, BRAND_TEAL, base64, inlineWordmark, type Brand } from "../brand";

const DELIMS = { comma: ",", semicolon: ";", tab: "\t", pipe: "|" } as const;

/* ---------------------------------------------------------------- CSV and TSV (RFC 4180) */
export function delimited(ds: Dataset, opts: ExportOptions, tsv: boolean): Uint8Array {
  const d = tsv ? "\t" : DELIMS[opts.delimiter];
  const tz = ds.summary.timezone;
  const cell = (s: string) => {
    const safe = neutraliseFormula(s);
    return safe.includes(d) || /["\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
  };
  const lines = [ds.columns.map((c) => cell(c.label)).join(d)];
  for (const r of ds.rows) lines.push(ds.columns.map((c, i) => cell(asText(r[i] ?? null, c, opts.dateFormat, tz))).join(d));
  return encodeText(lines.join("\r\n") + "\r\n", opts.encoding);
}

/* ---------------------------------------------------------------- JSON and NDJSON */
function jsonValue(v: Value, c: Column, tz: string): unknown {
  if (v === null || v === undefined) return null;
  if (c.type === "datetime" && typeof v === "string") return isoWithOffset(v, tz);
  return v; // numbers, booleans and lists stay typed
}

function objects(ds: Dataset) {
  const tz = ds.summary.timezone;
  return ds.rows.map((r) => Object.fromEntries(ds.columns.map((c, i) => [c.label, jsonValue(r[i] ?? null, c, tz)])));
}

export function json(ds: Dataset): Uint8Array {
  return new TextEncoder().encode(JSON.stringify(objects(ds), null, 2) + "\n");
}

export function ndjson(ds: Dataset): Uint8Array {
  return new TextEncoder().encode(objects(ds).map((o) => JSON.stringify(o)).join("\n") + (ds.rows.length ? "\n" : ""));
}

/* ---------------------------------------------------------------- XML */
const xmlEscape = (s: string) =>
  s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&apos;")
    // characters XML 1.0 cannot carry at all
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, "");

/** A valid element name for a label: letters, digits, _ - . ; must not start with a digit or "xml". */
export function elementName(label: string): string {
  let n = label.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[^A-Za-z0-9_.-]+/g, "_").replace(/^_+|_+$/g, "");
  if (!n || /^[0-9.-]/.test(n) || /^xml/i.test(n)) n = `_${n}`;
  return n;
}

export function xml(ds: Dataset, opts: ExportOptions): Uint8Array {
  const tz = ds.summary.timezone;
  const names = ds.columns.map((c) => elementName(c.label));
  const out = ['<?xml version="1.0" encoding="UTF-8"?>'];
  if (opts.cover) out.push(`<!--\n${summaryPairs(ds.summary, opts.dateFormat).map(([k, v]) => `  ${k}: ${v}`.replace(/--/g, "- -")).join("\n")}\n-->`);
  out.push(`<export source="${xmlEscape(ds.source.name)}" rows="${ds.rows.length}">`);
  for (const r of ds.rows) {
    out.push("  <row>");
    ds.columns.forEach((c, i) => {
      const v = r[i] ?? null;
      const attr = names[i] !== c.label ? ` label="${xmlEscape(c.label)}"` : "";
      if (v === null) out.push(`    <${names[i]}${attr}/>`);
      else out.push(`    <${names[i]}${attr}>${xmlEscape(c.type === "datetime" && typeof v === "string" ? isoWithOffset(v, tz) : asText(v, c, "iso", tz))}</${names[i]}>`);
    });
    out.push("  </row>");
  }
  out.push("</export>");
  return new TextEncoder().encode(out.join("\n") + "\n");
}

/* ---------------------------------------------------------------- HTML (self-contained) */
const htmlEscape = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

export function html(ds: Dataset, opts: ExportOptions, brand: Brand | null = null): Uint8Array {
  const tz = ds.summary.timezone;
  const logo = `${brand?.icon ? `<img class="mark" src="data:image/png;base64,${base64(brand.icon)}" alt="" width="28" height="28">` : ""}${
    brand?.wordmarkSvg ? inlineWordmark(brand.wordmarkSvg, 20) : `<span class="name">${BRAND_NAME}</span>`}`;
  // A page is read, like a PDF: dates without the "T" and the offset (the zone is in the summary)
  const cellText = (v: Value, c: Column) => (c.type === "datetime" && typeof v === "string" ? readableDate(v, opts.dateFormat, tz) : asText(v, c, opts.dateFormat, tz));
  const head = ds.columns.map((c) => `<th scope="col"${alignRight(c) ? ' class="r"' : ""}>${htmlEscape(c.label)}</th>`).join("");
  const body = ds.rows.map((r) => `<tr>${ds.columns.map((c, i) =>
    `<td${alignRight(c) ? ' class="r"' : ""}>${htmlEscape(cellText(r[i] ?? null, c)).replace(/\r?\n/g, "<br>")}</td>`).join("")}</tr>`).join("\n");
  const info = opts.cover
    ? `<dl class="info">${summaryPairs(ds.summary, opts.dateFormat).map(([k, v]) => `<dt>${htmlEscape(k)}</dt><dd>${htmlEscape(v)}</dd>`).join("")}</dl>`
    : "";
  const doc = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${htmlEscape(ds.source.name)}</title>
<style>
body{font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#111418;background:#fff;margin:24px}
.brand{display:flex;align-items:center;gap:10px;padding:0 0 12px;margin:0 0 18px;border-bottom:2px solid ${BRAND_TEAL}}
.brand .name{font-weight:700;font-size:18px;color:${BRAND_NAVY}}
.brand .wordmark{height:20px;width:auto}
h1{font-size:20px;font-weight:600;margin:0 0 12px}
.info{display:grid;grid-template-columns:max-content 1fr;gap:2px 16px;margin:0 0 20px;color:#5c6169;font-size:13px}
.info dt{font-weight:600;color:#111418}.info dd{margin:0;overflow-wrap:anywhere}
table{border-collapse:collapse;width:100%}
caption{text-align:left;font-weight:600;padding:0 0 8px}
th,td{border:1px solid #e2e4e8;padding:6px 8px;text-align:left;vertical-align:top;overflow-wrap:break-word;word-break:normal}
td{min-width:4em;max-width:32em}
th{background:#eff3f5;font-weight:600;position:sticky;top:0;border-bottom:1px solid #c2c7cf}
tbody tr:nth-child(even) td{background:#f9fafb}
.r{text-align:right;font-variant-numeric:tabular-nums}
td.r{white-space:nowrap}
thead{display:table-header-group}
tr{break-inside:avoid}
footer{margin-top:16px;color:#5c6169;font-size:12px}
@media print{body{margin:0}th{position:static;background:#eff3f5 !important;-webkit-print-color-adjust:exact;print-color-adjust:exact}}
</style>
</head>
<body>
<header class="brand">${logo}</header>
<h1>${htmlEscape(ds.source.name)}</h1>
${info}
<table>
<caption>${htmlEscape(ds.source.name)}: ${ds.rows.length} row${ds.rows.length === 1 ? "" : "s"}</caption>
<thead><tr>${head}</tr></thead>
<tbody>
${body}
</tbody>
</table>
<footer>Exported from ${BRAND_NAME} by ${htmlEscape(ds.summary.exportedBy)}</footer>
</body>
</html>
`;
  return new TextEncoder().encode(doc);
}

/* ---------------------------------------------------------------- Markdown (GitHub table) */
export function mdEscape(s: string): string {
  return s.replace(/\\/g, "\\\\").replace(/\|/g, "\\|").replace(/`/g, "\\`").replace(/\r?\n/g, "<br>");
}

export function markdown(ds: Dataset, opts: ExportOptions): Uint8Array {
  const tz = ds.summary.timezone;
  const cells = ds.rows.map((r) => ds.columns.map((c, i) => mdEscape(asText(r[i] ?? null, c, opts.dateFormat, tz))));
  const heads = ds.columns.map((c) => mdEscape(c.label));
  const width = ds.columns.map((_, i) => Math.max(3, heads[i]!.length, ...cells.map((r) => r[i]!.length)));
  const pad = (s: string, i: number) => (alignRight(ds.columns[i]!) ? s.padStart(width[i]!) : s.padEnd(width[i]!));
  const line = (row: string[]) => `| ${row.map(pad).join(" | ")} |`;
  const rule = `| ${ds.columns.map((c, i) => (alignRight(c) ? "-".repeat(width[i]! - 1) + ":" : "-".repeat(width[i]!))).join(" | ")} |`;
  const out = [`# ${mdEscape(ds.source.name)}`, ""];
  if (opts.cover) {
    for (const [k, v] of summaryPairs(ds.summary, opts.dateFormat)) out.push(`- **${mdEscape(k)}:** ${mdEscape(v)}`);
    out.push("");
  }
  out.push(line(heads), rule, ...cells.map(line));
  return new TextEncoder().encode(out.join("\n") + "\n");
}

/* ---------------------------------------------------------------- SQL (PostgreSQL) */
export const sqlIdent = (s: string) => `"${s.replace(/"/g, '""')}"`;
const sqlString = (s: string) => `'${s.replace(/'/g, "''").replace(/\u0000/g, "")}'`;
const SQL_TYPE: Record<Column["type"], string> = {
  text: "TEXT", id: "TEXT", list: "TEXT", int: "BIGINT", number: "DOUBLE PRECISION", percent: "DOUBLE PRECISION",
  datetime: "TIMESTAMPTZ", bool: "BOOLEAN",
};

export const SQL_BATCH = 500;

export function sql(ds: Dataset, opts: ExportOptions): Uint8Array {
  const tz = ds.summary.timezone;
  const table = sqlIdent(ds.source.slug.replace(/-/g, "_"));
  const out: string[] = [];
  if (opts.cover) for (const [k, v] of summaryPairs(ds.summary, opts.dateFormat)) out.push(`-- ${k}: ${v.replace(/[\r\n]+/g, " ")}`);
  out.push("-- PostgreSQL", "BEGIN;", "", `CREATE TABLE ${table} (`,
    ds.columns.map((c, i) => `  ${sqlIdent(c.key)} ${SQL_TYPE[c.type]}${i < ds.columns.length - 1 ? "," : ""}`).join("\n"), ");", "");
  const lit = (v: Value, c: Column) => {
    if (v === null || v === undefined) return "NULL";
    if (typeof v === "boolean") return v ? "TRUE" : "FALSE";
    if (typeof v === "number") return Number.isFinite(v) ? String(v) : "NULL";
    if (c.type === "datetime" && typeof v === "string") return sqlString(isoWithOffset(v, tz));
    return sqlString(Array.isArray(v) ? v.join("; ") : String(v));
  };
  const cols = ds.columns.map((c) => sqlIdent(c.key)).join(", ");
  for (let i = 0; i < ds.rows.length; i += SQL_BATCH) {
    const chunk = ds.rows.slice(i, i + SQL_BATCH);
    out.push(`INSERT INTO ${table} (${cols}) VALUES`);
    out.push(chunk.map((r, j) => `  (${ds.columns.map((c, k) => lit(r[k] ?? null, c)).join(", ")})${j < chunk.length - 1 ? "," : ";"}`).join("\n"));
    out.push("");
  }
  out.push("COMMIT;");
  return new TextEncoder().encode(out.join("\n") + "\n");
}

export { formatDate, isNumeric };
