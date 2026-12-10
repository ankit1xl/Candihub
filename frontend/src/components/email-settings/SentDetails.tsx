/* featureos:mail-summary@1.0.0 */
// The details of one sent email, in a panel from the right (/email-settings/sent/:id). Escape, the backdrop and the
// close button close it; Tab stays inside; focus goes back to the row (SentEmails does that once the address changes).
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowUpRight, ChevronLeft, ChevronRight, RotateCw, X } from "lucide-react";
import { Button, Skeleton } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { EMAIL_KEYS, emailSettingsApi, type SentEmailDetail } from "@/lib/emailSettings";
import { zoneInfo } from "@/lib/emailSchedule";
import { formatAt, formatCovers, fromLine, pageCount, showingText } from "@/lib/emailSettingsForm";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { prefersReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";
import { StatusBadge, TypeBadge } from "./parts";

const GONE = "This email is no longer available.";
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),[tabindex]:not([tabindex="-1"])';

export function SentDetails({ id, onClose }: { id: number; onClose: () => void }) {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const [leaving, setLeaving] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);
  const titleId = useId();

  const q = useQuery({
    queryKey: EMAIL_KEYS.sentOne(id, page),
    queryFn: () => emailSettingsApi.sentOne(id, page),
    placeholderData: keepPreviousData,
    // While it is on its way (Try again, a Now email being sent) the panel follows it to Sent or Retrying.
    refetchInterval: (query) => (query.state.data?.status === "PENDING" ? 2000 : query.state.data?.status === "RETRYING" ? 15000 : false),
  });
  const gone = q.error instanceof ApiError && q.error.status === 404;
  // When the status changes, the list behind the panel shows it too.
  const status = q.data?.status;
  useEffect(() => {
    if (status) void qc.invalidateQueries({ queryKey: ["email-settings", "sent"], predicate: (x) => x.queryKey[2] !== "one" });
  }, [status, qc]);

  const close = useCallback(() => {
    if (leaving) return;
    setLeaving(true);
    window.setTimeout(onClose, prefersReducedMotion() ? 0 : 250);
  }, [leaving, onClose]);
  useEscape(true, ESC_RANK.panel, close);

  useEffect(() => {
    closeBtn.current?.focus({ preventScroll: true });
  }, []);

  const refresh = () => qc.invalidateQueries({ queryKey: ["email-settings", "sent"] });
  const retry = useMutation({
    mutationFn: () => emailSettingsApi.retry(id),
    onSuccess: () => {
      toast.success("Sending it again.");
      void refresh();
    },
    onError: (e) => {
      if (e instanceof ApiError && e.status === 409) toast.error("This email has already been sent.");
      else if (e instanceof ApiError && e.status === 404) toast.error(GONE);
      else toast.error("The email could not be sent. Try again.");
      void refresh();
    },
  });

  // Tab and Shift+Tab stay inside the panel
  const trap = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Tab" || !panel.current) return;
    const items = Array.from(panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.offsetParent !== null);
    if (!items.length) return;
    const first = items[0]!, last = items[items.length - 1]!;
    if (e.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };

  const d = q.data;
  return createPortal(
    <>
      <div className={cn("es-scrim anim-fade fixed inset-0 z-[44] bg-[var(--scrim)]", leaving && "is-leaving")} onClick={close} aria-hidden />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={trap}
        className={cn("es-panel z-[45] flex flex-col overflow-hidden rounded-2xl bg-panel shadow-pop outline-none", leaving && "is-leaving")}
      >
        <div className="flex items-start gap-3 border-b border-border px-5 py-4 sm:px-6">
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-[1.0625rem] font-medium leading-6 [overflow-wrap:anywhere]">
              {d ? d.subject : gone ? "Email not available" : "Email details"}
            </h2>
            {d && <div className="mt-1.5"><StatusBadge s={d} /></div>}
          </div>
          <Button ref={closeBtn} variant="ghost" size="icon" className="es-target -mr-2 h-9 w-9 text-faint hover:text-foreground" onClick={close} aria-label="Close">
            <X />
          </Button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-5 sm:px-6">
          {gone ? (
            <p role="alert" className="text-sm text-muted-foreground">{GONE}</p>
          ) : q.isError && !d ? (
            <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
              <p className="font-medium">Could not load this email.</p>
              <Button variant="outline" size="sm" className="es-target mt-3" onClick={() => q.refetch()}>Try again</Button>
            </div>
          ) : !d ? (
            <div className="space-y-2" aria-busy="true" aria-label="Loading the email">
              {Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-9" />)}
            </div>
          ) : (
            <Body d={d} page={page} setPage={setPage} busy={q.isPlaceholderData} retrying={retry.isPending} onRetry={() => retry.mutate()} />
          )}
        </div>
      </div>
    </>,
    document.body,
  );
}

