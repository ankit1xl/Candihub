/* featureos:scheduled-reports-module@1.0.10 */
// The live preview (parts 13, 23, 66, 67): Email, PDF and Excel, drawn from the form before anything is saved, by the
// same functions that make the real send. Email and workbook are the server's HTML in a frame with no script; the
// PDF is the real file, drawn page by page with pdf.js. Each frame takes its content's height, so the page stays the
// one scroller (part 36); inside the workbook only its sheet window scrolls (part 116).
import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, FileSpreadsheet, FileText, Loader2, Mail } from "lucide-react";
import { Button, Card, Skeleton, Tabs } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { fetchReportBlob, previewPdfUrl, saveBlob, type PreviewOut, type ReportDefinition } from "@/lib/reports";
import { canonical } from "@/lib/reportsForm";
import { Note } from "../common";

export type PreviewTab = "email" | "pdf" | "excel";

export interface PreviewState {
  data: PreviewOut | null;
  /** The settled form the data (or the request in flight) is for. */
  def: ReportDefinition;
  fetching: boolean;
  error: unknown;
  retry: () => void;
}

export function Preview({ state, tab, onTab, onGoFormats }: {
  state: PreviewState;
  tab: PreviewTab;
  onTab: (t: PreviewTab) => void;
  onGoFormats: () => void;
}) {
  const { data, def } = state;
  const limited = state.error instanceof ApiError && state.error.status === 429;
  return (
    <section className="rp-preview" aria-labelledby="rp-pv-h">
      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 pb-3 pt-4">
          <h2 id="rp-pv-h" className="flex items-center gap-2 text-sm font-medium">
            Preview
            <span className="inline-flex items-center gap-1.5 text-[0.78125rem] font-normal text-faint">
              {state.fetching ? <><Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> Updating…</> : "Updates as you type"}
            </span>
          </h2>
          <Tabs value={tab} onChange={onTab} items={[
            { value: "email", label: <span className="inline-flex items-center gap-1.5"><Mail className="h-3.5 w-3.5" aria-hidden />Email</span> },
            { value: "pdf", label: <span className="inline-flex items-center gap-1.5"><FileText className="h-3.5 w-3.5" aria-hidden />PDF</span> },
            { value: "excel", label: <span className="inline-flex items-center gap-1.5"><FileSpreadsheet className="h-3.5 w-3.5" aria-hidden />Excel</span> },
          ]} />
        </div>
        <div className="px-3 pb-3 sm:px-4 sm:pb-4" role="tabpanel" aria-label={`${tab === "email" ? "Email" : tab === "pdf" ? "PDF" : "Excel"} preview`}>
          {state.error && !data ? (
            limited ? (
              <Note>The preview was asked for many times in a short while, so it is paused. It draws again by itself in a minute.</Note>
            ) : (
              <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
                <p className="font-medium">Could not draw the preview.</p>
                <p className="mt-0.5 opacity-90">{state.error instanceof Error ? state.error.message : ""}</p>
                <Button variant="outline" size="sm" className="rp-target mt-3" onClick={state.retry}>Try again</Button>
              </div>
            )
          ) : !data ? (
            <div className="space-y-2" aria-busy="true" aria-label="Drawing the preview">
              <Skeleton className="h-16" />
              <Skeleton className="h-64" />
            </div>
          ) : tab === "email" ? (
            <EmailTab data={data} def={def} />
          ) : tab === "pdf" ? (
            <PdfTab def={def} onGoFormats={onGoFormats} />
          ) : (
            <ExcelTab data={data} def={def} onGoFormats={onGoFormats} />
          )}
          {data && state.error && !limited ? (
            <p className="mt-2 text-[0.8125rem] text-destructive">
              Could not update the preview; this is the last one drawn. <button type="button" className="rp-linkbtn" onClick={state.retry}>Try again</button>
            </p>
          ) : null}
          {data && limited && <p className="mt-2 text-[0.8125rem] text-muted-foreground">Paused for a minute: the preview was asked for many times in a short while. This is the last one drawn.</p>}
        </div>
      </Card>
      {/* The one caveat the preview carries (part 23) */}
      <p className="mt-2 px-1 text-[0.8125rem] leading-5 text-muted-foreground">
        A sample: today's figures for the dates the next email covers. Each real email counts again when it is sent.
      </p>
      <p className="sr-only" aria-live="polite">{data && !state.fetching ? `Preview updated: ${data.subject}` : ""}</p>
    </section>
  );
}

