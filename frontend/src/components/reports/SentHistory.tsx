/* featureos:scheduled-reports-module@1.0.10 */
// Sent history (part 7): every email that went out, with its result per recipient and the files it carried. A row
// opens its details at /reports/sent/:runId (a deep link); ?report=<id> shows one report's sends.
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, FileSpreadsheet, FileText, Inbox, X } from "lucide-react";
import { Button, Card, Dialog, EmptyState, Skeleton } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { fetchReportBlob, reportKeys, reportsApi, reportsHref, runFileUrl, saveBlob, type RunDetail, type RunRow } from "@/lib/reports";
import { whenLabel } from "@/lib/reportsSchedule";
import { cn } from "@/lib/utils";
import { DeliveryBadge, isRefusal, refusalText, RunStatusBadge } from "./common";

const PAGE = 25;
const KIND: Record<RunRow["kind"], string> = { scheduled: "On schedule", send_now: "Sent now", test: "Test" };
const rowLinkId = (id: number) => `rp-run-${id}`;

export function SentHistory({ zone, openId }: { zone: string; openId: number | null }) {
  const { search } = useLocation();
  const navigate = useNavigate();
  const params = useMemo(() => new URLSearchParams(search), [search]);
  const reportId = Number(params.get("report")) || null;
  const pageNo = Math.max(1, Number(params.get("page")) || 1);
  const offset = (pageNo - 1) * PAGE;

  const runs = useQuery({
    queryKey: reportKeys.runs(reportId, offset),
    queryFn: () => reportsApi.runs(reportId, PAGE, offset),
    placeholderData: keepPreviousData,
    // A send on its way changes by itself: checked every few seconds until it settles.
    refetchInterval: (q) => (q.state.data?.items.some((r) => r.status === "building" || r.status === "sending") ? 4000 : false),
  });
  const data = runs.data;
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE)) : 1;

  const setPage = (p: number) => {
    const next = new URLSearchParams(search);
    if (p <= 1) next.delete("page");
    else next.set("page", String(p));
    const s = next.toString();
    navigate(`${reportsHref.sent()}${s ? `?${s}` : ""}`, { replace: true });
  };

  // Focus goes back to the row whose details closed.
  const lastOpen = useRef<number | null>(openId);
  useEffect(() => {
    const was = lastOpen.current;
    lastOpen.current = openId;
    if (was !== null && openId === null) requestAnimationFrame(() => document.getElementById(rowLinkId(was))?.focus({ preventScroll: true }));
  }, [openId]);

  const reportName = reportId ? data?.items[0]?.report_name : null;

  return (
    <div className="space-y-4">
      {reportId && (
        <div className="flex flex-wrap items-center gap-2 text-[0.8125rem]">
          <span className="text-muted-foreground">Showing the emails of {reportName ? <b className="font-medium text-foreground">“{reportName}”</b> : "one report"}.</span>
          <Button variant="outline" size="sm" className="rp-target" onClick={() => navigate(reportsHref.sent())}>
            <X aria-hidden /> Show every report
          </Button>
        </div>
      )}

      <Card className="overflow-hidden">
        {runs.isError && !data ? (
          <div className="p-5">
            <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
              <p className="font-medium">Could not load Sent history.</p>
              <Button variant="outline" size="sm" className="rp-target mt-3" onClick={() => runs.refetch()}>Try again</Button>
            </div>
          </div>
        ) : !data ? (
          <div className="space-y-2 p-4" aria-busy="true" aria-label="Loading Sent history">
            {Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-12" />)}
          </div>
        ) : data.items.length === 0 ? (
          <EmptyState icon={<Inbox />} title="Nothing sent yet."
            description="Every email a report sends shows here, with its result for each recipient. Tests show here too." />
        ) : (
          <div className={cn("rp-tablebox transition-opacity duration-150", runs.isPlaceholderData && "opacity-60")} aria-busy={runs.isPlaceholderData}>
            <table className="rp-table w-full border-separate border-spacing-0 text-sm">
              <caption className="sr-only">Emails sent by scheduled reports</caption>
              <thead>
                <tr>
                  {["Report", "Covers", "How", "Result", "Recipients", "Files", "When"].map((h) => (
                    <th key={h} scope="col" className="h-9 whitespace-nowrap border-b border-border px-4 text-left text-[0.78125rem] font-normal text-faint first:pl-5 last:pr-5">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.items.map((r) => (
                  <RunLine key={r.id} r={r} zone={zone} search={search} onOpen={() => navigate(`${reportsHref.sentRun(r.id)}${search}`)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {data && data.total > 0 && (
        <nav aria-label="Pages of Sent history" className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-[0.8125rem] text-muted-foreground" aria-live="polite">
            Showing <span className="tabular">{offset + 1}–{offset + data.items.length}</span> of <span className="tabular">{data.total.toLocaleString("en-US")}</span>
          </p>
          {pages > 1 && (
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" className="rp-target" disabled={pageNo <= 1} onClick={() => setPage(pageNo - 1)}><ChevronLeft aria-hidden /> Previous</Button>
              <span className="tabular text-[0.8125rem] text-muted-foreground">Page {pageNo} of {pages}</span>
              <Button variant="outline" size="sm" className="rp-target" disabled={pageNo >= pages} onClick={() => setPage(pageNo + 1)}>Next <ChevronRight aria-hidden /></Button>
            </div>
          )}
        </nav>
      )}

      <RunDialog id={openId} zone={zone} onClose={() => navigate(`${reportsHref.sent()}${search}`)} />
    </div>
  );
}

function recipientsWords(c: RunRow["recipients"]): string {
  const bits = [`${c.sent} of ${c.total} delivered`];
  if (c.failed) bits.push(`${c.failed} failed`);
  if (c.stopped) bits.push(`${c.stopped} stopped`);
  if (c.skipped) bits.push(`${c.skipped} skipped`);
  return bits.join(" · ");
}

function filesWords(r: RunRow): string {
  const names = [r.files.pdf && "PDF", r.files.xlsx && "Excel"].filter(Boolean).join(" + ");
  if (!names) return "No files";
  if (!r.files_kept) return `${names} · removed after 31 days`;
  return `${names} · ${r.attached ? "attached" : "as a link"}`;
}

function RunLine({ r, zone, search, onOpen }: { r: RunRow; zone: string; search: string; onOpen: () => void }) {
  const cell = "border-b border-border px-4 py-3 align-top first:pl-5 last:pr-5";
  return (
    <tr className="rp-click" onClick={onOpen}>
      <td className={cn(cell, "min-w-48 max-w-[26rem]")} data-label="Report">
        <span className="block min-w-0">
          <Link id={rowLinkId(r.id)} to={`${reportsHref.sentRun(r.id)}${search}`} onClick={(e) => e.stopPropagation()}
            className="rounded-sm font-medium text-foreground underline-offset-2 [overflow-wrap:anywhere] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {r.report_name}
          </Link>
          {r.subject && <span className="mt-0.5 block text-[0.8125rem] leading-5 text-muted-foreground [overflow-wrap:anywhere]">{r.subject}</span>}
          {/* A test sent from a form that was never saved has no report either: it must not read as "deleted". */}
          {r.report_id === null && (
            <span className="mt-0.5 block text-xs leading-4 text-faint">
              {r.kind === "test" ? "A test of a report that was not saved, or was deleted since." : "The report was deleted; its history stays."}
            </span>
          )}
        </span>
      </td>
      <td className={cn(cell, "min-w-32 text-[0.8125rem] leading-5 text-muted-foreground")} data-label="Covers"><span>{r.period_label ?? "—"}</span></td>
      <td className={cn(cell, "whitespace-nowrap text-[0.8125rem]")} data-label="How"><span>{KIND[r.kind] ?? r.kind}</span></td>
      <td className={cn(cell, "min-w-32")} data-label="Result">
        <span className="flex flex-col items-start gap-1">
          <RunStatusBadge status={r.status} />
          {r.reason && <span className="text-[0.8125rem] leading-5 text-muted-foreground [overflow-wrap:anywhere]">{r.reason}</span>}
        </span>
      </td>
      <td className={cn(cell, "min-w-36 text-[0.8125rem] leading-5")} data-label="Recipients"><span>{recipientsWords(r.recipients)}</span></td>
      <td className={cn(cell, "min-w-32 text-[0.8125rem] leading-5 text-muted-foreground")} data-label="Files"><span>{filesWords(r)}</span></td>
      <td className={cn(cell, "min-w-36 text-[0.8125rem] leading-5 text-muted-foreground")} data-label="When"><span>{whenLabel(r.finished_at ?? r.created_at, zone)}</span></td>
    </tr>
  );
}

/** One send's details: what it covered, each recipient's result in the server's own words, and its files. */
function RunDialog({ id, zone, onClose }: { id: number | null; zone: string; onClose: () => void }) {
  const run = useQuery({
    queryKey: reportKeys.run(id ?? 0),
    queryFn: () => reportsApi.run(id!),
    enabled: id !== null,
    refetchInterval: (q) => (q.state.data && (q.state.data.status === "building" || q.state.data.status === "sending") ? 3000 : false),
  });
  const gone = run.error instanceof ApiError && run.error.status === 404;
  const d = run.data;
  return (
    <Dialog
      open={id !== null}
      onClose={onClose}
      wide
      title={d ? d.report_name : gone ? "This email is not available" : "Email details"}
      description={d?.subject ?? undefined}
      footer={<Button variant="outline" className="rp-target" onClick={onClose}>Close</Button>}
    >
      {gone ? (
        <p role="alert" className="text-sm text-muted-foreground">
          There is no such email in Sent history, or it belongs to another workspace. <Link className="rp-linkbtn" to={reportsHref.sent()} onClick={onClose}>Show Sent history</Link>
        </p>
      ) : run.isError && !d ? (
        <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
          <p className="font-medium">Could not load this email.</p>
          <Button variant="outline" size="sm" className="rp-target mt-3" onClick={() => run.refetch()}>Try again</Button>
        </div>
      ) : !d ? (
        <div className="space-y-2" aria-busy="true" aria-label="Loading the email">{Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-9" />)}</div>
      ) : (
        <RunBody d={d} zone={zone} />
      )}
    </Dialog>
  );
}

function RunBody({ d, zone }: { d: RunDetail; zone: string }) {
  const [fileError, setFileError] = useState<string | null>(null);
  const [loading, setLoading] = useState<"pdf" | "xlsx" | null>(null);
  const download = async (kind: "pdf" | "xlsx") => {
    setFileError(null);
    setLoading(kind);
    try {
      const { blob, name } = await fetchReportBlob(runFileUrl(d.id, kind));
      saveBlob(blob, name);
    } catch (e) {
      setFileError(isRefusal(e) || (e instanceof ApiError && e.status === 404)
        ? `The ${kind === "pdf" ? "PDF" : "Excel file"} was not downloaded, because ${e instanceof ApiError && e.status === 404 ? "it is no longer kept (files are kept for 31 days)" : refusalText(e).toLowerCase()}.`
        : `Could not download the ${kind === "pdf" ? "PDF" : "Excel file"}. Try again.`);
    } finally {
      setLoading(null);
    }
  };
  return (
    <div className="space-y-5">
      <dl className="rp-mailhead">
        <dt>Result</dt>
        <dd className="flex flex-wrap items-center gap-2"><RunStatusBadge status={d.status} />{d.reason && <span className="text-muted-foreground">{d.reason}</span>}</dd>
        <dt>How</dt>
        <dd>{KIND[d.kind] ?? d.kind}</dd>
        <dt>Covers</dt>
        <dd>{d.period_label ?? "—"}</dd>
        {d.covers && (<><dt>About</dt><dd>{d.covers}</dd></>)}
        <dt>Made</dt>
        <dd>{whenLabel(d.created_at, zone)}</dd>
        <dt>Finished</dt>
        <dd>{d.finished_at ? whenLabel(d.finished_at, zone) : "Not yet"}</dd>
      </dl>

      <section aria-labelledby="rp-run-files">
        <h3 id="rp-run-files" className="mb-2 text-sm font-medium">Files</h3>
        {!d.files.pdf && !d.files.xlsx ? (
          <p className="text-[0.8125rem] text-muted-foreground">This email carried no files.</p>
        ) : !d.files_kept ? (
          <p className="text-[0.8125rem] text-muted-foreground">The files of a send are kept for 31 days; these have been removed. The row stays.</p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {d.files.pdf && <Button variant="outline" className="rp-target" loading={loading === "pdf"} onClick={() => download("pdf")}><FileText aria-hidden /> Download PDF</Button>}
            {d.files.xlsx && <Button variant="outline" className="rp-target" loading={loading === "xlsx"} onClick={() => download("xlsx")}><FileSpreadsheet aria-hidden /> Download Excel</Button>}
            <span className="self-center text-[0.8125rem] text-muted-foreground">{d.attached ? "They were attached to the email." : "They were sent as links, not attachments."}</span>
          </div>
        )}
        {fileError && <p role="alert" className="mt-2 text-[0.8125rem] text-destructive">{fileError}</p>}
      </section>

      <section aria-labelledby="rp-run-to">
        <h3 id="rp-run-to" className="mb-2 text-sm font-medium">Each recipient <span className="font-normal text-muted-foreground">· {d.deliveries.length}</span></h3>
        {d.deliveries.length === 0 ? (
          <p className="text-[0.8125rem] text-muted-foreground">No email went out for this send.{d.reason ? ` ${d.reason}` : ""}</p>
        ) : (
          <div className="rp-tablebox rounded-xl shadow-raise">
            <table className="rp-table w-full border-separate border-spacing-0 text-sm">
              <caption className="sr-only">Result for each recipient</caption>
              <thead>
                <tr>
                  {["Address", "Result", "What the mail server said", "When"].map((h) => (
                    <th key={h} scope="col" className="h-9 whitespace-nowrap border-b border-border px-4 text-left text-[0.78125rem] font-normal text-faint first:pl-4 last:pr-4">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {d.deliveries.map((x, i) => (
                  <tr key={`${x.address}-${i}`}>
                    <td className="border-b border-border px-4 py-2.5 align-top text-[0.8125rem] [overflow-wrap:anywhere]" data-label="Address"><span>{x.address}</span></td>
                    <td className="border-b border-border px-4 py-2.5 align-top" data-label="Result"><span><DeliveryBadge status={x.status} stopped={!!x.stopped_at} /></span></td>
                    <td className="border-b border-border px-4 py-2.5 align-top text-[0.8125rem] text-muted-foreground [overflow-wrap:anywhere]" data-label="Server said">
                      <span>{x.stopped_at ? `Stopped on ${whenLabel(x.stopped_at, zone)}.` : x.error ?? (x.server_name ? `Accepted by ${x.server_name}.` : "—")}</span>
                    </td>
                    <td className="border-b border-border px-4 py-2.5 align-top text-[0.8125rem] text-muted-foreground" data-label="When"><span>{whenLabel(x.sent_at, zone)}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
