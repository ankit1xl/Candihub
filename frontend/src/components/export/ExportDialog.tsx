/* featureos:export-anywhere@1.0.1 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, CheckCircle2, Download, Eye, Lock, X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { roleLabel, useAuth } from "@/lib/auth";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { EMPTY_BUNDLE } from "@/lib/export/build";
import {
  buildInWorker, estimateSeconds, fetchRows, HANDOFF_SECONDS, logDownload, saveFile, timeZone, uploadArtefact, type RowsRequest,
} from "@/lib/export/client";
import { BUNDLE_FORMATS, estimateBytes, FORMAT, FORMATS, formatBytesShort, optionsFor } from "@/lib/export/formats";
import { DEFAULT_OPTIONS, type BuiltFile, type Dataset, type ExportOptions, type FormatKey, type Scope } from "@/lib/export/types";
import { cn } from "@/lib/utils";
import { Button, Select, Spinner } from "../ui";
import { FormatIcon } from "./FormatIcon";
import { ExportPreview } from "./ExportPreview";

/* ---------------------------------------------------------------- what a screen hands over */
export interface ExportRequest {
  /** The registered source: candidates, job-scores, jobs, pipeline, documents, processing, users, audit-log */
  source: string;
  /** The screen's own list parameters: "Current filter" sends exactly these */
  params: Record<string, string>;
  /** The active filters as the screen names them, for the filter summary */
  filters: { label: string; value: string }[];
  /** Ticked rows, for sources that have a selection */
  selection?: number[];
  defaultFormat?: FormatKey;
}

/** A screen's list query string (from listQuery) without the page: the export takes every page. */
export function exportParams(qs: string): Record<string, string> {
  const p = new URLSearchParams(qs);
  p.delete("limit");
  p.delete("offset");
  return Object.fromEntries(p.entries());
}

/** The active filters, in the screen's own words: [label, value, the select's options]; empty values are left out. */
type FilterOption = { value: string; label: ReactNode };
export function describeFilters(items: ([string, string | null | undefined] | [string, string | null | undefined, readonly FilterOption[]])[]) {
  return items.flatMap(([label, value, options]: [string, string | null | undefined, (readonly FilterOption[])?]) => {
    if (!value) return [];
    const opt = options?.find((o) => o.value === value);
    return [{ label, value: opt && typeof opt.label === "string" ? opt.label : value }];
  });
}

interface SourceMeta {
  key: string;
  name: string;
  slug: string;
  itemLabel: string;
  scopes: Scope[];
  columns: { key: string; label: string; type: string; locked: boolean }[];
  groupBy: string | null;
  filtered: number;
  all: number;
  selected: number;
}

const Ctx = createContext<{ open: (req: ExportRequest, trigger: HTMLElement | null) => void } | null>(null);

export function useExport() {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useExport must be used inside ExportProvider");
  return ctx;
}

/** Any Export button: opens the one dialog, configured for this screen. */
export function ExportButton({ request, label = "Export", className, size = "sm" }: { request: ExportRequest; label?: string; className?: string; size?: "sm" | "md" }) {
  const { open } = useExport();
  const { viewing } = useAuth();
  if (viewing) return null; // the super admin's read-only company view: nothing leaves the company
  return (
    <Button variant="outline" size={size} className={className} data-export={request.source} aria-haspopup="dialog" aria-controls="export-dialog"
      onClick={(e) => open(request, e.currentTarget)}>
      <Download /> {label}
    </Button>
  );
}

const SCOPE_TITLE: Record<Scope, string> = { filtered: "Current filter", all: "All records", selected: "Selected rows" };
const unitOf = (itemLabel: string) => itemLabel.toLowerCase().replace(/s$/, "");
const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