function EmailTab({ data, def }: { data: PreviewOut; def: ReportDefinition }) {
  const n = def.recipients.length;
  return (
    <div className="space-y-3">
      <dl className="rp-mailhead">
        <dt>Subject</dt>
        <dd className="font-medium">{data.subject}</dd>
        <dt>To</dt>
        <dd>{n ? `${n} ${n === 1 ? "address" : "addresses"}, each in its own email with its own stop link` : "Nobody yet: add addresses in step 2"}</dd>
        <dt>When</dt>
        <dd>{data.next_runs[0]?.display ?? "Once the schedule is complete"}{data.period_label ? ` · covers ${data.period_label}` : ""}</dd>
      </dl>
      <Frame html={data.email_html} title="The email as it will arrive" />
    </div>
  );
}

function ExcelTab({ data, def, onGoFormats }: { data: PreviewOut; def: ReportDefinition; onGoFormats: () => void }) {
  return (
    <div className="space-y-3">
      {!def.formats.xlsx && (
        <Note>
          Excel is off for this report, so no workbook is sent. This is what it would hold.{" "}
          <button type="button" className="rp-linkbtn" onClick={onGoFormats}>Tick Excel in step 4</button>
        </Note>
      )}
      <Frame html={data.workbook_html} title="The Excel workbook, sheet by sheet" />
    </div>
  );
}

/** The server's HTML in a frame with no script; it takes its content's height, and follows it when that changes. */
function Frame({ html, title }: { html: string; title: string }) {
  const ref = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState<number | null>(null);
  const observer = useRef<ResizeObserver | null>(null);

  const measure = useCallback(() => {
    const doc = ref.current?.contentDocument;
    if (!doc?.documentElement) return;
    const h = Math.ceil(Math.max(doc.documentElement.scrollHeight, doc.body?.scrollHeight ?? 0));
    if (h > 0) setHeight((old) => (old === h ? old : h));
  }, []);

  const onLoad = () => {
    measure();
    observer.current?.disconnect();
    const doc = ref.current?.contentDocument;
    if (doc?.documentElement && typeof ResizeObserver !== "undefined") {
      observer.current = new ResizeObserver(() => measure());
      observer.current.observe(doc.documentElement);
      if (doc.body) observer.current.observe(doc.body);
    }
  };
  useEffect(() => () => observer.current?.disconnect(), []);

  return (
    <iframe
      ref={ref}
      title={title}
      className="rp-frame"
      // No script runs inside; same origin only so the page can read the content's height and size the frame to it.
      sandbox="allow-same-origin"
      srcDoc={html}
      onLoad={onLoad}
      style={height ? { height } : { height: "32rem" }}
    />
  );
}

