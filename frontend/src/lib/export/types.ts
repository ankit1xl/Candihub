/* featureos:export-anywhere@1.0.1 */
/** Export anywhere: the shapes shared by the dialog, the builders (in a Web Worker) and the preview. */

export type ColumnType = "text" | "id" | "int" | "number" | "percent" | "datetime" | "bool" | "list";
export type Value = string | number | boolean | string[] | null;

export interface Column {
  key: string; // the field name (Parquet and SQL use it; they are read by machines)
  label: string; // the label shown on screen (every other format uses it)
  type: ColumnType;
}

export interface ExportSummary {
  source: string;
  scope: string;
  filters: { label: string; value: string }[];
  sort: string;
  rows: number;
  columns: string[];
  exportedBy: string;
  generatedAt: string; // ISO 8601 with offset
  timezone: string; // IANA zone the dates are written in
  appVersion: string;
}

/** The server's answer to POST /api/exports/rows: typed rows, in the screen's order, columns as chosen. */
export interface Dataset {
  source: { key: string; name: string; slug: string; itemLabel: string };
  columns: Column[];
  rows: Value[][];
  groupBy: string | null;
  total: number; // rows in the whole export (a large export's preview reads only the first of them)
  summary: ExportSummary;
}

export type FormatKey = "xlsx" | "csv" | "tsv" | "json" | "ndjson" | "xml" | "pdf" | "html" | "md" | "sql" | "parquet" | "zip";
export type Scope = "filtered" | "all" | "selected";
export type Delimiter = "comma" | "semicolon" | "tab" | "pipe";
export type Encoding = "utf-8-bom" | "utf-8" | "windows-1252";
export type DateFormat = "iso" | "dmy" | "mdy";
export type Orientation = "auto" | "landscape" | "portrait";
export type ParquetCompression = "snappy" | "zstd" | "gzip" | "none";
export type BundleFormat = "xlsx" | "csv" | "json" | "pdf";

export interface ExportOptions {
  delimiter: Delimiter;
  encoding: Encoding;
  dateFormat: DateFormat;
  orientation: Orientation;
  sheetPerGroup: boolean;
  cover: boolean; // "Include the filter summary"
  compress: boolean; // "Compress as .zip"
  compression: ParquetCompression;
  bundle: BundleFormat[];
}

export const DEFAULT_OPTIONS: ExportOptions = {
  delimiter: "comma",
  encoding: "utf-8-bom",
  dateFormat: "iso",
  orientation: "auto",
  sheetPerGroup: false,
  cover: true,
  compress: false,
  compression: "snappy",
  bundle: ["xlsx", "csv", "pdf"],
};

/** A built file: the bytes Export downloads and the preview reads. */
export interface BuiltFile {
  bytes: Uint8Array;
  filename: string;
  mime: string;
  format: FormatKey; // what the bytes are (a compressed single file is "zip")
  inner: FormatKey; // the format chosen in the dialog
}