function Body({ d, page, setPage, busy, retrying, onRetry }: {
  d: SentEmailDetail; page: number; setPage: (p: number) => void; busy: boolean; retrying: boolean; onRetry: () => void;
}) {
  const from = fromLine(d);
  const city = d.timeZone ? zoneInfo(d.timeZone).city : null;
  const ev = d.events;
  const pages = pageCount(ev.total, ev.pageSize);
  return (
    <div className="space-y-6">
      <dl className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-4 gap-y-2.5 text-[0.8125rem] leading-5">
        <Item label="Email">{d.kindName}</Item>
        <Item label="Type"><TypeBadge type={d.type} /></Item>
        <Item label="Covers">
          {d.type === "CONSOLIDATED" ? (
            <>
              {formatCovers(d.periodStart, d.periodEnd, d.timeZone)}
              {city && <span className="block text-xs text-muted-foreground">Times in {city}</span>}
            </>
          ) : "—"}
        </Item>
        <Item label="Events">
          <span className="tabular">{d.eventCount.toLocaleString("en-US")}</span>
          {from && <span className="text-muted-foreground"> {from}</span>}
        </Item>
        <Item label="Sent">{d.sentAt ? formatAt(d.sentAt, d.timeZone) : "Not sent yet"}</Item>
        <Item label="To">
          {d.person && <span className="block">{d.person.name}</span>}
          <span className={cn("block", d.person && "text-muted-foreground")}>{d.to}</span>
        </Item>
        {d.status === "FAILED" && d.lastError && <Item label="Reason"><span className="text-destructive">{d.lastError}</span></Item>}
        {d.status === "SKIPPED" && d.skipReason && <Item label="Reason">{d.skipReason}</Item>}
        {d.status === "RETRYING" && d.nextAttemptAt && <Item label="Next try">{formatAt(d.nextAttemptAt, d.timeZone)}</Item>}
      </dl>

      {d.status === "FAILED" && (
        <Button className="es-target" loading={retrying} onClick={onRetry}><RotateCw aria-hidden /> Try again</Button>
      )}

      <section aria-labelledby="es-in-this-email" className="space-y-3">
        <h3 id="es-in-this-email" className="text-[0.8125rem] font-medium text-muted-foreground">In this email</h3>
        {ev.total === 0 ? (
          <p className="text-[0.8125rem] text-muted-foreground">{d.type === "CONSOLIDATED" ? "Nothing happened in this period." : "No events to show."}</p>
        ) : (
          <>
            <div className={cn("relative overflow-x-auto rounded-xl shadow-[var(--sh-card)] transition-opacity duration-150", busy && "opacity-60")} aria-busy={busy}>
              <table className="es-table w-full border-separate border-spacing-0 text-[0.8125rem]">
                <thead>
                  <tr>
                    {d.columns.map((c) => (
                      <th key={c.key} scope="col" className="h-9 whitespace-nowrap border-b border-border px-3 text-left text-[0.78125rem] font-normal text-faint first:pl-4 last:pr-4">{c.label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {ev.items.map((row) => (
                    <tr key={row.id}>
                      {d.columns.map((c, i) => (
                        <td key={c.key} data-label={c.label} className="border-b border-border px-3 py-2.5 align-top leading-5 first:pl-4 last:pr-4">
                          <span className="min-w-0">
                            {i === 0 && row.linkPath ? (
                              <Link to={row.linkPath} className="inline-flex items-start gap-1 rounded-sm font-medium text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                                <span className="[overflow-wrap:anywhere]">{row.values[c.key] || "Open"}</span>
                                <ArrowUpRight className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
                              </Link>
                            ) : (row.values[c.key] || "—")}
                          </span>
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-[0.8125rem] text-muted-foreground" aria-live="polite">{showingText(ev.page, ev.pageSize, ev.items.length, ev.total)}</p>
              {pages > 1 && (
                <div className="flex items-center gap-2">
                  <Button variant="outline" size="sm" className="es-target" disabled={page <= 1 || busy} onClick={() => setPage(page - 1)} aria-label="Previous events">
                    <ChevronLeft aria-hidden /> Previous
                  </Button>
                  <Button variant="outline" size="sm" className="es-target" disabled={page >= pages || busy} onClick={() => setPage(page + 1)} aria-label="Next events">
                    Next <ChevronRight aria-hidden />
                  </Button>
                </div>
              )}
            </div>
          </>
        )}
      </section>
    </div>
  );
}

function Item({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 [overflow-wrap:anywhere]">{children}</dd>
    </>
  );
}
