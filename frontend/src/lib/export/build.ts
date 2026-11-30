/* featureos:export-anywhere@1.0.1 */
/** The one builder. Export downloads what it returns; the preview reads what it returns. Nothing else makes files. */
import { BUNDLE_FORMATS, FORMAT, fileStem } from "./formats";
import type { BuiltFile, Dataset, ExportOptions, FormatKey } from "./types";
import { delimited, html, json, markdown, ndjson, sql, xml } from "./builders/text";
import { summaryText } from "./values";
import { loadBrand } from "./brand";

export const EMPTY_BUNDLE = "Pick at least one format for the archive";

/** Formats whose file has no place for the filter summary: when zipped it travels as a sibling -info.txt. */
const NO_SUMMARY_PLACE: FormatKey[] = ["csv", "tsv", "json", "ndjson", "parquet"];

async function bytesFor(ds: Dataset, format: Exclude<FormatKey, "zip">, opts: ExportOptions): Promise<Uint8Array> {
  switch (format) {
    case "csv": return delimited(ds, opts, false);
    case "tsv": return delimited(ds, opts, true);
    case "json": return json(ds);
    case "ndjson": return ndjson(ds);
    case "xml": return xml(ds, opts);
    case "html": return html(ds, opts, await loadBrand());
    case "md": return markdown(ds, opts);
    case "sql": return sql(ds, opts);
    case "xlsx": return (await import("./builders/xlsx")).xlsx(ds, opts);
    case "pdf": return (await import("./builders/pdf")).pdf(ds, opts);
    case "parquet": return (await import("./builders/parquet")).parquet(ds, opts);
  }
}

async function zip(entries: Record<string, Uint8Array>, when: string): Promise<Uint8Array> {
  const { zipSync } = await import("fflate");
  const mtime = new Date(Math.max(new Date(when).getTime(), Date.UTC(1980, 0, 2)));
  // Fixed timestamps and order: the same export twice is the same archive, byte for byte
  return zipSync(Object.fromEntries(Object.entries(entries).map(([n, b]) => [n, [b, { mtime }]])), { level: 6 });
}

export async function buildFile(ds: Dataset, format: FormatKey, opts: ExportOptions, selection = false): Promise<BuiltFile> {
  const stem = fileStem(ds.source.slug, ds.summary.generatedAt, ds.summary.timezone, selection);
  if (format === "zip") {
    const chosen = BUNDLE_FORMATS.filter((f) => opts.bundle.includes(f));
    if (!chosen.length) throw new Error(EMPTY_BUNDLE);
    const entries: Record<string, Uint8Array> = {};
    for (const f of chosen) entries[`${stem}.${FORMAT[f].ext}`] = await bytesFor(ds, f, { ...opts, compress: false });
    entries["export-info.txt"] = new TextEncoder().encode(summaryText(ds, opts.dateFormat));
    return { bytes: await zip(entries, ds.summary.generatedAt), filename: `${stem}.zip`, mime: FORMAT.zip.mime, format: "zip", inner: "zip" };
  }
  const bytes = await bytesFor(ds, format, opts);
  const name = `${stem}.${FORMAT[format].ext}`;
  if (!opts.compress) return { bytes, filename: name, mime: FORMAT[format].mime, format, inner: format };
  const entries: Record<string, Uint8Array> = { [name]: bytes };
  if (opts.cover && NO_SUMMARY_PLACE.includes(format)) entries[`${stem}-info.txt`] = new TextEncoder().encode(summaryText(ds, opts.dateFormat));
  return { bytes: await zip(entries, ds.summary.generatedAt), filename: `${stem}.zip`, mime: FORMAT.zip.mime, format: "zip", inner: format };
}
