/* featureos:export-anywhere@1.0.1 */
/** The page's side of export anywhere: asks the server for the rows, hands them to the worker, saves the file. */
import { api } from "@/lib/api";
import type { DecodeContext, Preview } from "./decode";
import { FORMAT } from "./formats";
import type { BuiltFile, Dataset, ExportOptions, FormatKey, Scope } from "./types";

let worker: Worker | null = null;
let seq = 0;
const waiting = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void }>();

function getWorker(): Worker {
  if (worker) return worker;
  worker = new Worker(new URL("./worker.ts", import.meta.url), { type: "module", name: "candihub-export" });
  worker.onmessage = (e: MessageEvent<{ id: number; ok: boolean; error?: string; file?: BuiltFile; preview?: Preview }>) => {
    const w = waiting.get(e.data.id);
    if (!w) return;
    waiting.delete(e.data.id);
    if (e.data.ok) w.resolve(e.data.file ?? e.data.preview);
    else w.reject(new Error(e.data.error || "The file could not be built"));
  };
  worker.onerror = (e) => {
    for (const w of waiting.values()) w.reject(new Error(e.message || "The export worker stopped"));
    waiting.clear();
    worker?.terminate();
    worker = null;
  };
  return worker;
}

function call<T>(msg: Record<string, unknown>, transfer: Transferable[] = []): Promise<T> {
  const id = ++seq;
  return new Promise<T>((resolve, reject) => {
    waiting.set(id, { resolve: resolve as (v: unknown) => void, reject });
    getWorker().postMessage({ ...msg, id }, transfer);
  });
}

export function buildInWorker(ds: Dataset, format: FormatKey, opts: ExportOptions, selection: boolean): Promise<BuiltFile> {
  return call<BuiltFile>({ op: "build", ds, format, opts, selection });
}

/** Reads a built file back for the preview. The bytes are copied, so the file itself stays ready to download. */
export function decodeInWorker(bytes: Uint8Array, format: FormatKey | "txt", ctx: DecodeContext): Promise<Preview> {
  return call<Preview>({ op: "decode", bytes: bytes.slice(), format, ctx });
}

export interface RowsRequest {
  source: string;
  scope: Scope;
  params: Record<string, string>;
  ids: number[];
  columns: string[];
  format: FormatKey;
  purpose: "preview" | "export" | "background";
  filters: { label: string; value: string }[];
  tz: string;
}

export function fetchRows(req: RowsRequest): Promise<Dataset> {
  return api.post<Dataset>("/exports/rows", req);
}

export const timeZone = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
};

/** Hands the bytes to the browser as a download. */
export function saveFile(file: BuiltFile) {
  const url = URL.createObjectURL(new Blob([file.bytes as BlobPart], { type: file.mime }));
  const a = document.createElement("a");
  a.href = url;
  a.download = file.filename;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function logDownload(req: RowsRequest, file: BuiltFile, rows: number, previewed: boolean) {
  return api.post("/exports/log", {
    source: req.source, scope: req.scope, format: req.format, filename: file.filename, rows, size: file.bytes.length,
    columns: req.columns, previewed,
  }).catch(() => undefined); // the download is the person's; a failed log line must not take it away
}

export async function uploadArtefact(source: string, file: BuiltFile, rows: number): Promise<{ id: string }> {
  const form = new FormData();
  form.append("source", source);
  form.append("filename", file.filename);
  form.append("rows", String(rows));
  form.append("file", new Blob([file.bytes as BlobPart], { type: file.mime }), file.filename);
  const res = await fetch("/api/exports/artefacts", { method: "POST", body: form, credentials: "same-origin", headers: { "X-Requested-With": "XMLHttpRequest" } });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "The export could not be kept on the server");
  }
  return res.json();
}

/** Above about ten seconds of work an export runs in the background (cells a second, by format). */
const CELLS_PER_SECOND: Record<FormatKey, number> = {
  xlsx: 60_000, pdf: 15_000, parquet: 400_000, zip: 0, csv: 500_000, tsv: 500_000, json: 500_000, ndjson: 500_000, xml: 400_000,
  html: 400_000, md: 400_000, sql: 400_000,
};
export const HANDOFF_SECONDS = 10;
export function estimateSeconds(rows: number, columns: number, format: FormatKey, bundle: FormatKey[]): number {
  const cells = rows * columns;
  const fetchTime = rows / 4000;
  if (format === "zip") return fetchTime + bundle.reduce((a, f) => a + cells / CELLS_PER_SECOND[f], 0);
  return fetchTime + cells / CELLS_PER_SECOND[format];
}

export const formatLabel = (f: FormatKey) => FORMAT[f].label;
