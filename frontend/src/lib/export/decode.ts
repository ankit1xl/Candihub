/* featureos:export-anywhere@1.0.1 */
/** The preview's reading of a built file. Everything here starts from the file's bytes, never from the rows, so
 *  what the preview shows is what the file holds. Capped at 200 rows and 2 MB of text; PDFs are drawn by pdf.js. */
import type { Encoding, FormatKey } from "./types";
import { base64 } from "./brand";

export const CAP_ROWS = 200;
export const CAP_BYTES = 2 * 1024 * 1024;
export const CAP_PAGES = 5;

export interface SheetCell {
  v: string;
  t: "s" | "n" | "d" | "b" | "e";
}
export interface SheetPreview {
  name: string;
  columns: number;
  rows: SheetCell[][]; // header first
  widths: number[]; // characters
  frozenRows: number;
  autoFilter: boolean;
  boldHeader: boolean;
  totalRows: number; // data rows, without the header
  heights: (number | null)[]; // row heights in points, as written (null: the default)
  images: { url: string; row: number; col: number; width: number; height: number }[]; // pictures, anchored where the file puts them
}
export interface Truncation {
  shown: number;
  total: number;
}

export type Preview =
  | { kind: "sheet"; sheets: SheetPreview[] }
  | { kind: "text"; lang: "csv" | "tsv" | "xml" | "sql" | "md" | "html" | "txt"; text: string; bom: boolean; encoding: string; cut: Truncation | null; partial: boolean }
  | { kind: "json"; items: unknown[]; total: number; shape: "array" | "object" }
  | { kind: "ndjson"; lines: string[]; total: number }
  | { kind: "pdf" }
  | { kind: "parquet"; schema: { name: string; type: string; logical: string; nullable: boolean }[]; rows: Record<string, unknown>[]; total: number; codec: string; rowGroups: number }
  | { kind: "zip"; entries: { name: string; format: FormatKey | "txt"; size: number; compressed: number }[]; total: number };

export interface DecodeContext {
  rows: number; // rows in the whole file
  encoding: Encoding;
}

function decodeText(bytes: Uint8Array, encoding: Encoding): { text: string; bom: boolean; label: string } {
  const bom = bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf;
  const body = bytes.subarray(bom ? 3 : 0, Math.min(bytes.length, CAP_BYTES + (bom ? 3 : 0)));
  if (encoding === "windows-1252") return { text: new TextDecoder("windows-1252").decode(body), bom, label: "Windows-1252" };
  return { text: new TextDecoder("utf-8", { fatal: false }).decode(body), bom, label: bom ? "UTF-8 with BOM" : "UTF-8" };
}

/** Index just past the nth record of a delimited file, respecting quoted line breaks. */
function afterRecords(text: string, n: number): number {
  let quoted = false;
  let records = 0;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (ch === '"') quoted = !quoted;
    else if (ch === "\n" && !quoted && ++records === n) return i + 1;
  }
  return text.length;
}

function nthIndex(text: string, needle: string, n: number): number {
  let at = -1;
  for (let k = 0; k < n; k++) {
    at = text.indexOf(needle, at + 1);
    if (at < 0) return -1;
  }
  return at + needle.length;
}

async function sheets(bytes: Uint8Array): Promise<Preview> {
  const mod = (await import("exceljs")) as unknown as { default?: typeof import("exceljs") } & typeof import("exceljs");
  const ExcelJS = mod.default ?? mod;
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer);
  const out: SheetPreview[] = [];
  wb.eachSheet((ws) => {
    const columns = Math.max(ws.columnCount, 1);
    const rows: SheetCell[][] = [];
    const last = Math.min(ws.rowCount, CAP_ROWS + 1);
    for (let r = 1; r <= last; r++) {
      const row = ws.getRow(r);
      const cells: SheetCell[] = [];
      for (let c = 1; c <= columns; c++) {
        const cell = row.getCell(c);
        const v = cell.value as unknown;
        const fmt = String(cell.numFmt || "");
        if (v === null || v === undefined) cells.push({ v: "", t: "s" });
        else if (v instanceof Date) {
          const iso = v.toISOString();
          const [d, t] = [iso.slice(0, 10), iso.slice(11, 19)];
          const [y, m, dd] = d.split("-");
          cells.push({ v: fmt.startsWith("dd/") ? `${dd}/${m}/${y} ${t.slice(0, 5)}` : fmt.startsWith("mm/") ? `${m}/${dd}/${y} ${t.slice(0, 5)}` : `${d} ${t}`, t: "d" });
        } else if (typeof v === "number") cells.push({ v: fmt.includes("%") ? `${(v * 100).toFixed(1)}%` : String(v), t: "n" });
        else if (typeof v === "boolean") cells.push({ v: v ? "TRUE" : "FALSE", t: "b" });
        else cells.push({ v: typeof v === "object" ? String((v as { text?: string }).text ?? cell.text) : String(v), t: "s" });
      }
      rows.push(cells);
    }
    const widths = Array.from({ length: columns }, (_, i) => Number(ws.getColumn(i + 1).width) || 10);
    const heights = Array.from({ length: last }, (_, i) => ws.getRow(i + 1).height ?? null);
    const images = ws.getImages().flatMap((im) => {
      const media = wb.getImage(Number(im.imageId)) as { extension?: string; buffer?: Uint8Array; base64?: string } | undefined;
      const tl = im.range.tl as unknown as { col: number; row: number };
      const ext = (im.range as unknown as { ext?: { width: number; height: number } }).ext;
      if (!media || !ext) return [];
      const data = media.base64 ?? (media.buffer ? base64(new Uint8Array(media.buffer)) : "");
      return data ? [{ url: `data:image/${media.extension ?? "png"};base64,${data.replace(/^data:[^,]*,/, "")}`, row: tl.row, col: tl.col, width: ext.width, height: ext.height }] : [];
    });
    const view = ws.views?.[0] as { state?: string; ySplit?: number } | undefined;
    out.push({
      name: ws.name, columns, rows, widths, frozenRows: view?.state === "frozen" ? view.ySplit ?? 0 : 0,
      autoFilter: !!ws.autoFilter, boldHeader: !!ws.getRow(1).font?.bold, totalRows: Math.max(0, ws.rowCount - 1), heights, images,
    });
  });
  return { kind: "sheet", sheets: out };
}