/** The real PDF, from the PDF engine, drawn page by page; downloads as the file. Its bytes stay in memory only. */
function PdfTab({ def, onGoFormats }: { def: ReportDefinition; onGoFormats: () => void }) {
  const key = canonical(def);
  const pdf = useQuery({
    queryKey: ["reports", "preview-pdf", key],
    queryFn: () => fetchReportBlob(previewPdfUrl, { definition: def }),
    enabled: def.formats.pdf,
    staleTime: Infinity,
    gcTime: 60_000,
    retry: false,
  });
  if (!def.formats.pdf) {
    return (
      <Note>
        PDF is off for this report, so no PDF is sent.{" "}
        <button type="button" className="rp-linkbtn" onClick={onGoFormats}>Tick PDF in step 4</button> to send one.
      </Note>
    );
  }
  if (pdf.isError) {
    const e = pdf.error;
    const refused = e instanceof ApiError && e.status === 422;
    return refused ? (
      <Note>
        The PDF was not drawn, because {e.message.replace(/\.$/, "").replace(/^\w/, (c) => c.toLowerCase())}.{" "}
        <button type="button" className="rp-linkbtn" onClick={onGoFormats}>Go to the formats</button>
      </Note>
    ) : e instanceof ApiError && e.status === 429 ? (
      <Note>The PDF was asked for many times in a short while, so it is paused. <button type="button" className="rp-linkbtn" onClick={() => pdf.refetch()}>Draw it again</button></Note>
    ) : (
      <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
        <p className="font-medium">Could not make the PDF.</p>
        <Button variant="outline" size="sm" className="rp-target mt-3" onClick={() => pdf.refetch()}>Try again</Button>
      </div>
    );
  }
  if (!pdf.data) {
    return <div className="space-y-2" aria-busy="true" aria-label="Making the PDF"><Skeleton className="h-10" /><Skeleton className="aspect-[1/1.414] w-full" /></div>;
  }
  return <PdfPages blob={pdf.data.blob} name={pdf.data.name} />;
}

const CAP_PAGES = 30;

function PdfPages({ blob, name }: { blob: Blob; name: string }) {
  const [pages, setPages] = useState<{ url: string; w: number; h: number }[] | null>(null);
  const [count, setCount] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    setPages(null);
    setFailed(false);
    (async () => {
      const bytes = new Uint8Array(await blob.arrayBuffer());
      const pdfjs = await import("pdfjs-dist");
      const workerUrl = (await import("pdfjs-dist/build/pdf.worker.min.mjs?url")).default;
      pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;
      const task = pdfjs.getDocument({ data: bytes });
      const doc = await task.promise;
      const out: { url: string; w: number; h: number }[] = [];
      for (let i = 1; i <= Math.min(doc.numPages, CAP_PAGES) && live; i++) {
        const page = await doc.getPage(i);
        const vp = page.getViewport({ scale: 1.5 });
        const canvas = document.createElement("canvas");
        canvas.width = Math.ceil(vp.width);
        canvas.height = Math.ceil(vp.height);
        await page.render({ canvas, viewport: vp, intent: "print" }).promise;
        // A data URL, not an object URL: nothing is left to revoke when the tab changes (part 66).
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
  }, [blob]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] bg-sunken px-3 py-2">
        <span className="min-w-0 text-[0.8125rem] [overflow-wrap:anywhere]">
          <FileText className="mr-1.5 inline h-4 w-4 align-[-3px] text-destructive" aria-hidden />
          {name} <span className="text-muted-foreground">· {formatSize(blob.size)}{pages ? ` · ${count} ${count === 1 ? "page" : "pages"}` : ""}</span>
        </span>
        <Button variant="outline" size="sm" className="rp-target" onClick={() => saveBlob(blob, name)}><Download aria-hidden /> Download</Button>
      </div>
      {failed ? (
        <Note>The PDF was made, but this browser could not draw it here. Download it to open it.</Note>
      ) : !pages ? (
        <Skeleton className="aspect-[1/1.414] w-full" />
      ) : (
        <ol className="space-y-3" aria-label="PDF pages">
          {pages.map((p, i) => (
            <li key={i}>
              <img src={p.url} alt={`Page ${i + 1} of ${count}`} className="rp-pdf-page" style={{ aspectRatio: `${p.w} / ${p.h}` }} />
              <p className="mt-1 text-center text-xs text-faint">Page {i + 1} of {count}</p>
            </li>
          ))}
          {count > pages.length && <li className="text-center text-[0.8125rem] text-muted-foreground">The first {pages.length} of {count} pages are shown here. Download the PDF for all of them.</li>}
        </ol>
      )}
    </div>
  );
}

function formatSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
