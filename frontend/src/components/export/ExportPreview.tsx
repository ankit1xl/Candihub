/* featureos:export-anywhere@1.0.1 */
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowLeft, ChevronLeft, ChevronRight, Download, Eye, X } from "lucide-react";
import { decodeInWorker } from "@/lib/export/client";
import { CAP_PAGES, type Preview, type SheetPreview } from "@/lib/export/decode";
import { FORMAT, FORMATS, formatBytesShort } from "@/lib/export/formats";
import type { BuiltFile, Dataset, Delimiter, Encoding, FormatKey, Scope } from "@/lib/export/types";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { cn } from "@/lib/utils";
import { Button, Spinner } from "../ui";
import { FormatIcon } from "./FormatIcon";

const SCOPE_PILL: Record<Scope, string> = { filtered: "Current filter", all: "All", selected: "Selected" };
const DELIM_CHAR: Record<Delimiter, string> = { comma: ",", semicolon: ";", tab: "\t", pipe: "|" };
const DELIM_NAME: Record<Delimiter, string> = { comma: "comma", semicolon: "semicolon", tab: "tab", pipe: "pipe" };

function truncationLine(shown: number, total: number, unit = "rows") {
  return `Showing the first ${shown.toLocaleString()} of ${total.toLocaleString()} ${unit}. The exported file has all of them.`;
}