/** "Your export is ready": filename, size and Download; stays until dismissed. */
function ReadyToast({ id, file, href, onDownload }: { id: string | number; file: { filename: string; size: number }; href?: string; onDownload?: () => void }) {
  return (
    <div role="status" className="flex w-[min(22rem,calc(100vw-32px))] items-start gap-3 rounded-xl bg-panel p-3.5 shadow-pop">
      <CheckCircle2 className="mt-0.5 h-4.5 w-4.5 shrink-0 text-success" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">Your export is ready</p>
        <p className="mt-0.5 truncate text-xs text-muted-foreground" title={file.filename}>{file.filename} · {formatBytesShort(file.size)}</p>
        <div className="mt-2.5 flex gap-2">
          {href ? (
            <a href={href} download={file.filename} onClick={() => toast.dismiss(id)}
              className="inline-flex h-8 items-center gap-2 rounded-lg bg-primary px-3 text-xs font-medium text-primary-foreground hover:bg-primary-hover">
              <Download className="h-3.5 w-3.5" /> Download
            </a>
          ) : (
            <Button size="sm" onClick={() => { onDownload?.(); toast.dismiss(id); }}><Download /> Download</Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => toast.dismiss(id)}>Dismiss</Button>
        </div>
      </div>
    </div>
  );
}

export function ExportProvider({ children }: { children: ReactNode }) {
  const [current, setCurrent] = useState<{ req: ExportRequest; nonce: number } | null>(null);
  const trigger = useRef<HTMLElement | null>(null);
  const qc = useQueryClient();

  const open = useCallback((req: ExportRequest, el: HTMLElement | null) => {
    trigger.current = el;
    setCurrent({ req, nonce: Date.now() });
  }, []);
  const close = useCallback(() => {
    setCurrent(null);
    window.setTimeout(() => trigger.current?.isConnected && trigger.current.focus({ preventScroll: true }), 0);
  }, []);

  const ready = useCallback((file: BuiltFile, req: RowsRequest, rows: number, previewed: boolean) => {
    toast.custom((id) => (
      <ReadyToast id={id} file={{ filename: file.filename, size: file.bytes.length }}
        onDownload={() => { saveFile(file); void logDownload(req, file, rows, previewed); }} />
    ), { duration: Infinity });
  }, []);

  /** Above the ten-second handoff: built in the background, kept on the server for 24 hours, the bell says when. */
  const background = useCallback(async (req: RowsRequest, opts: ExportOptions, selection: boolean, name: string) => {
    const id = toast.loading(`Preparing ${name} in the background`, {
      description: "Keep working. The bell, and an email if one is set up, will bring the link when it is ready",
    });
    try {
      const ds = await fetchRows({ ...req, purpose: "background" });
      const file = await buildInWorker(ds, req.format, opts, selection);
      const art = await uploadArtefact(req.source, file, ds.rows.length);
      toast.dismiss(id);
      toast.custom((tid) => (
        <ReadyToast id={tid} file={{ filename: file.filename, size: file.bytes.length }} href={`/api/exports/artefacts/${art.id}/file`} />
      ), { duration: Infinity });
      qc.invalidateQueries({ queryKey: ["notifications"] });
    } catch (e) {
      toast.error("The export could not be prepared", { id, description: e instanceof Error ? e.message : String(e), duration: 10_000 });
    }
  }, [qc]);

  return (
    <Ctx.Provider value={useMemo(() => ({ open }), [open])}>
      {children}
      {current && <ExportDialog key={current.nonce} req={current.req} onClose={close} onReady={ready} onBackground={background} />}
    </Ctx.Provider>
  );
}

/* ---------------------------------------------------------------- the dialog */
interface Built {
  key: string;
  ds: Dataset;
  file: BuiltFile;
  partial: boolean; // a large export's preview: the first rows only
}

function ExportDialog({ req, onClose, onReady, onBackground }: {
  req: ExportRequest;
  onClose: () => void;
  onReady: (file: BuiltFile, req: RowsRequest, rows: number, previewed: boolean) => void;
  onBackground: (req: RowsRequest, opts: ExportOptions, selection: boolean, name: string) => void;
}) {
  const { user } = useAuth();
  const selection = req.selection ?? [];
  const qs = new URLSearchParams({ ...req.params, selected: String(selection.length) }).toString();
  const meta = useQuery({
    queryKey: ["export-meta", req.source, qs],
    queryFn: () => api.get<SourceMeta>(`/exports/sources/${encodeURIComponent(req.source)}?${qs}`),
    staleTime: 0,
    retry: false,
  });
  const m = meta.data;

  // Everything resets on every opening (the provider mounts a fresh dialog); scope and items come from the source.
  const [scope, setScope] = useState<Scope>("filtered");
  const [format, setFormat] = useState<FormatKey>(req.defaultFormat ?? "xlsx");
  const [checked, setChecked] = useState<Set<string> | null>(null);
  const [opts, setOpts] = useState<ExportOptions>({ ...DEFAULT_OPTIONS, bundle: [...DEFAULT_OPTIONS.bundle] });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"export" | "preview" | null>(null);
  const [preview, setPreview] = useState<Built | null>(null);
  const [previewNote, setPreviewNote] = useState<string | null>(null);
  const cache = useRef<Built | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const previewBtn = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (m && checked === null) setChecked(new Set(m.columns.filter((c) => !c.locked).map((c) => c.key)));
  }, [m, checked]);

  const visible = m?.columns.filter((c) => !c.locked) ?? [];
  const locked = m?.columns.filter((c) => c.locked) ?? [];
  const chosen = visible.filter((c) => checked?.has(c.key)).map((c) => c.key);
  const unit = unitOf(m?.itemLabel ?? "Columns");
  const rows = m ? (scope === "filtered" ? m.filtered : scope === "all" ? m.all : m.selected) : 0;
  const show = optionsFor(format);
  const estimate = estimateBytes(rows, chosen.length, format, opts);
  const large = estimateSeconds(rows, chosen.length, format, opts.bundle) > HANDOFF_SECONDS;
  const refusal = !chosen.length ? `Pick at least one ${unit}` : format === "zip" && !opts.bundle.length ? EMPTY_BUNDLE : null;
  const key = JSON.stringify({ scope, format, chosen, opts, params: req.params, ids: scope === "selected" ? selection : [] });

  const set = <K extends keyof ExportOptions>(k: K, v: ExportOptions[K]) => setOpts((o) => ({ ...o, [k]: v }));
  const chooseFormat = (f: FormatKey) => {
    setFormat(f);
    if (f === "zip") set("compress", false); // a stale tick must not halve the estimate of an archive
  };
  // A message answers the request it was shown for: once the columns, format, scope or options change, it goes
  useEffect(() => setError(null), [key]);

  const rowsRequest = (purpose: RowsRequest["purpose"]): RowsRequest => ({
    source: req.source, scope, params: req.params, ids: scope === "selected" ? selection : [], columns: chosen, format, purpose,
    filters: req.filters, tz: timeZone(),
  });

  const build = async (purpose: "preview" | "export"): Promise<Built> => {
    if (cache.current?.key === key && (!cache.current.partial || purpose === "preview")) return cache.current;
    const partial = purpose === "preview" && large;
    const r = rowsRequest(purpose);
    const ds = await fetchRows(partial ? { ...r, limit: 200 } as RowsRequest : r);
    const file = await buildInWorker(ds, format, opts, scope === "selected");
    const built = { key, ds, file, partial };
    cache.current = built;
    return built;
  };

  const exportNow = async () => {
    if (refusal) {
      setError(refusal);
      return;
    }
    setError(null);
    if (large) {
      onBackground(rowsRequest("background"), opts, scope === "selected", m?.name ?? "the export");
      onClose();
      return;
    }
    setBusy("export");
    try {
      const b = await build("export");
      onReady(b.file, rowsRequest("export"), b.ds.rows.length, false);
      onClose();
    } catch (e) {
      setError(e instanceof ApiError || e instanceof Error ? e.message : "The export could not be prepared");
    } finally {
      setBusy(null);
    }
  };

  const openPreview = async () => {
    if (refusal) {
      setError(refusal);
      return;
    }
    setError(null);
    setPreviewNote(null);
    setBusy("preview");
    try {
      setPreview(await build("preview"));
    } catch {
      setPreview(null);
      setPreviewNote("The preview could not be built. You can still export.");
    } finally {
      setBusy(null);
    }
  };

  // Scope or format chosen inside the preview are the dialog's own values: rebuild what the preview shows.
  const previewKey = preview?.key;
  useEffect(() => {
    if (!preview || previewKey === key || refusal) return;
    let live = true;
    setBusy("preview");
    build("preview")
      .then((b) => live && setPreview(b))
      .catch(() => {
        if (!live) return;
        setPreview(null);
        setPreviewNote("The preview could not be built. You can still export.");
      })
      .finally(() => live && setBusy(null));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, previewKey]);

  const exportFromPreview = () => {
    if (!preview) return;
    if (preview.partial) {
      setPreview(null);
      void exportNow();
      return;
    }
    saveFile(preview.file);
    void logDownload(rowsRequest("export"), preview.file, preview.ds.rows.length, true);
    setPreview(null);
    onClose();
  };

  const closePreview = () => {
    setPreview(null);
    window.setTimeout(() => previewBtn.current?.focus({ preventScroll: true }), 0);
  };

  useEscape(!preview, ESC_RANK.dialog, () => busy !== "export" && onClose());

  // Modal: the page behind is inert, focus moves in and stays in, and returns to the trigger on close.
  useEffect(() => {
    const root = document.getElementById("root");
    root?.setAttribute("inert", "");
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const t = window.setTimeout(() => box.current?.focus({ preventScroll: true }), 20);
    return () => {
      clearTimeout(t);
      root?.removeAttribute("inert");
      document.body.style.overflow = prev;
    };
  }, []);
  const trap = (e: React.KeyboardEvent) => {
    if (e.key !== "Tab" || !box.current) return;
    const nodes = Array.from(box.current.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]):not([type="radio"]), input[type="radio"]:checked:not([disabled]), [tabindex="0"], a[href]'))
      .filter((n) => n.offsetParent !== null || n.classList.contains("xp-sr-input"));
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

  const summary = m
    ? `${plural(rows, "row")} · ${plural(chosen.length, unit)} · ${FORMAT[format].label} · about ${formatBytesShort(estimate)}`
    : "";
  const label = FORMAT[format].label;

  return createPortal(
    <div className="fixed inset-0 z-[65]">
      <div className="xp-backdrop anim-fade" onClick={() => busy !== "export" && onClose()} aria-hidden />
      <div ref={box} id="export-dialog" role="dialog" aria-modal="true" aria-labelledby="export-dialog-h" tabIndex={-1} onKeyDown={trap}
        className="xp-dialog" inert={preview ? true : undefined}>
        {/* header */}
        <div className="flex items-start justify-between gap-4 border-b border-border px-5 pb-4 pt-5 sm:px-6">
          <div className="min-w-0">
            <h2 id="export-dialog-h" className="text-[1.0625rem] font-semibold leading-6">Export</h2>
            <p className="mt-0.5 text-[0.8125rem] text-muted-foreground">
              {m ? <>from <b className="font-medium text-foreground">{m.name}</b> · {plural(m.filtered, "row")} match the current filter</> : meta.isError ? "This export is not available" : "Loading…"}
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="-mr-2 grid h-9 w-9 shrink-0 place-items-center rounded-lg text-faint hover:bg-hover hover:text-foreground">
            <X className="h-4 w-4" />
          </button>
        </div>

        {meta.isError ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-10 text-center">
            <AlertTriangle className="h-6 w-6 text-warning" />
            <p className="text-sm text-muted-foreground">{meta.error instanceof Error ? meta.error.message : "This export is not available"}</p>
          </div>
        ) : !m || !checked ? (
          <div className="grid flex-1 place-items-center p-16"><Spinner className="h-6 w-6" /></div>
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto">
            <div className="grid gap-x-8 gap-y-6 px-5 py-5 sm:px-6 min-[900px]:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
              {/* left: what to export, and which columns */}
              <div className="flex min-w-0 flex-col gap-6">
                <section aria-labelledby="xp-scope-h">
                  <h3 id="xp-scope-h" className="text-[0.8125rem] font-semibold">What to export</h3>
                  <p className="mb-2.5 mt-0.5 text-xs text-faint">The current filter travels with the file, so nobody has to guess what was left out.</p>
                  <div role="radiogroup" aria-labelledby="xp-scope-h" className={cn("grid gap-2", m.scopes.length > 1 && "sm:grid-cols-2")}>
                    {m.scopes.map((s) => {
                      const n = s === "filtered" ? m.filtered : s === "all" ? m.all : m.selected;
                      const off = s === "selected" && n === 0;
                      return (
                        <label key={s} className={cn("xp-choice", m.scopes.length === 1 && "col-span-full")}>
                          <input type="radio" name="xp-scope" value={s} className="xp-sr-input" checked={scope === s} disabled={off} onChange={() => setScope(s)} />
                          <span className="min-w-0 flex-1">
                            <span className="xp-choice-title block text-[0.8125rem]">{SCOPE_TITLE[s]}</span>
                            <span className="tabular block text-xs text-faint">{plural(n, "row")}</span>
                          </span>
                        </label>
                      );
                    })}
                  </div>
                </section>

                <section aria-labelledby="xp-items-h">
                  <div className="flex items-baseline justify-between gap-3">
                    <h3 id="xp-items-h" className="text-[0.8125rem] font-semibold">{m.itemLabel}</h3>
                    <button type="button" className="text-xs font-medium text-primary hover:underline"
                      onClick={() => setChecked(chosen.length ? new Set() : new Set(visible.map((c) => c.key)))}>
                      {chosen.length ? "Clear all" : "Select all"}
                    </button>
                  </div>
                  <p className="mb-2 mt-0.5 text-xs text-faint">{chosen.length} of {visible.length} selected, in the order shown on screen</p>
                  {error && error !== EMPTY_BUNDLE && (
                    <p role="alert" className="mb-2 flex items-center gap-2 rounded-lg bg-destructive-soft px-3 py-2 text-[0.8125rem] text-destructive">
                      <AlertTriangle className="h-4 w-4 shrink-0" /> {error}
                    </p>
                  )}
                  <ul aria-labelledby="xp-items-h" className="max-h-[17rem] overflow-y-auto rounded-[10px] border border-border p-1 max-[899px]:max-h-none">
                    {visible.map((c) => (
                      <li key={c.key}>
                        <label htmlFor={`xp-item-${c.key}`} className="flex min-h-8.5 cursor-pointer items-center gap-2.5 rounded-lg px-2 text-[0.8125rem] hover:bg-hover pointer-coarse:min-h-10">
                          <input id={`xp-item-${c.key}`} type="checkbox" name="item" value={c.key} checked={checked.has(c.key)}
                            onChange={(e) => setChecked((s) => {
                              const next = new Set(s);
                              if (e.target.checked) next.add(c.key);
                              else next.delete(c.key);
                              return next;
                            })} />
                          <span className="min-w-0 flex-1 truncate">{c.label}</span>
                        </label>
                      </li>
                    ))}
                    {locked.map((c) => (
                      <li key={c.key} className="flex min-h-8.5 items-center gap-2.5 px-2 text-[0.8125rem] text-faint">
                        <Lock className="h-3.5 w-3.5 shrink-0" role="img" aria-label="Hidden by your role"><title>Hidden by your role</title></Lock>
                        <span className="min-w-0 flex-1 truncate">{c.label}</span>
                      </li>
                    ))}
                  </ul>
                  {locked.length > 0 && (
                    <p className="mt-2 text-xs text-faint">{locked.map((c) => c.label).join(", ")} {locked.length === 1 ? "is" : "are"} hidden by your role ({roleLabel(user?.role)}) and {locked.length === 1 ? "is" : "are"} not exported.</p>
                  )}
                </section>
              </div>

              {/* right: format, what you will get, options */}
              <div className="flex min-w-0 flex-col gap-6">
                <section aria-labelledby="xp-format-h">
                  <h3 id="xp-format-h" className="text-[0.8125rem] font-semibold">Format</h3>
                  <p className="mb-2.5 mt-0.5 text-xs text-faint">Pick one. What you get changes with it, see below.</p>
                  <div role="radiogroup" aria-labelledby="xp-format-h" className="xp-fmt-grid">
                    {FORMATS.map((f) => (
                      <label key={f.key} className="xp-fmt">
                        <input type="radio" name="xp-format" value={f.key} className="xp-sr-input" checked={format === f.key} onChange={() => chooseFormat(f.key)} />
                        <FormatIcon format={f.key} selected={format === f.key} />
                        <span className="min-w-0 truncate">{f.label}</span>
                      </label>
                    ))}
                  </div>
                </section>

                <section aria-label="What you will get" className="rounded-[12px] bg-sunken p-4 shadow-[inset_0_0_0_1px_var(--border)]">
                  <h3 className="text-[0.8125rem] font-semibold">What you will get</h3>
                  <ul className="mt-2 space-y-1.5 text-[0.8125rem] text-muted-foreground">
                    {FORMAT[format].promises.map((p) => (
                      <li key={p} className="flex gap-2"><CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" aria-hidden />{p}</li>
                    ))}
                  </ul>
                  <p className="mt-2.5 text-xs text-faint">Always: every chosen {unit} in the order shown, full values never cut, empty cells left empty, and only what your role may see.</p>
                </section>

                <section aria-labelledby="xp-opts-h">
                  <h3 id="xp-opts-h" className="text-[0.8125rem] font-semibold">Options</h3>
                  <p className="mb-3 mt-0.5 text-xs text-faint">Only the ones this format understands are shown.</p>
                  <div className="grid gap-3 sm:grid-cols-2">
                    {show.delimiter && <Field label="Delimiter" id="opt-delimiter">
                      <Select id="opt-delimiter" className="w-full" value={opts.delimiter} onChange={(v) => set("delimiter", v)}
                        options={[{ value: "comma", label: "Comma ," }, { value: "semicolon", label: "Semicolon ;" }, { value: "tab", label: "Tab" }, { value: "pipe", label: "Pipe |" }]} />
                    </Field>}
                    {show.encoding && <Field label="Encoding" id="opt-encoding">
                      <Select id="opt-encoding" className="w-full" value={opts.encoding} onChange={(v) => set("encoding", v)}
                        options={[{ value: "utf-8-bom", label: "UTF-8 with BOM (opens right in Excel)" }, { value: "utf-8", label: "UTF-8" }, { value: "windows-1252", label: "Windows-1252" }]} />
                    </Field>}
                    {show.dateFormat && <Field label="Date format" id="opt-date">
                      <Select id="opt-date" className="w-full" value={opts.dateFormat} onChange={(v) => set("dateFormat", v)}
                        options={[{ value: "iso", label: "ISO 8601: 2026-09-23" }, { value: "dmy", label: "DD/MM/YYYY: 23/09/2026" }, { value: "mdy", label: "MM/DD/YYYY: 09/23/2026" }]} />
                    </Field>}
                    {show.orientation && <Field label="Page orientation" id="opt-orientation">
                      <Select id="opt-orientation" className="w-full" value={opts.orientation} onChange={(v) => set("orientation", v)}
                        options={[{ value: "auto", label: "Auto: landscape when the table is wide" }, { value: "landscape", label: "Landscape" }, { value: "portrait", label: "Portrait" }]} />
                    </Field>}
                    {show.compression && <Field label="Compression" id="opt-compression">
                      <Select id="opt-compression" className="w-full" value={opts.compression} onChange={(v) => set("compression", v)}
                        options={[{ value: "snappy", label: "Snappy: fastest to read" }, { value: "zstd", label: "Zstandard: smallest file" }, { value: "gzip", label: "gzip: widest support" }, { value: "none", label: "None" }]} />
                    </Field>}
                  </div>
                  {show.bundle && (
                    <fieldset className="mt-3">
                      <legend className="mb-1.5 text-xs font-medium text-muted-foreground">In the archive</legend>
                      {error === EMPTY_BUNDLE && (
                        <p role="alert" className="mb-2 flex items-center gap-2 rounded-lg bg-destructive-soft px-3 py-2 text-[0.8125rem] text-destructive">
                          <AlertTriangle className="h-4 w-4 shrink-0" /> {EMPTY_BUNDLE}
                        </p>
                      )}
                      <div className="grid gap-1 sm:grid-cols-2">
                        {BUNDLE_FORMATS.map((f) => (
                          <Check key={f} id={`opt-bundle-${f}`} label={`${FORMAT[f].label} (.${FORMAT[f].ext})`} checked={opts.bundle.includes(f)}
                            onChange={(on) => set("bundle", on ? BUNDLE_FORMATS.filter((x) => x === f || opts.bundle.includes(x)) : opts.bundle.filter((x) => x !== f))} />
                        ))}
                      </div>
                    </fieldset>
                  )}
                  <div className="mt-3 grid gap-1">
                    {show.sheetPerGroup && m.groupBy && visible.some((c) => c.key === m.groupBy) && (
                      <Check id="opt-sheets" label={`One sheet per ${(visible.find((c) => c.key === m.groupBy)?.label ?? "group").toLowerCase()}`} checked={opts.sheetPerGroup} onChange={(v) => set("sheetPerGroup", v)} />
                    )}
                    <Check id="opt-cover" label="Include the filter summary" checked={opts.cover} onChange={(v) => set("cover", v)} />
                    {show.compress && <Check id="opt-compress" label="Compress as .zip" checked={opts.compress} onChange={(v) => set("compress", v)} />}
                  </div>
                </section>
              </div>
            </div>
          </div>
        )}

        {/* footer */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-5 py-3.5 sm:px-6">
          <div className="min-w-0 flex-1 basis-60">
            <p className="tabular text-[0.8125rem] text-muted-foreground" aria-live="polite">{summary}</p>
            {large && m && <p className="text-xs text-faint">Large export: it is prepared in the background and the bell tells you when it is ready.</p>}
            {previewNote && <p role="status" className="text-xs text-warning">{previewNote}</p>}
          </div>
          <div className="flex flex-wrap items-center gap-2 max-sm:w-full">
            <Button variant="ghost" onClick={onClose} disabled={busy === "export"}>Cancel</Button>
            <Button ref={previewBtn} variant="outline" aria-haspopup="dialog" aria-controls="export-preview" disabled={!m || !!refusal || busy !== null}
              title={refusal ?? undefined} aria-describedby={refusal ? "xp-refusal" : undefined} onClick={openPreview} className="max-sm:flex-1">
              {busy === "preview" ? <><Spinner className="h-3.5 w-3.5" /> Preparing…</> : <><Eye /> Preview {label}</>}
            </Button>
            <Button onClick={exportNow} disabled={!m || busy !== null} loading={busy === "export"} className="max-sm:flex-1">
              {busy === "export" ? "Preparing…" : "Export"}
            </Button>
            {refusal && <span id="xp-refusal" className="sr-only">{refusal}</span>}
          </div>
        </div>
      </div>

      {preview && m && (
        <ExportPreview
          built={preview}
          sourceName={m.name}
          scopes={m.scopes}
          counts={{ filtered: m.filtered, all: m.all, selected: m.selected }}
          scope={scope}
          onScope={setScope}
          format={format}
          onFormat={chooseFormat}
          busy={busy === "preview"}
          estimate={estimate}
          encoding={opts.encoding}
          delimiter={format === "tsv" ? "tab" : opts.delimiter}
          onExport={exportFromPreview}
          onClose={closePreview}
        />
      )}
    </div>,
    document.body,
  );
}

function Field({ label, id, children }: { label: string; id: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="mb-1 block text-xs font-medium text-muted-foreground">{label}</label>
      {children}
    </div>
  );
}

function Check({ id, label, checked, onChange }: { id: string; label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label htmlFor={id} className="flex min-h-8 cursor-pointer items-center gap-2.5 rounded-lg px-1 text-[0.8125rem] hover:bg-hover pointer-coarse:min-h-10">
      <input id={id} type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
    </label>
  );
}
