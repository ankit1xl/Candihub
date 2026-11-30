/* featureos:export-anywhere@1.0.1 */
/** Excel with ExcelJS: numbers and dates as typed cells, a shaded bold frozen header with filters, fitted widths,
 *  long text wrapped inside its column, and a first sheet called "Export info" with the Candihub logo, the title
 *  and the filter summary. */
import type { Column, Dataset, DateFormat, ExportOptions, Value } from "../types";
import { summaryPairs, zoned } from "../values";
import { BRAND_NAME, base64 as toBase64, loadBrand } from "../brand";

const HEAD_FILL = { type: "pattern" as const, pattern: "solid" as const, fgColor: { argb: "FFEFF3F5" } };
const HEAD_RULE = { bottom: { style: "thin" as const, color: { argb: "FFC2C7CF" } } };
const WRAP_AT = 60; // characters: a column this wide wraps its text instead of running past the edge

type ExcelJSModule = typeof import("exceljs");

async function loadExcelJS(): Promise<ExcelJSModule> {
  const mod = (await import("exceljs")) as unknown as ExcelJSModule & { default?: ExcelJSModule };
  return mod.default ?? mod;
}

const DATE_FMT: Record<DateFormat, string> = { iso: "yyyy-mm-dd hh:mm:ss", dmy: "dd/mm/yyyy hh:mm", mdy: "mm/dd/yyyy hh:mm" };

/** Sheet names: at most 31 characters, none of [ ] : * ? / \, unique in the workbook. */
export function sheetName(name: string, taken: Set<string>): string {
  const base = (name.replace(/[[\]:*?/\\]/g, "").replace(/^'+|'+$/g, "").trim() || "Sheet").slice(0, 31);
  let n = base;
  for (let i = 2; taken.has(n.toLowerCase()); i++) n = `${base.slice(0, 31 - String(i).length - 1)} ${i}`;
  taken.add(n.toLowerCase());
  return n;
}

/** Excel stores wall-clock time: write the instant as the exporter's local time. */
function excelDate(iso: string, tz: string): Date {
  const z = zoned(iso, tz);
  return new Date(Date.UTC(z.y, z.mo - 1, z.da, z.h, z.mi, z.s));
}

function cellValue(v: Value, c: Column, tz: string): string | number | boolean | Date | null {
  if (v === null || v === undefined) return null;
  if (Array.isArray(v)) return v.join("; ");
  if (c.type === "datetime" && typeof v === "string") return excelDate(v, tz);
  if (c.type === "id") return String(v); // identifiers stay text, so a leading zero survives
  return v;
}

function displayLength(v: Value, c: Column): number {
  if (v === null || v === undefined) return 0;
  if (c.type === "datetime") return 19;
  return (Array.isArray(v) ? v.join("; ") : String(v)).split(/\r?\n/).reduce((m, l) => Math.max(m, l.length), 0);
}

export async function xlsx(ds: Dataset, opts: ExportOptions): Promise<Uint8Array> {
  const ExcelJS = await loadExcelJS();
  const wb = new ExcelJS.Workbook();
  wb.creator = "Candihub";
  wb.created = new Date(ds.summary.generatedAt);
  const tz = ds.summary.timezone;
  const taken = new Set<string>();

  if (opts.cover) {
    const info = wb.addWorksheet(sheetName("Export info", taken), { views: [{ showGridLines: false }] });
    info.columns = [{ key: "k", width: 20 }, { key: "v", width: 90 }];
    // Row 1: the logo; row 2: the title; then the summary as a two-column table
    const brand = await loadBrand();
    info.getRow(1).height = 34;
    let x = 0;
    if (brand?.icon) {
      const id = wb.addImage({ base64: toBase64(brand.icon), extension: "png" });
      info.addImage(id, { tl: { col: 0.1, row: 0.15 }, ext: { width: 34, height: 34 }, editAs: "absolute" });
      x = 46;
    }
    if (brand?.wordmark) {
      const id = wb.addImage({ base64: toBase64(brand.wordmark.png), extension: "png" });
      const h = 22;
      // Column A is 20 characters (about 145px) wide: a fraction of it puts the wordmark just right of the icon
      info.addImage(id, { tl: { col: 0.07 + x / 145, row: 0.3 }, ext: { width: (brand.wordmark.width / brand.wordmark.height) * h, height: h }, editAs: "absolute" });
    } else {
      info.getCell("A1").value = BRAND_NAME;
      info.getCell("A1").font = { bold: true, size: 16, color: { argb: "FF062653" } };
      if (x) info.getCell("A1").alignment = { indent: 5, vertical: "middle" };
    }
    info.getCell("A2").value = ds.source.name;
    info.getCell("A2").font = { bold: true, size: 14 };
    info.getRow(2).height = 22;
    const head = info.getRow(3);
    head.values = ["Field", "Value"];
    head.font = { bold: true };
    head.eachCell((c) => {
      c.fill = HEAD_FILL;
      c.border = HEAD_RULE;
    });
    for (const [k, v] of summaryPairs(ds.summary, opts.dateFormat)) {
      const row = info.addRow([k, v]);
      row.getCell(1).font = { bold: true };
      row.getCell(2).alignment = { wrapText: true, vertical: "top" };
      row.getCell(1).alignment = { vertical: "top" };
    }
  }

  const groupIndex = opts.sheetPerGroup && ds.groupBy ? ds.columns.findIndex((c) => c.key === ds.groupBy) : -1;
  const groups = new Map<string, Value[][]>();
  if (groupIndex >= 0) {
    for (const r of ds.rows) {
      const key = String(r[groupIndex] ?? "None") || "None";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(r);
    }
  } else groups.set(ds.source.name, ds.rows);
  if (groups.size === 0) groups.set(ds.source.name, []);

  for (const [name, rows] of groups) {
    const ws = wb.addWorksheet(sheetName(name, taken));
    const widths = ds.columns.map((c, i) => Math.min(60, Math.max(8, c.label.length + 2, ...rows.slice(0, 5000).map((r) => displayLength(r[i] ?? null, c) + 1))));
    ws.columns = ds.columns.map((c, i) => {
      const wraps = (c.type === "text" || c.type === "list") && widths[i]! >= WRAP_AT;
      const numFmt = c.type === "datetime" ? DATE_FMT[opts.dateFormat] : c.type === "percent" ? "0.0%" : c.type === "number" ? "0.0##" : undefined;
      return {
        header: c.label, key: c.key, width: widths[i],
        style: { ...(numFmt ? { numFmt } : {}), alignment: { vertical: "top" as const, ...(wraps ? { wrapText: true } : {}) } },
      };
    });
    for (const r of rows) ws.addRow(ds.columns.map((c, i) => cellValue(r[i] ?? null, c, tz)));
    const header = ws.getRow(1);
    header.font = { bold: true };
    header.height = 20;
    ds.columns.forEach((c, i) => {
      const cell = header.getCell(i + 1);
      cell.fill = HEAD_FILL;
      cell.border = HEAD_RULE;
      cell.alignment = { vertical: "middle", wrapText: true, ...(c.type !== "text" && c.type !== "id" && c.type !== "list" ? { horizontal: "right" as const } : {}) };
    });
    ws.views = [{ state: "frozen", ySplit: 1 }];
    if (ds.columns.length) ws.autoFilter = { from: { row: 1, column: 1 }, to: { row: Math.max(1, rows.length + 1), column: ds.columns.length } };
  }

  const buf = await wb.xlsx.writeBuffer();
  return new Uint8Array(buf as ArrayBuffer);
}