/* ---------------------------------------------------------------- the preview dialog */
export function ExportPreview({
  built, sourceName, scopes, counts, scope, onScope, format, onFormat, busy, estimate, encoding, delimiter, onExport, onClose,
}: {
  built: { ds: Dataset; file: BuiltFile; partial: boolean };
  sourceName: string;
  scopes: Scope[];
  counts: Record<Scope, number>;
  scope: Scope;
  onScope: (s: Scope) => void;
  format: FormatKey;
  onFormat: (f: FormatKey) => void;
  busy: boolean;
  estimate: number;
  encoding: Encoding;
  delimiter: Delimiter;
  onExport: () => void;
  onClose: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [entry, setEntry] = useState<{ name: string; bytes: Uint8Array; format: FormatKey | "txt" } | null>(null);
  useEscape(true, ESC_RANK.preview, () => (entry ? setEntry(null) : onClose()));
  useEffect(() => {
    const t = window.setTimeout(() => box.current?.focus({ preventScroll: true }), 20);
    return () => clearTimeout(t);
  }, []);
  useEffect(() => setEntry(null), [built.file]);

  const file = built.file;
  const size = built.partial ? `about ${formatBytesShort(estimate)}` : formatBytesShort(file.bytes.length);
  const claim = built.partial
    ? `the first ${built.ds.rows.length.toLocaleString()} rows, built exactly as Export builds the whole file`
    : "this is the exact file Export writes";

  const trap = (e: React.KeyboardEvent) => {
    if (e.key !== "Tab" || !box.current) return;
    const nodes = Array.from(box.current.querySelectorAll<HTMLElement>('button:not([disabled]), input[type="radio"]:checked:not([disabled]), [tabindex="0"], iframe'));
    if (!nodes.length) return;
    const [first, last] = [nodes[0]!, nodes[nodes.length - 1]!];
    if (e.shiftKey && (document.activeElement === first || document.activeElement === box.current)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  return (
    <div className="dark fixed inset-0 z-[75]">
      <div className="xp-backdrop anim-fade" onClick={onClose} aria-hidden />
      <div ref={box} id="export-preview" role="dialog" aria-modal="true" aria-labelledby="xp-preview-h" tabIndex={-1} onKeyDown={trap}
        className="xp-dialog xp-preview">
        <div className="flex items-center justify-between gap-3 px-4 pb-3 pt-4 sm:px-5">
          <h2 id="xp-preview-h" className="flex min-w-0 items-center gap-2 text-base font-semibold">
            <Eye className="h-4.5 w-4.5 shrink-0 text-muted-foreground" aria-hidden />
            <span className="truncate">{sourceName} · preview</span>
          </h2>
          <button type="button" onClick={onClose} aria-label="Close preview" className="grid h-9 w-9 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-hover hover:text-foreground">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 px-4 pb-3 sm:px-5">
          <div role="radiogroup" aria-label="What to export" className="flex flex-wrap gap-1.5">
            {scopes.map((s) => (
              <label key={s} className="xp-pill">
                <input type="radio" name="xp-pscope" className="xp-sr-input" checked={scope === s} disabled={s === "selected" && counts.selected === 0} onChange={() => onScope(s)} />
                {SCOPE_PILL[s]} <span className="tabular">{counts[s].toLocaleString()}</span>
              </label>
            ))}
          </div>
          <span className="tabular text-[0.8125rem] text-muted-foreground">{built.ds.columns.length} column{built.ds.columns.length === 1 ? "" : "s"}</span>
        </div>

        <div role="radiogroup" aria-label="Format" className="xp-pfmt-row mx-4 sm:mx-5">
          {FORMATS.map((f) => (
            <label key={f.key} className="xp-pfmt">
              <input type="radio" name="xp-pformat" className="xp-sr-input" checked={format === f.key} onChange={() => onFormat(f.key)} />
              <FormatIcon format={f.key} selected={format === f.key} />
              <span className="truncate">{f.label}</span>
            </label>
          ))}
        </div>

        <div className="mx-4 mt-3 flex min-h-0 flex-1 flex-col sm:mx-5">
          <p className="xp-filebar truncate" aria-live="polite">
            <b className="font-semibold">{entry ? entry.name : file.filename}</b>
            <FileFacts file={file} entry={entry} ds={built.ds} encoding={encoding} delimiter={delimiter} />
          </p>
          <div className="relative min-h-0 flex-1 overflow-hidden rounded-b-[10px] shadow-[0_0_0_1px_var(--border)]">
            {busy && (
              <div className="absolute inset-0 z-10 grid place-items-center bg-[color-mix(in_oklab,var(--background)_55%,transparent)]">
                <span className="inline-flex items-center gap-2 rounded-full bg-panel px-3 py-1.5 text-[0.8125rem] shadow-pop"><Spinner className="h-3.5 w-3.5" /> Preparing…</span>
              </div>
            )}
            <Document key={`${file.filename}-${file.bytes.length}-${entry?.name ?? ""}`} file={file} entry={entry} ds={built.ds} encoding={encoding}
              delimiter={delimiter} onEntry={setEntry} />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-5">
          <p className="min-w-0 flex-1 basis-64 text-[0.8125rem] text-muted-foreground">
            <span className="text-foreground">{file.filename}</span> · {size} · {claim}
          </p>
          <Button onClick={onExport} disabled={busy} className="max-sm:w-full"><Download /> Export…</Button>
        </div>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- the facts in the file bar */
function FileFacts({ file, entry, ds, encoding, delimiter }: { file: BuiltFile; entry: { format: FormatKey | "txt" } | null; ds: Dataset; encoding: Encoding; delimiter: Delimiter }) {
  const f = entry ? entry.format : file.format;
  const enc = encoding === "utf-8-bom" ? "UTF-8 with BOM" : encoding === "utf-8" ? "UTF-8, no BOM" : "Windows-1252";
  const facts: Record<string, string> = {
    xlsx: "frozen bold header · autofilter · typed cells",
    csv: `${enc} · ${DELIM_NAME[delimiter]} delimited · header on line 1 · CRLF`,
    tsv: `${enc} · tab delimited · header on line 1 · CRLF`,
    json: `an array of ${ds.total.toLocaleString()} objects · UTF-8`,
    ndjson: `${ds.total.toLocaleString()} lines, each a whole JSON document`,
    xml: "root <export> · declared UTF-8",
    pdf: "logo, title and summary on every page · header row repeated",
    html: "self-contained · scripts disabled in this preview",
    md: "GitHub table, aligned by column type",
    sql: `PostgreSQL · table "${ds.source.slug.replace(/-/g, "_")}"`,
    parquet: "decoded from the Parquet file, which has no text form",
    zip: "archive",
    txt: "plain text",
  };
  return <span className="opacity-90"> · {facts[f]}</span>;
}

/* ---------------------------------------------------------------- the document pane */
function Document({ file, entry, ds, encoding, delimiter, onEntry }: {
  file: BuiltFile;
  entry: { name: string; bytes: Uint8Array; format: FormatKey | "txt" } | null;
  ds: Dataset;
  encoding: Encoding;
  delimiter: Delimiter;
  onEntry: (e: { name: string; bytes: Uint8Array; format: FormatKey | "txt" } | null) => void;
}) {
  const bytes = entry ? entry.bytes : file.bytes;
  const format = entry ? entry.format : file.format;
  const [preview, setPreview] = useState<Preview | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    decodeInWorker(bytes, format, { rows: ds.total, encoding })
      .then((p) => live && setPreview(p))
      .catch((e) => live && setFailed(e instanceof Error ? e.message : String(e)));
    return () => {
      live = false;
    };
  }, [bytes, format, ds.total, encoding]);

  const name = entry ? entry.name : file.filename;
  const region = (children: ReactNode, extra?: string) => (
    <div role="region" aria-label={name} tabIndex={0} className={cn("xp-paper absolute inset-0 overflow-auto outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--acc)]", extra)}>
      {entry && (
        <button type="button" onClick={() => onEntry(null)} className="sticky left-0 top-0 z-20 m-2 inline-flex items-center gap-1 rounded-md bg-[var(--paper-head)] px-2 py-1 text-xs text-[var(--paper-ink)] shadow-[0_0_0_1px_var(--paper-line)]">
          <ArrowLeft className="h-3.5 w-3.5" /> Back to the archive
        </button>
      )}
      {children}
    </div>
  );

  if (failed) return region(<p className="p-6 text-sm text-[var(--paper-muted)]">This file could not be shown: {failed}</p>);
  if (!preview) return region(<div className="grid h-full place-items-center"><Spinner className="h-5 w-5" /></div>);

  switch (preview.kind) {
    case "sheet":
      return <SheetView sheets={preview.sheets} total={ds.total} label={name} />;
    case "pdf":
      return region(<PdfView bytes={bytes} />, "xp-desk");
    case "parquet":
      return region(<ParquetView p={preview} />);
    case "zip":
      return region(<ZipView p={preview} bytes={bytes} onOpen={onEntry} />);
    case "json":
      return region(
        <div className="p-3">
          {preview.items.map((item, i) => (
            <details key={i} open={i < 20} className="xp-code">
              <summary className="cursor-pointer text-[var(--paper-faint)]">[{i}]</summary>
              <pre className="xp-code pl-4"><Tint text={JSON.stringify(item, null, 2)} lang="json" /></pre>
            </details>
          ))}
          {preview.total > preview.items.length && <p className="mt-3 text-[0.8125rem] text-[var(--paper-muted)]">{truncationLine(preview.items.length, preview.total)}</p>}
        </div>,
      );
    case "ndjson":
      return region(
        <div className="p-3">
          <pre className="xp-code">{preview.lines.map((l, i) => <div key={i}><span className="ln">{i + 1}</span><Tint text={l} lang="json" /></div>)}</pre>
          {preview.total > preview.lines.length && <p className="mt-3 text-[0.8125rem] text-[var(--paper-muted)]">{truncationLine(preview.lines.length, preview.total, "lines")}</p>}
        </div>,
      );
    case "text": {
      const t = preview;
      const tail = t.cut ? truncationLine(t.cut.shown, t.cut.total) : t.partial ? "Showing the first 2 MB. The exported file has all of it." : null;
      if (t.lang === "html") {
        return region(
          <div className="flex h-full flex-col">
            <iframe title={`${name}, as a browser opens it`} sandbox="" srcDoc={t.text} className="min-h-0 w-full flex-1 border-0 bg-white" />
            {tail && <p className="border-t border-[var(--paper-line)] p-3 text-[0.8125rem] text-[var(--paper-muted)]">{tail}</p>}
          </div>,
        );
      }
      if (t.lang === "md") return region(<MarkdownView text={t.text} tail={tail} />);
      return region(
        <div className="p-3">
          {t.lang === "csv" || t.lang === "tsv"
            ? <DelimitedView text={t.text} delimiter={t.lang === "tsv" ? "\t" : DELIM_CHAR[delimiter]} />
            : <pre className="xp-code">{t.text.replace(/\n$/, "").split("\n").map((l, i) => <div key={i}><span className="ln">{i + 1}</span><Tint text={l} lang={t.lang} /></div>)}</pre>}
          {tail && <p className="mt-3 text-[0.8125rem] text-[var(--paper-muted)]">{tail}</p>}
        </div>,
      );
    }
  }
}

/* ---------------------------------------------------------------- Excel: a spreadsheet with sheet tabs */
const colName = (i: number): string => (i < 26 ? String.fromCharCode(65 + i) : colName(Math.floor(i / 26) - 1) + String.fromCharCode(65 + (i % 26)));

function SheetView({ sheets, total, label }: { sheets: SheetPreview[]; total: number; label: string }) {
  const data = Math.min(sheets.length - 1, sheets.findIndex((s) => s.name !== "Export info") >= 0 ? sheets.findIndex((s) => s.name !== "Export info") : 0);
  const [tab, setTab] = useState(Math.max(0, data));
  const [cell, setCell] = useState<[number, number]>([0, 0]);
  const s = sheets[tab]!;
  const value = s.rows[cell[0]]?.[cell[1]]?.v ?? "";
  const isData = s.name !== "Export info";
  // With one data sheet it holds the whole export; with a sheet per group each sheet counts its own rows
  const dataSheets = sheets.filter((x) => x.name !== "Export info").length;
  const shown = Math.max(0, s.rows.length - 1);
  const full = dataSheets === 1 ? Math.max(total, s.totalRows) : s.totalRows;
  return (
    <div className="xp-paper absolute inset-0 flex flex-col">
      <div className="flex shrink-0 items-center gap-2 border-b border-[var(--paper-line)] bg-[var(--paper-sunken)] px-2 py-1.5 text-xs">
        <span className="w-14 rounded border border-[var(--paper-line)] bg-[var(--paper)] px-1.5 py-0.5 font-mono" aria-label="Cell">{colName(cell[1])}{cell[0] + 1}</span>
        <span className="font-mono text-[var(--paper-faint)]" aria-hidden>fx</span>
        <span className="min-w-0 flex-1 truncate rounded border border-[var(--paper-line)] bg-[var(--paper)] px-1.5 py-0.5" aria-label="Value">{value}</span>
      </div>
      <div role="tabpanel" id={`xp-sheet-${tab}`} aria-labelledby={`xp-tab-${tab}`} tabIndex={0} aria-label={label} className="min-h-0 flex-1 overflow-auto outline-none">
        <table className="xp-grid">
          <caption className="sr-only">Sheet {s.name}</caption>
          <thead>
            <tr>
              <th className="colhead" aria-hidden />
              {Array.from({ length: s.columns }, (_, i) => <th key={i} className="colhead" style={{ minWidth: `${Math.min(60, Math.max(6, s.widths[i] ?? 10)) * 0.62}em` }} aria-hidden>{colName(i)}</th>)}
            </tr>
          </thead>
          <tbody>
            {s.rows.map((r, ri) => (
              <tr key={ri} className={ri < s.frozenRows ? "frozen" : undefined} style={s.heights[ri] ? { height: `${(s.heights[ri]! * 4) / 3}px` } : undefined}>
                <th className="rowhead" aria-hidden>{ri + 1}</th>
                {r.map((c, ci) => {
                  const header = ri === 0 && isData;
                  const Tag = header ? "th" : "td";
                  return (
                    <Tag key={ci} scope={header ? "col" : undefined} onClick={() => setCell([ri, ci])}
                      className={cn("relative", cell[0] === ri && cell[1] === ci && "sel", (c.t === "n" || c.t === "d") && "text-right tabular-nums", header && s.boldHeader && "font-bold", ri === 0 && "text-left")}>
                      {c.v}
                      {s.images.filter((im) => Math.floor(im.row) === ri && Math.floor(im.col) === ci).map((im, k) => (
                        <img key={k} src={im.url} alt="" aria-hidden draggable={false} className="pointer-events-none absolute z-[1] max-w-none"
                          style={{ left: `${(im.col % 1) * 100}%`, top: `${(im.row % 1) * 100}%`, width: im.width, height: im.height }} />
                      ))}
                      {header && s.autoFilter && <span aria-hidden className="ml-2 inline-grid h-3.5 w-3.5 place-items-center rounded-sm border border-[var(--paper-line)] text-[8px] text-[var(--paper-faint)]">▼</span>}
                    </Tag>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        {isData && shown < full && <p className="p-3 text-[0.8125rem] text-[var(--paper-muted)]">{truncationLine(shown, full)}</p>}
      </div>
      <div role="tablist" aria-label="Sheets" className="flex shrink-0 gap-0.5 overflow-x-auto border-t border-[var(--paper-line)] bg-[var(--paper-sunken)] px-2">
        {sheets.map((sh, i) => (
          <button key={sh.name} id={`xp-tab-${i}`} type="button" role="tab" aria-selected={i === tab} aria-controls={`xp-sheet-${i}`}
            onClick={() => { setTab(i); setCell([0, 0]); }}
            className={cn("whitespace-nowrap px-3 py-1.5 text-xs", i === tab ? "bg-[var(--paper)] font-semibold text-[var(--paper-acc)] shadow-[inset_0_2px_0_var(--paper-acc)]" : "text-[var(--paper-muted)] hover:text-[var(--paper-ink)]")}>
            {sh.name}
          </button>
        ))}
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- CSV / TSV: raw text, the delimiter drawn */
function DelimitedView({ text, delimiter }: { text: string; delimiter: string }) {
  const lines = text.replace(/\r\n$/, "").split("\r\n");
  let quoted = false;
  const glyph = delimiter === "\t" ? "⇥" : delimiter;
  return (
    <pre className="xp-code">
      {lines.map((line, li) => {
        const parts: ReactNode[] = [];
        let buf = "";
        for (const ch of line) {
          if (ch === '"') quoted = !quoted;
          if (ch === delimiter && !quoted) {
            parts.push(buf, <span key={parts.length} className="delim" title={delimiter === "\t" ? "Tab" : `Delimiter ${delimiter}`}>{glyph}</span>);
            buf = "";
          } else buf += ch === "\n" ? "↵\n" : ch;
        }
        parts.push(buf);
        return (
          <div key={li} className={li === 0 ? "hdr" : undefined}>
            <span className="ln">{li + 1}</span>
            {parts.map((p, i) => <Fragment key={i}>{p}</Fragment>)}
          </div>
        );
      })}
    </pre>
  );
}

/* ---------------------------------------------------------------- syntax tint (text only, never HTML) */
function Tint({ text, lang }: { text: string; lang: string }) {
  const rules: [RegExp, string][] =
    lang === "json" ? [[/"(?:[^"\\]|\\.)*"(?=\s*:)/g, "k"], [/"(?:[^"\\]|\\.)*"/g, "s"], [/\b(?:true|false|null|-?\d+(?:\.\d+)?)\b/g, "n"]]
      : lang === "xml" ? [[/<!--[\s\S]*?-->/g, "n"], [/<\/?[A-Za-z_][\w.-]*|\/?>/g, "t"], [/"[^"]*"/g, "s"]]
        : lang === "sql" ? [[/--.*$/g, "n"], [/'(?:[^']|'')*'/g, "s"], [/\b(?:CREATE|TABLE|INSERT|INTO|VALUES|BEGIN|COMMIT|NULL|TRUE|FALSE|BIGINT|TEXT|BOOLEAN|DOUBLE|PRECISION|TIMESTAMPTZ)\b/g, "k"], [/"[^"]*"/g, "t"]]
          : [];
  if (!rules.length) return <>{text}</>;
  const marks: { from: number; to: number; cls: string }[] = [];
  for (const [re, cls] of rules) {
    for (const m of text.matchAll(re)) {
      const from = m.index ?? 0;
      const to = from + m[0].length;
      if (!marks.some((x) => from < x.to && to > x.from)) marks.push({ from, to, cls });
    }
  }
  marks.sort((a, b) => a.from - b.from);
  const out: ReactNode[] = [];
  let at = 0;
  marks.forEach((mk, i) => {
    if (mk.from > at) out.push(text.slice(at, mk.from));
    out.push(<span key={i} className={mk.cls}>{text.slice(mk.from, mk.to)}</span>);
    at = mk.to;
  });
  out.push(text.slice(at));
  return <>{out}</>;
}

/* ---------------------------------------------------------------- Markdown: rendered, with the source a click away */
const mdText = (s: string) => s.replace(/\\\|/g, "|").replace(/\\`/g, "`").replace(/\\\\/g, "\\");
function MdInline({ s }: { s: string }) {
  const out: ReactNode[] = [];
  s.split("<br>").forEach((seg, i) => {
    if (i) out.push(<br key={`b${i}`} />);
    const parts = seg.split(/\*\*(.+?)\*\*/g);
    parts.forEach((p, j) => out.push(j % 2 ? <b key={`${i}-${j}`}>{mdText(p)}</b> : mdText(p)));
  });
  return <>{out}</>;
}

function MarkdownView({ text, tail }: { text: string; tail: string | null }) {
  const [source, setSource] = useState(false);
  const lines = text.replace(/\n$/, "").split("\n");
  const cells = (l: string) => l.replace(/^\| ?| ?\|$/g, "").split(/ (?<!\\)\| /).map((c) => c.trim());
  const tableAt = lines.findIndex((l) => l.startsWith("| "));
  return (
    <div className="p-4">
      <div className="mb-3 inline-flex rounded-lg bg-[var(--paper-head)] p-0.5 text-xs" role="group" aria-label="Show">
        <button type="button" aria-pressed={!source} onClick={() => setSource(false)} className={cn("rounded-md px-2.5 py-1", !source && "bg-[var(--paper)] shadow-sm")}>Rendered</button>
        <button type="button" aria-pressed={source} onClick={() => setSource(true)} className={cn("rounded-md px-2.5 py-1", source && "bg-[var(--paper)] shadow-sm")}>Source</button>
      </div>
      {source ? (
        <pre className="xp-code">{lines.map((l, i) => <div key={i}><span className="ln">{i + 1}</span>{l}</div>)}</pre>
      ) : (
        <div className="xp-md text-sm">
          {lines.slice(0, tableAt < 0 ? lines.length : tableAt).map((l, i) =>
            l.startsWith("# ") ? <h1 key={i} className="mb-2 text-xl font-semibold"><MdInline s={l.slice(2)} /></h1>
              : l.startsWith("- ") ? <p key={i} className="ml-4 list-item text-[0.8125rem]"><MdInline s={l.slice(2)} /></p>
                : l ? <p key={i}><MdInline s={l} /></p> : <div key={i} className="h-2" />)}
          {tableAt >= 0 && (
            <div className="mt-3 overflow-x-auto">
              <table>
                <thead><tr>{cells(lines[tableAt]!).map((c, i) => <th key={i} scope="col" className="text-left">{mdText(c)}</th>)}</tr></thead>
                <tbody>
                  {lines.slice(tableAt + 2).filter((l) => l.startsWith("|")).map((l, i) => (
                    <tr key={i}>{cells(l).map((c, j) => <td key={j} className={/:\s*$/.test(cells(lines[tableAt + 1]!)[j] ?? "") ? "text-right" : undefined}><MdInline s={c} /></td>)}</tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
      {tail && <p className="mt-3 text-[0.8125rem] text-[var(--paper-muted)]">{tail}</p>}
    </div>
  );
}

/* ---------------------------------------------------------------- Parquet: the schema, then the rows (a decode) */
function show(v: unknown): string {
  if (v === null || v === undefined) return "null";
  if (v instanceof Date) return v.toISOString();
  if (typeof v === "bigint") return v.toString();
  return String(v);
}

function ParquetView({ p }: { p: Extract<Preview, { kind: "parquet" }> }) {
  return (
    <div className="space-y-5 p-4">
      <p className="text-xs text-[var(--paper-muted)]">A Parquet file has no text form: this is a decode of the file, read back with a Parquet reader. {p.total.toLocaleString()} rows in {p.rowGroups} row group{p.rowGroups === 1 ? "" : "s"}, {p.codec.toLowerCase()} compression.</p>
      <table className="xp-md">
        <caption className="mb-1 text-left text-sm font-semibold">Schema</caption>
        <thead><tr><th scope="col" className="text-left">Column</th><th scope="col" className="text-left">Type</th><th scope="col" className="text-left">Nullable</th></tr></thead>
        <tbody>{p.schema.map((s) => <tr key={s.name}><td className="font-mono">{s.name}</td><td className="font-mono">{s.type}{s.logical ? ` (${s.logical})` : ""}</td><td>{s.nullable ? "yes" : "no"}</td></tr>)}</tbody>
      </table>
      <div className="overflow-x-auto">
        <table className="xp-md">
          <caption className="mb-1 text-left text-sm font-semibold">Rows</caption>
          <thead><tr>{p.schema.map((s) => <th key={s.name} scope="col" className="whitespace-nowrap text-left font-mono">{s.name}</th>)}</tr></thead>
          <tbody>{p.rows.map((r, i) => <tr key={i}>{p.schema.map((s) => <td key={s.name} className={cn("whitespace-nowrap", r[s.name] == null && "text-[var(--paper-faint)] italic")}>{show(r[s.name])}</td>)}</tr>)}</tbody>
        </table>
      </div>
      {p.total > p.rows.length && <p className="text-[0.8125rem] text-[var(--paper-muted)]">{truncationLine(p.rows.length, p.total)}</p>}
    </div>
  );
}

/* ---------------------------------------------------------------- zip: the listing; each entry opens in place */
function ZipView({ p, bytes, onOpen }: { p: Extract<Preview, { kind: "zip" }>; bytes: Uint8Array; onOpen: (e: { name: string; bytes: Uint8Array; format: FormatKey | "txt" }) => void }) {
  const open = async (name: string, format: FormatKey | "txt") => {
    const { unzipSync } = await import("fflate");
    const files = unzipSync(bytes, { filter: (f) => f.name === name });
    if (files[name]) onOpen({ name, bytes: files[name]!, format });
  };
  return (
    <div className="p-4">
      <p className="mb-3 text-xs text-[var(--paper-muted)]">{p.entries.length} entr{p.entries.length === 1 ? "y" : "ies"} · {formatBytesShort(p.total)} uncompressed · open one to see it</p>
      <table className="xp-md w-full">
        <thead><tr><th scope="col" className="text-left">Path</th><th scope="col" className="text-left">Format</th><th scope="col" className="text-right">Size</th></tr></thead>
        <tbody>
          {p.entries.map((e) => (
            <tr key={e.name}>
              <td><button type="button" onClick={() => open(e.name, e.format)} className="font-mono text-[var(--paper-acc)] underline-offset-2 hover:underline">{e.name}</button></td>
              <td>{e.format === "txt" ? "Text" : FORMAT[e.format].label}</td>
              <td className="text-right tabular-nums">{formatBytesShort(e.size)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------------------------------------------------------------- PDF: the actual pages, drawn by pdf.js */
/** The page's paper and orientation from its size in points (A4 and A3 are what the export writes). */
function paperName(w: number, h: number): string {
  const [short, long] = [Math.min(w, h), Math.max(w, h)];
  const name = Math.abs(short - 595) < 4 && Math.abs(long - 842) < 4 ? "A4" : Math.abs(short - 842) < 4 && Math.abs(long - 1191) < 4 ? "A3" : `${Math.round(w)} × ${Math.round(h)} pt`;
  return `${name} ${w > h ? "landscape" : "portrait"}`;
}

function PdfView({ bytes }: { bytes: Uint8Array }) {
  const [pages, setPages] = useState<{ url: string; w: number; h: number }[] | null>(null);
  const [count, setCount] = useState(0);
  const [at, setAt] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    (async () => {
      const pdfjs = await import("pdfjs-dist");
      const workerUrl = (await import("pdfjs-dist/build/pdf.worker.min.mjs?url")).default;
      pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;
      const task = pdfjs.getDocument({ data: bytes.slice() });
      const doc = await task.promise;
      const out: { url: string; w: number; h: number }[] = [];
      for (let i = 1; i <= Math.min(doc.numPages, CAP_PAGES); i++) {
        const page = await doc.getPage(i);
        const vp = page.getViewport({ scale: 1.6 });
        const canvas = document.createElement("canvas");
        canvas.width = Math.ceil(vp.width);
        canvas.height = Math.ceil(vp.height);
        // The print intent draws the page without waiting for animation frames, which a background tab never gets
        await page.render({ canvas, viewport: vp, intent: "print" }).promise;
        out.push({ url: canvas.toDataURL("image/png"), w: vp.width, h: vp.height });
      }
      if (live) {
        setCount(doc.numPages);
        setPages(out);
      }
      await task.destroy();
    })().catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [bytes]);
  if (failed) return <p className="p-6 text-sm text-white">The PDF could not be drawn here. Export it to open it.</p>;
  if (!pages) return <div className="grid h-full place-items-center"><Spinner className="h-5 w-5 text-white" /></div>;
  const pg = pages[at]!;
  return (
    <div className="flex min-h-full flex-col items-center px-4 pb-4">
      <div className="sticky top-0 z-10 mt-3 inline-flex items-center gap-2 rounded-full bg-[rgb(0_0_0/0.6)] px-2 py-1 text-xs text-white">
        <button type="button" aria-label="Previous page" disabled={at === 0} onClick={() => setAt((a) => a - 1)} className="grid h-7 w-7 place-items-center rounded-full disabled:opacity-40"><ChevronLeft className="h-4 w-4" /></button>
        <span className="tabular">Page {at + 1} of {count} · {paperName(pg.w / 1.6, pg.h / 1.6)}</span>
        <button type="button" aria-label="Next page" disabled={at >= pages.length - 1} onClick={() => setAt((a) => a + 1)} className="grid h-7 w-7 place-items-center rounded-full disabled:opacity-40"><ChevronRight className="h-4 w-4" /></button>
      </div>
      <img src={pg.url} alt={`Page ${at + 1} of ${count}`} className="xp-page h-auto w-full" style={{ maxWidth: `min(100%, ${Math.round(pg.w / 1.6 * 1.4)}px)`, aspectRatio: `${pg.w} / ${pg.h}` }} />
      {count > pages.length && at === pages.length - 1 && <p className="text-[0.8125rem] text-white">{truncationLine(pages.length, count, "pages")}</p>}
    </div>
  );
}
