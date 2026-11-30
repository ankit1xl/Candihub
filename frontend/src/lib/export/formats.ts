/* featureos:export-anywhere@1.0.1 */
import type { BundleFormat, ExportOptions, FormatKey } from "./types";

export interface FormatInfo {
  key: FormatKey;
  label: string; // exactly as the spec names it
  tag: string; // the label inside the file icon
  ext: string;
  mime: string;
  factor: number; // bytes per cell relative to 14, for the size estimate
  /** "What you will get": this format's promises, restated in the dialog. */
  promises: string[];
}

export const FORMATS: FormatInfo[] = [
  { key: "xlsx", label: "Excel", tag: "XLS", ext: "xlsx", mime: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", factor: 0.6,
    promises: ["Numbers and dates as real cells, so columns sort and sum", "Bold header row, frozen, with filters", "Column widths fitted to the content", "The filter summary on a first sheet, Export info"] },
  { key: "csv", label: "CSV", tag: "CSV", ext: "csv", mime: "text/csv", factor: 1,
    promises: ["RFC 4180 quoting; line breaks inside a value are kept", "UTF-8 with a BOM, so Excel shows accents correctly", "Values starting with = + - @ cannot run as formulas", "Raw numbers, no thousands separators"] },
  { key: "tsv", label: "TSV", tag: "TSV", ext: "tsv", mime: "text/tab-separated-values", factor: 1,
    promises: ["Tab between values, quoting where needed", "UTF-8 with a BOM by default", "Values starting with = + - @ cannot run as formulas"] },
  { key: "json", label: "JSON", tag: "{ }", ext: "json", mime: "application/json", factor: 2.2,
    promises: ["One array of objects, keys in the column order", "Numbers and true/false typed; empty is null", "Dates in ISO 8601 with their offset"] },
  { key: "ndjson", label: "NDJSON", tag: "NDJ", ext: "ndjson", mime: "application/x-ndjson", factor: 2,
    promises: ["One whole JSON object per line, for streaming", "Typed values; empty is null"] },
  { key: "xml", label: "XML", tag: "</>", ext: "xml", mime: "application/xml", factor: 3,
    promises: ["One <row> per record, declared UTF-8", "Values escaped; labels kept as attributes when renamed"] },
  { key: "pdf", label: "PDF", tag: "PDF", ext: "pdf", mime: "application/pdf", factor: 1.6,
    promises: ["Header row repeated on every page", "Landscape when the table is too wide for portrait", "Text left, numbers and dates right; long values wrap", "Title, filter summary and Page n of m on every page"] },
  { key: "html", label: "HTML", tag: "<h>", ext: "html", mime: "text/html", factor: 2.5,
    promises: ["One self-contained file, nothing fetched", "A real table with caption and headers, pasteable into a spreadsheet", "Prints with the header repeated"] },
  { key: "md", label: "Markdown", tag: "MD", ext: "md", mime: "text/markdown", factor: 1.3,
    promises: ["A GitHub table, aligned by column type", "Pipes, backticks and line breaks escaped", "Padded so the raw file reads well"] },
  { key: "sql", label: "SQL", tag: "SQL", ext: "sql", mime: "application/sql", factor: 2,
    promises: ["PostgreSQL: CREATE TABLE with typed columns, then INSERTs", "Identifiers quoted, strings escaped", "Inserts batched in 500s so large files import"] },
  { key: "parquet", label: "Parquet", tag: "PQ", ext: "parquet", mime: "application/vnd.apache.parquet", factor: 0.4,
    promises: ["A typed schema: INT64, DOUBLE, BOOLEAN, UTF8, TIMESTAMP(MICROS, UTC)", "Empty is a real null", "Field names as columns, screen labels in the metadata"] },
  { key: "zip", label: "All (zip)", tag: "ZIP", ext: "zip", mime: "application/zip", factor: 1,
    promises: ["The same rows once per ticked format, each by its own rules", "export-info.txt with the full filter summary", "Everything at the top of the archive, no folders"] },
];

export const FORMAT: Record<FormatKey, FormatInfo> = Object.fromEntries(FORMATS.map((f) => [f.key, f])) as Record<FormatKey, FormatInfo>;

export const BUNDLE_FORMATS: BundleFormat[] = ["xlsx", "csv", "json", "pdf"];

/** Which options a format understands. An option that does not apply is not shown. */
export function optionsFor(format: FormatKey) {
  return {
    delimiter: format === "csv",
    encoding: format === "csv" || format === "tsv",
    dateFormat: format !== "parquet",
    orientation: format === "pdf",
    sheetPerGroup: format === "xlsx",
    compression: format === "parquet",
    bundle: format === "zip",
    compress: format !== "zip",
    cover: true,
  };
}

/** About how big the file will be: rows × columns × 14 bytes × the format's factor, and 0.35 when zipped. */
export function estimateBytes(rows: number, columns: number, format: FormatKey, options: ExportOptions): number {
  const cells = Math.max(0, rows) * Math.max(0, columns) * 14;
  if (format === "zip") {
    const sum = options.bundle.reduce((a, b) => a + FORMAT[b].factor, 0);
    return Math.round(cells * sum * 0.35);
  }
  const base = cells * FORMAT[format].factor;
  return Math.round(options.compress ? base * 0.35 : base);
}

export function formatBytesShort(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(n < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

/** `<source-slug>-<YYYY-MM-DD>[-selection].<ext>` in the exporter's own calendar date. */
export function fileStem(slug: string, generatedAt: string, timezone: string, selection: boolean): string {
  const d = new Date(generatedAt);
  let day: string;
  try {
    day = new Intl.DateTimeFormat("en-CA", { timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
  } catch {
    day = d.toISOString().slice(0, 10);
  }
  const clean = slug.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "export";
  return `${clean}-${day}${selection ? "-selection" : ""}`;
}