async function parquetPreview(bytes: Uint8Array): Promise<Preview> {
  const { parquetMetadata, parquetReadObjects } = await import("hyparquet");
  const { compressors } = await import("hyparquet-compressors");
  const buf = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
  const meta = parquetMetadata(buf);
  const total = Number(meta.num_rows);
  const rows = total ? await parquetReadObjects({ file: buf, compressors, rowEnd: Math.min(CAP_ROWS, total) }) : [];
  const schema = meta.schema.slice(1).map((s) => {
    const lt = s.logical_type as { type?: string; unit?: string; isAdjustedToUTC?: boolean } | undefined;
    const logical = lt?.type === "TIMESTAMP" ? `TIMESTAMP(${lt.unit}, ${lt.isAdjustedToUTC ? "UTC" : "local"})` : lt?.type === "STRING" || s.converted_type === "UTF8" ? "UTF8" : "";
    return { name: s.name, type: String(s.type), logical, nullable: s.repetition_type === "OPTIONAL" };
  });
  const codec = String(meta.row_groups[0]?.columns[0]?.meta_data?.codec ?? "UNCOMPRESSED");
  return { kind: "parquet", schema, rows: rows as Record<string, unknown>[], total, codec, rowGroups: meta.row_groups.length };
}

const EXT_FORMAT: Record<string, FormatKey | "txt"> = {
  xlsx: "xlsx", csv: "csv", tsv: "tsv", json: "json", ndjson: "ndjson", xml: "xml", pdf: "pdf", html: "html", md: "md", sql: "sql", parquet: "parquet", txt: "txt",
};

export async function decode(bytes: Uint8Array, format: FormatKey | "txt", ctx: DecodeContext): Promise<Preview> {
  const cut = (shown: number): Truncation | null => (shown < ctx.rows ? { shown, total: ctx.rows } : null);
  switch (format) {
    case "xlsx":
      return sheets(bytes);
    case "parquet":
      return parquetPreview(bytes);
    case "pdf":
      return { kind: "pdf" };
    case "zip": {
      const { unzipSync } = await import("fflate");
      const files = unzipSync(bytes);
      const entries = Object.entries(files).map(([name, b]) => ({
        name, format: EXT_FORMAT[name.split(".").pop() ?? ""] ?? "txt", size: b.length, compressed: 0,
      }));
      return { kind: "zip", entries, total: entries.reduce((a, e) => a + e.size, 0) };
    }
    case "json": {
      const { text } = decodeText(bytes, "utf-8");
      const full = bytes.length <= 50 * 1024 * 1024 ? JSON.parse(new TextDecoder().decode(bytes)) : JSON.parse(text);
      const arr = Array.isArray(full) ? full : (full?.rows ?? []);
      return { kind: "json", items: arr.slice(0, CAP_ROWS), total: arr.length, shape: Array.isArray(full) ? "array" : "object" };
    }
    case "ndjson": {
      const { text } = decodeText(bytes, "utf-8");
      const lines = text.split("\n").filter((l) => l.length);
      return { kind: "ndjson", lines: lines.slice(0, CAP_ROWS), total: ctx.rows };
    }
    default: {
      const { text, bom, label } = decodeText(bytes, format === "csv" || format === "tsv" ? ctx.encoding : "utf-8");
      let shownText = text;
      let truncation: Truncation | null = null;
      if (format === "csv" || format === "tsv") {
        shownText = text.slice(0, afterRecords(text, CAP_ROWS + 1));
        truncation = cut(Math.min(ctx.rows, CAP_ROWS));
      } else if (format === "xml") {
        const end = nthIndex(text, "</row>", CAP_ROWS);
        if (end > 0 && end < text.length - 20) shownText = `${text.slice(0, end)}\n`, truncation = cut(CAP_ROWS);
      } else if (format === "html") {
        const end = nthIndex(text, "</tr>", CAP_ROWS + 1);
        if (end > 0 && text.indexOf("</tr>", end) > 0) shownText = `${text.slice(0, end)}</tbody></table></body></html>`, truncation = cut(CAP_ROWS);
      } else if (format === "md") {
        const lines = text.split("\n");
        const head = lines.findIndex((l) => /^\| *-/.test(l));
        if (head > 0 && lines.length - head - 2 > CAP_ROWS) shownText = lines.slice(0, head + 1 + CAP_ROWS).join("\n") + "\n", truncation = cut(CAP_ROWS);
      } else if (format === "sql") {
        const lines = text.split("\n");
        const rowLines = lines.map((l, i) => [l, i] as const).filter(([l]) => l.startsWith("  ("));
        if (rowLines.length > CAP_ROWS) shownText = lines.slice(0, rowLines[CAP_ROWS - 1]![1] + 1).join("\n") + "\n", truncation = cut(CAP_ROWS);
      }
      const partial = bytes.length > CAP_BYTES;
      return { kind: "text", lang: format === "txt" ? "txt" : format, text: shownText, bom, encoding: label, cut: truncation, partial };
    }
  }
}
