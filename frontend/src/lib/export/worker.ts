/* featureos:export-anywhere@1.0.1 */
/// <reference lib="webworker" />
/** The export Web Worker: builds files and reads them back for the preview, off the page's thread. */
import regularFont from "pdfjs-dist/standard_fonts/LiberationSans-Regular.ttf?url";
import boldFont from "pdfjs-dist/standard_fonts/LiberationSans-Bold.ttf?url";
import zstdWasm from "zstd-wasm-file?url";
import iconUrl from "@/assets/brand/candihub-icon.png?url";
import wordmarkSvg from "@/assets/brand/candihub-logo.svg?raw";
import { renderWordmark, setBrand } from "./brand";
import { buildFile } from "./build";
import { setPdfFonts } from "./builders/pdf";
import { setParquetCompressors } from "./builders/parquet";
import { decode, type DecodeContext } from "./decode";
import type { Dataset, ExportOptions, FormatKey } from "./types";

const get = async (url: string) => new Uint8Array(await (await fetch(url, { credentials: "same-origin" })).arrayBuffer());

let fonts: Promise<{ regular: Uint8Array; bold: Uint8Array }> | null = null;
setPdfFonts(() => (fonts ??= Promise.all([get(regularFont), get(boldFont)]).then(([regular, bold]) => ({ regular, bold }))));

// The logo for PDF, Excel and HTML: fetched and drawn once, on the first export that needs it
setBrand(async () => ({
  icon: await get(iconUrl).catch(() => null),
  wordmark: await renderWordmark(wordmarkSvg).catch(() => null),
  wordmarkSvg,
}));

let compressors: Promise<{ ZSTD: (b: Uint8Array) => Uint8Array; GZIP: (b: Uint8Array) => Uint8Array }> | null = null;
setParquetCompressors(() => (compressors ??= (async () => {
  const z = await import("@bokuweb/zstd-wasm");
  await (z.init as (path?: string) => Promise<void>)(zstdWasm); // the browser build takes the wasm file's URL
  const { gzipSync } = await import("fflate");
  return { ZSTD: (b: Uint8Array) => z.compress(b, 3), GZIP: (b: Uint8Array) => gzipSync(b) };
})()));

export type WorkerRequest =
  | { id: number; op: "build"; ds: Dataset; format: FormatKey; opts: ExportOptions; selection: boolean }
  | { id: number; op: "decode"; bytes: Uint8Array; format: FormatKey | "txt"; ctx: DecodeContext };

const scope = self as unknown as DedicatedWorkerGlobalScope;
scope.onmessage = async (e: MessageEvent<WorkerRequest>) => {
  const msg = e.data;
  try {
    if (msg.op === "build") {
      const file = await buildFile(msg.ds, msg.format, msg.opts, msg.selection);
      scope.postMessage({ id: msg.id, ok: true, file }, [file.bytes.buffer]);
    } else {
      const preview = await decode(msg.bytes, msg.format, msg.ctx);
      scope.postMessage({ id: msg.id, ok: true, preview });
    }
  } catch (err) {
    scope.postMessage({ id: msg.id, ok: false, error: err instanceof Error ? err.message : String(err) });
  }
};
