/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, useSearchParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, ChevronDown, ChevronRight, Eye, FileText, History, Loader2, Mail, MailX, RefreshCw, Settings as SettingsIcon, UserRound, X } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { DocStatus, Mailbox, Paged, PipelineCv, PipelineSummary } from "@/lib/types";
import { agoText, clock, inboxSummary, mailboxName, TONE_TEXT } from "@/lib/inbox";
import { cn, formatDate, relativeTime } from "@/lib/utils";
import { listQuery, useListState } from "@/lib/listState";
import { useNow } from "@/lib/motion";
import { Avatar, Badge, Button, Card, Dialog, EmptyState, ErrorState, PageHeader, Select, Skeleton, Tabs } from "@/components/ui";
import { FilterBar, NoMatches, Pagination, SearchInput } from "@/components/ListControls";
import { DocStatusBadge, DocumentPreview, PENDING_STATUSES, ScoreDial } from "@/components/domain";
import { describeFilters, ExportButton, exportParams } from "@/components/export/ExportDialog";
import { FetchOlderDialog, FetchStrip } from "@/components/FetchOlder";
import { RejectionPanel } from "@/components/RejectionPanel";
import { isActive } from "@/lib/fetchOlder";

/* The Pipeline: the HR inbox, read and scored.
 * Header with the live inbox status → a flow strip of the stages every e-mailed CV moves through (each stage
 * filters the list) → the inbox, grouped by day, with a detail panel for the selected CV. */

const STATUS_OPTIONS = {
  received: [
    { value: "", label: "All statuses" },
    { value: "processing", label: "Processing" },
    { value: "completed", label: "Read by AI" },
    { value: "scored", label: "Scored" },
    { value: "strong", label: "Strong match", description: "Best score 80 or more" },
    { value: "failed", label: "Failed" },
    { value: "duplicate", label: "Already received" },
  ],
  ignored: [
    { value: "", label: "All reasons" },
    { value: "ignored", label: "Skipped by the CV check", description: "Not a CV, or a file type that is not read" },
    { value: "not_cv", label: "Rejected by the AI check" },
    { value: "rejected", label: "Unsafe or unreadable file" },
  ],
};

const XL = "(min-width: 1280px)";

function useMediaQuery(query: string) {
  const [matches, setMatches] = useState(() => typeof window !== "undefined" && window.matchMedia(query).matches);
  useEffect(() => {
    const m = window.matchMedia(query);
    const on = () => setMatches(m.matches);
    on();
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, [query]);
  return matches;
}

export default function PipelinePage() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const wide = useMediaQuery(XL);
  const list = useListState({ filters: { view: "received", q: "", status: "", mailbox: "" } });
  const view: "received" | "ignored" = list.filters.view === "ignored" ? "ignored" : "received";
  const { q: search, status, mailbox } = list.filters;
  const qs = listQuery(list, { view, q: search, status, mailbox });
  const filtered = Boolean(search || status || mailbox);
  const clear = () => list.setFilters({ q: "", status: "", mailbox: "" });

  // The selected CV lives in the address too (?cv=12), next to the list's filters and page.
  const [params, setParams] = useSearchParams();
  const selectedId = Number(params.get("cv")) || null;
  const select = useCallback((id: number | null) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      if (id) next.set("cv", String(id));
      else next.delete("cv");
      return next;
    }, { replace: true });
  }, [setParams]);
  // Stable, so dialogs do not re-run their focus handling on every refresh.
  const closeDetail = useCallback(() => select(null), [select]);

  // "Fetch older CVs": open from the header, or from Settings → Gmail with ?fetch=<inbox id> (that inbox preselected).
  const [fetchOpen, setFetchOpen] = useState(false);
  const [fetchFor, setFetchFor] = useState<number | null>(null);
  const closeFetch = useCallback(() => setFetchOpen(false), []);
  const askedFetch = params.get("fetch");
  useEffect(() => {
    if (askedFetch === null) return;
    if (can("recruiter")) {
      setFetchFor(Number(askedFetch) || null);
      setFetchOpen(true);
    }
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      next.delete("fetch");
      return next;
    }, { replace: true });
  }, [askedFetch, can, setParams]);

  const summary = useQuery({
    queryKey: ["pipeline-summary"],
    queryFn: () => api.get<PipelineSummary>("/pipeline/summary"),
    refetchInterval: (q) => (q.state.data?.counts.processing || q.state.data?.mailboxes.some((m) => m.check_requested)
      || q.state.data?.fetches?.some(isActive) ? 3000 : 15000),
  });
  const busy = !!(summary.data?.counts.processing || summary.data?.mailboxes.some((m) => m.check_requested)
    || summary.data?.fetches?.some(isActive));
  const cvs = useQuery({
    queryKey: ["pipeline-cvs", qs],
    queryFn: () => api.get<Paged<PipelineCv>>(`/pipeline/cvs?${qs}`),
    placeholderData: keepPreviousData,
    refetchInterval: busy ? 3000 : 15000,
  });
  const check = useMutation({
    mutationFn: () => api.post("/pipeline/gmail/check"),
    onSuccess: () => {
      const n = summary.data?.mailboxes.filter((m) => m.connected && m.enabled).length ?? 0;
      toast.success(n > 1 ? `Checking ${n} inboxes now` : "Checking the inbox now");
      qc.invalidateQueries({ queryKey: ["pipeline-summary"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not start the check"),
  });

  const items = cvs.data?.items ?? [];
  const selected = items.find((i) => i.id === selectedId) ?? null;

  if (summary.isError) return <ErrorState error={summary.error} onRetry={() => summary.refetch()} />;
  if (!summary.data) return <div className="space-y-4"><Skeleton className="h-16" /><Skeleton className="h-28" /><Skeleton className="h-96" /></div>;
  const { mailboxes, counts } = summary.data;
  const fetches = summary.data.fetches ?? [];
  const interval = summary.data.poll_interval_seconds || 120;
  const live = mailboxes.filter((m) => m.connected && m.enabled);
  const checkingAll = live.length > 0 && live.every((m) => m.check_requested);
  const names = new Map(mailboxes.map((m) => [m.id, mailboxName(m)]));
  const showMailbox = mailboxes.length > 1;
  const mailboxOptions = [{ value: "", label: "All mailboxes" },
    ...mailboxes.map((m) => ({ value: String(m.id), label: mailboxName(m), description: m.label ? m.email ?? undefined : undefined, meta: m.cvs_imported })),
    ...(mailbox && !mailboxes.some((m) => String(m.id) === mailbox) ? [{ value: mailbox, label: "Removed mailbox" }] : [])];

  const goStage = (to: { view: "received" | "ignored"; status: string }) => list.setFilters({ view: to.view, status: to.status, q: "" });

  return (
    <>
      <PageHeader
        title="Pipeline"
        description={<InboxStatus mailboxes={mailboxes} interval={interval} />}
        actions={mailboxes.length > 0 && can("recruiter") && (
          <>
            <Button variant="outline" disabled={live.length === 0} title={live.length === 0 ? "No inbox is connected and switched on" : undefined}
              onClick={() => { setFetchFor(null); setFetchOpen(true); }}>
              <History className="h-4 w-4" /> Fetch older CVs
            </Button>
            {live.length > 0 && (
              <Button variant="outline" loading={check.isPending || checkingAll} onClick={() => check.mutate()}>
                {!(check.isPending || checkingAll) && <RefreshCw className="h-4 w-4" />} Check now
              </Button>
            )}
          </>
        )}
      />

      <InboxAlert mailboxes={mailboxes} isAdmin={can("developer")} />

      <FetchStrip fetches={fetches} mailboxes={mailboxes} canManage={can("recruiter")} />

      <FlowStrip counts={counts} view={view} status={status} onSelect={goStage} />

      <div className={cn("grid items-start gap-3", wide && selected && "grid-cols-[minmax(0,1fr)_400px]")}>
        <Card data-list className="min-w-0 overflow-hidden">
          <FilterBar isFiltered={filtered} onClear={clear} className="border-b border-border">
            <Tabs value={view} onChange={(v) => list.setFilters({ view: v, status: "" })}
              items={[{ value: "received", label: <>CVs <span className="tabular text-faint">{counts.received_total}</span></> },
                      { value: "ignored", label: <>Skipped <span className="tabular text-faint">{counts.ignored}</span></> }]} />
            <SearchInput className="min-w-50 flex-1" value={search} onChange={(v) => list.setFilter("q", v)}
              placeholder="Search sender, subject, file or candidate" label="Search received e-mails" />
            <Select size="sm" className="w-48" value={status} onChange={(v) => list.setFilter("status", v)} options={STATUS_OPTIONS[view]}
              aria-label={view === "received" ? "Status" : "Reason"} />
            {(showMailbox || mailbox) && (
              <Select size="sm" className="w-52" value={mailbox} onChange={(v) => list.setFilter("mailbox", v)} options={mailboxOptions}
                aria-label="Mailbox" />
            )}
            <ExportButton className="ml-auto" request={{ source: "pipeline", params: exportParams(qs),
              filters: describeFilters([["Search", search], [view === "received" ? "Status" : "Reason", status, STATUS_OPTIONS[view]], ["Mailbox", mailbox, mailboxOptions]]) }} />
          </FilterBar>
          {cvs.isError ? <div className="p-4"><ErrorState error={cvs.error} onRetry={() => cvs.refetch()} /></div>
            : !cvs.data ? <div className="space-y-2 p-4">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-14" />)}</div>
            : items.length === 0 ? (
              filtered ? <NoMatches noun={view === "received" ? "CVs" : "attachments"} onClear={clear} />
              : view === "received"
                ? <EmptyState icon={<Mail className="h-5 w-5" />} title="No CVs received yet"
                    description={live.length ? `New CVs appear here within ${Math.round(interval / 60)} minutes of arriving in ${live.length === 1 ? live[0]!.email : `any of the ${live.length} connected inboxes`}` : "Connect a Gmail inbox to receive CVs automatically"} />
                : <EmptyState icon={<MailX className="h-5 w-5" />} title="Nothing skipped" description="Attachments that are not CVs, like invoices, letters and images, are listed here" />
            ) : (
              <>
                <Inbox items={items} view={view} readyJobs={counts.ready_jobs} selectedId={selected?.id ?? null} onSelect={select}
                  dimmed={cvs.isPlaceholderData} mailboxNames={showMailbox ? names : null} />
                <Pagination noun={view === "received" ? "CVs" : "attachments"} page={list.page} pageSize={list.pageSize} total={cvs.data.total}
                  onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
              </>
            )}
        </Card>

        {selected && wide && (
          <Card className="anim-enter sticky top-17 max-h-[calc(100vh-88px)] overflow-y-auto">
            <Detail item={selected} view={view} readyJobs={counts.ready_jobs} onClose={closeDetail} mailboxNames={names} />
          </Card>
        )}
      </div>

      {!wide && (
        <Dialog open={!!selected} onClose={closeDetail}
          title={selected ? (view === "received" ? selected.candidate_name || selected.filename : selected.filename) : ""}
          description={selected ? (view === "received" ? selected.current_role || undefined : skipReason(selected)) : undefined}>
          {selected && <Detail item={selected} view={view} readyJobs={counts.ready_jobs} onClose={closeDetail} mailboxNames={names} inDialog />}
        </Dialog>
      )}

      {can("recruiter") && (
        <FetchOlderDialog open={fetchOpen} onClose={closeFetch} mailboxes={mailboxes} fetches={fetches} initialMailbox={fetchFor} />
      )}
    </>
  );
}

/* ---------------------------------------------------------------- header: the live inboxes */
function InboxStatus({ mailboxes, interval }: { mailboxes: Mailbox[]; interval: number }) {
  const now = useNow(1000);
  const [open, setOpen] = useState<{ top: number; left: number } | null>(null);
  const ref = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLSpanElement>(null);
  const toggle = () => {
    if (open) return setOpen(null);
    const r = button.current?.getBoundingClientRect();
    if (r) setOpen({ top: r.bottom + 8, left: Math.max(8, Math.min(r.left, window.innerWidth - 428)) });
  };
  useEffect(() => {
    if (!open) return;
    // The list floats above the page (a portal), so it is never hidden behind the notices below the header.
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!ref.current?.contains(t) && !pop.current?.contains(t)) setOpen(null);
    };
    const onKey = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") { setOpen(null); button.current?.focus(); } };
    const onMove = () => setOpen(null);
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onMove);
    window.addEventListener("scroll", onMove, true);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onMove);
      window.removeEventListener("scroll", onMove, true);
    };
  }, [open]);

  if (mailboxes.length === 0) {
    return <span className="inline-flex items-center gap-2"><span className="live-dot text-faint" /> Gmail is not connected. CVs can still be uploaded by hand</span>;
  }
  const box = inboxSummary(mailboxes, now, interval);
  const single = mailboxes.length === 1 ? mailboxes[0]! : null;
  const timing = box.live.length === 0 ? <span>{single ? "paused" : "all paused"}</span>
    : box.checking ? <span>looking for new CVs</span>
    : (
      <>
        <span>{agoText(box.lastChecked ? Math.floor((now - box.lastChecked) / 1000) : null)}</span>
        {box.nextIn !== null && <><span className="text-faint">·</span><span className="tabular">next in {clock(box.nextIn)}</span></>}
      </>
    );
  return (
    <span ref={ref} className="relative inline-flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className={cn("live-dot", TONE_TEXT[box.tone], box.live.length > 0 && "pulse")} />
      {single ? <span className="font-medium text-foreground">{single.email}</span> : (
        <button ref={button} type="button" onClick={toggle} aria-expanded={!!open} aria-haspopup="true"
          className="inline-flex items-center gap-1 rounded-md font-medium text-foreground underline decoration-border underline-offset-4 transition-colors hover:decoration-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          {mailboxes.length} inboxes{box.attention.length > 0 && <span className="text-destructive">· {box.attention.length} need attention</span>}
          <ChevronDown className={cn("h-3.5 w-3.5 text-faint transition-transform duration-200", !!open && "rotate-180")} />
        </button>
      )}
      <span className="text-faint">·</span>
      {timing}
      {open && !single && createPortal(
        <span ref={pop} role="dialog" aria-label="Connected inboxes" style={{ top: open.top, left: open.left }}
          className="anim-pop-in fixed z-[70] block w-[min(420px,calc(100vw-16px))] rounded-[10px] bg-panel p-1.5 text-[0.8125rem] shadow-pop">
          {box.states.map(({ m, s: st }) => (
            <span key={m.id} className="flex items-center gap-2.5 rounded-md px-2.5 py-2">
              <span className={cn("live-dot shrink-0", TONE_TEXT[st.tone], st.live && "pulse")} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-foreground">{mailboxName(m)}</span>
                {m.label && <span className="block truncate text-xs text-faint">{m.email}</span>}
              </span>
              <span className="shrink-0 text-right text-xs text-faint">
                <span className="block">{st.label}</span>
                {st.live && !st.checking && <span className="block tabular">{agoText(st.since)}</span>}
              </span>
            </span>
          ))}
        </span>,
        document.body,
      )}
    </span>
  );
}

/** A slim notice, only when an inbox needs attention. */
function InboxAlert({ mailboxes, isAdmin }: { mailboxes: Mailbox[]; isAdmin: boolean }) {
  const lines: { tone: "danger" | "warning" | "neutral"; text: string }[] = [];
  if (mailboxes.length === 0) {
    lines.push({ tone: "neutral", text: isAdmin ? "Connect a Gmail inbox in Settings → Gmail. CVs are then imported every 2 minutes" : "Ask your company's developer to connect a Gmail inbox" });
  }
  for (const m of mailboxes) {
    const name = mailboxName(m);
    if (m.status === "reauth_required") lines.push({ tone: "danger", text: `${name} needs to be reconnected. ${m.last_error ?? ""}` });
    else if (!m.connected) lines.push({ tone: "neutral", text: `${name} is not connected. ${m.last_error ?? "Reconnect it in Settings → Gmail"}` });
    else if (m.status === "error" && m.enabled) lines.push({ tone: "warning", text: `The last check of ${name} failed: ${m.last_error ?? "unknown error"}. It retries automatically` });
  }
  if (mailboxes.length > 0 && mailboxes.every((m) => !m.enabled)) {
    lines.push({ tone: "neutral", text: mailboxes.length === 1 ? "The inbox is switched off in Settings → Gmail" : "Every inbox is switched off in Settings → Gmail" });
  }
  if (!lines.length) return null;
  const tone = lines.some((l) => l.tone === "danger") ? "danger" : lines.some((l) => l.tone === "warning") ? "warning" : "neutral";
  return (
    <div role={tone === "neutral" ? "status" : "alert"} className={cn(
      "-mt-3 mb-5 flex flex-wrap items-start gap-x-3 gap-y-2 rounded-lg px-3.5 py-2.5 text-[0.8125rem]",
      tone === "danger" ? "bg-destructive-soft text-destructive" : tone === "warning" ? "bg-warning-soft text-warning" : "bg-sunken text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]",
    )}>
      {tone === "neutral" ? <Mail className="mt-0.5 h-4 w-4 shrink-0" /> : <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />}
      <span className="min-w-0 flex-1 space-y-0.5 [overflow-wrap:anywhere]">{lines.map((l, i) => <span key={i} className="block">{l.text}</span>)}</span>
      {isAdmin && (
        <Link to="/settings?tab=gmail" className="inline-flex items-center gap-1.5 font-medium underline-offset-2 hover:underline">
          <SettingsIcon className="h-3.5 w-3.5" /> Gmail settings
        </Link>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- the flow strip */
type Stage = {
  key: string;
  label: string;
  total: number;
  today: number;
  to: { view: "received" | "ignored"; status: string };
  note?: ReactNode;
  lead?: boolean;
};

function FlowStrip({ counts, view, status, onSelect }: {
  counts: PipelineSummary["counts"];
  view: "received" | "ignored";
  status: string;
  onSelect: (to: Stage["to"]) => void;
}) {
  const jobs = counts.ready_jobs;
  const flow: Stage[] = [
    { key: "received", label: "CVs received", total: counts.received_total, today: counts.received_today, to: { view: "received", status: "" } },
    {
      key: "read", label: "Read by AI", total: counts.read_total, today: counts.read_today, to: { view: "received", status: "completed" },
      note: counts.processing > 0 && <span className="inline-flex items-center gap-1 text-primary"><Loader2 className="h-3 w-3 animate-spin" /> {counts.processing} reading now</span>,
    },
    {
      key: "scored", label: jobs ? `Scored against ${jobs} open job${jobs === 1 ? "" : "s"}` : "Scored", total: counts.scored_total, today: counts.scored_today,
      to: { view: "received", status: "scored" }, note: jobs === 0 && "No open jobs yet",
    },
    { key: "strong", label: "Strong match, 80+", total: counts.strong_total, today: counts.strong_today, to: { view: "received", status: "strong" }, lead: true },
  ];
  const skipped: Stage = { key: "ignored", label: "Skipped attachments", total: counts.ignored, today: counts.ignored_today, to: { view: "ignored", status: "" } };
  const active = view === "ignored" ? (status ? null : "ignored")
    : ({ "": "received", completed: "read", scored: "scored", strong: "strong" } as Record<string, string>)[status] ?? null;

  return (
    <Card className="rise mb-5 overflow-hidden" style={{ ["--i" as string]: 1 }}>
      <nav aria-label="Pipeline stages" className="grid grid-cols-2 md:grid-cols-[repeat(4,minmax(0,1fr))_minmax(0,0.8fr)]">
        {flow.map((s, i) => <StageButton key={s.key} s={s} active={active === s.key} onSelect={onSelect} first={i === 0} />)}
        <StageButton s={skipped} active={active === "ignored"} onSelect={onSelect} quiet />
      </nav>
    </Card>
  );
}

function StageButton({ s, active, onSelect, first, quiet }: { s: Stage; active: boolean; onSelect: (to: Stage["to"]) => void; first?: boolean; quiet?: boolean }) {
  return (
    <button type="button" onClick={() => onSelect(s.to)} aria-pressed={active}
      className={cn(
        "group relative flex min-w-0 flex-col items-start gap-1 border-border px-5 py-4 text-left transition-colors duration-150",
        "focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        "max-md:odd:border-r max-md:[&:nth-child(n+3)]:border-t",
        !first && "md:border-l",
        quiet && "md:bg-sunken/60",
        active ? "bg-sunken" : "hover:bg-hover",
      )}>
      {!first && !quiet && (
        <span aria-hidden className="absolute -left-2.25 top-1/2 z-[1] hidden h-4.5 w-4.5 -translate-y-1/2 place-items-center rounded-full bg-card text-faint shadow-[0_0_0_1px_var(--border)] md:grid">
          <ChevronRight className="h-3 w-3" />
        </span>
      )}
      <span className={cn("text-[0.8125rem] leading-[1.125rem] [overflow-wrap:anywhere]", active ? "text-foreground" : "text-muted-foreground")}>{s.label}</span>
      <span className={cn("tabular text-[1.75rem] font-medium leading-9 tracking-[-0.02em]", s.lead && s.total > 0 && "text-primary", quiet && "text-muted-foreground")}>
        {s.total.toLocaleString()}
      </span>
      <span className="min-h-4.5 text-xs leading-[1.125rem] text-faint">
        {s.note || (s.today > 0 ? <span className={cn(!quiet && "text-success")}>+{s.today} today</span> : "None today")}
      </span>
      <span aria-hidden className={cn("absolute inset-x-0 bottom-0 h-0.5 origin-left bg-primary transition-transform duration-300 ease-out", active ? "scale-x-100" : "scale-x-0")} />
    </button>
  );
}

/* ---------------------------------------------------------------- the inbox list */
function dayLabel(iso: string | null): string {
  if (!iso) return "Date unknown";
  const d = new Date(iso);
  const today = new Date();
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOf(today) - startOf(d)) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", ...(d.getFullYear() !== today.getFullYear() ? { year: "numeric" } : {}) });
}

function Inbox({ items, view, readyJobs, selectedId, onSelect, dimmed, mailboxNames }: {
  items: PipelineCv[];
  view: "received" | "ignored";
  readyJobs: number;
  selectedId: number | null;
  onSelect: (id: number | null) => void;
  dimmed: boolean;
  /** Set when several mailboxes are connected: rows say which one an e-mail arrived in. */
  mailboxNames: Map<number, string> | null;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const groups = useMemo(() => {
    const out: { label: string; items: PipelineCv[] }[] = [];
    for (const it of items) {
      const label = dayLabel(it.received_at);
      const g = out[out.length - 1];
      if (g && g.label === label) g.items.push(it);
      else out.push({ label, items: [it] });
    }
    return out;
  }, [items]);

  // Arrow keys move through the rows, Escape closes the detail.
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape" && selectedId) {
      onSelect(null);
      return;
    }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const idx = items.findIndex((i) => i.id === selectedId);
    const next = items[Math.max(0, Math.min(items.length - 1, idx < 0 ? 0 : idx + (e.key === "ArrowDown" ? 1 : -1)))];
    if (!next) return;
    onSelect(next.id);
    ref.current?.querySelector<HTMLButtonElement>(`[data-row="${next.id}"]`)?.focus();
  };

  return (
    <div ref={ref} onKeyDown={onKeyDown} className={cn("transition-opacity duration-150", dimmed && "opacity-60")}>
      {groups.map((g) => (
        <section key={g.label} aria-label={g.label}>
          <h3 className="flex items-center justify-between border-b border-border bg-sunken/70 px-5 py-1.5 text-[0.78125rem] text-faint">
            <span>{g.label}</span><span className="tabular">{g.items.length}</span>
          </h3>
          <ul>
            {g.items.map((it) => (
              <li key={it.id}>
                {view === "received"
                  ? <ReceivedRow it={it} readyJobs={readyJobs} selected={it.id === selectedId} onSelect={onSelect} to={toMailbox(it, mailboxNames)} />
                  : <SkippedRow it={it} selected={it.id === selectedId} onSelect={onSelect} to={toMailbox(it, mailboxNames)} />}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

const rowClass = (selected: boolean) => cn(
  "relative grid w-full items-center gap-x-4 gap-y-2 border-b border-border px-5 py-3 text-left transition-colors duration-150 last:border-b-0",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
  selected ? "bg-primary-soft/60" : "hover:bg-hover",
);

function SelectedBar({ on }: { on: boolean }) {
  return <span aria-hidden className={cn("absolute inset-y-0 left-0 w-0.5 bg-primary transition-opacity duration-150", on ? "opacity-100" : "opacity-0")} />;
}

/** Shown only when the CV needs attention; a scored CV needs no badge. */
function Attention({ it }: { it: PipelineCv }) {
  if (it.status === "duplicate") return <Badge tone="warning" title={it.note ?? undefined}>Already received</Badge>;
  if (it.status === "completed") return it.candidate_id && !it.candidate_active ? <Badge>Archived</Badge> : null;
  return <DocStatusBadge status={it.status as DocStatus} />;
}

/** "to Careers" when several mailboxes are connected. */
function toMailbox(it: PipelineCv, names: Map<number, string> | null): string | null {
  if (!names) return null;
  const name = (it.mailbox_id !== null && names.get(it.mailbox_id)) || it.mailbox;
  return name ? `to ${name}` : null;
}

function ReceivedRow({ it, readyJobs, selected, onSelect, to }: { it: PipelineCv; readyJobs: number; selected: boolean; onSelect: (id: number | null) => void; to: string | null }) {
  const best = it.scores[0];
  const pending = PENDING_STATUSES.includes(it.status as DocStatus);
  const name = it.candidate_name || it.filename;
  const sender = it.from_name || it.from_address;
  const viaOther = sender && it.candidate_name && sender.toLowerCase() !== it.candidate_name.toLowerCase();
  return (
    <button type="button" data-row={it.id} aria-pressed={selected} onClick={() => onSelect(selected ? null : it.id)}
      className={cn(rowClass(selected), "grid-cols-[32px_minmax(0,1fr)_auto] md:grid-cols-[32px_minmax(0,1.15fr)_minmax(0,1fr)_76px]")}>
      <SelectedBar on={selected} />
      <Avatar name={name} size={32} />
      <span className="min-w-0">
        <span className="flex min-w-0 items-center gap-2">
          <span className="truncate text-sm font-medium">{name}</span>
          <Attention it={it} />
        </span>
        <span className="block truncate text-[0.78125rem] text-faint">
          {it.candidate_name
            ? [it.current_role, viaOther ? `via ${sender}` : null, to].filter(Boolean).join(" · ") || it.filename
            : [sender, it.subject, to].filter(Boolean).join(" · ") || "No candidate yet"}
        </span>
      </span>
      <span className="col-start-2 row-start-2 flex min-w-0 items-center gap-2.5 md:col-start-auto md:row-start-auto">
        {best ? (
          <>
            <ScoreDial score={best.score} size={34} />
            <span className="min-w-0">
              <span className="block truncate text-[0.8125rem]">{best.job_title}</span>
              <span className="block truncate text-xs text-faint">
                {best.band_label}{it.scores.length > 1 && ` · +${it.scores.length - 1} more job${it.scores.length > 2 ? "s" : ""}`}
              </span>
            </span>
          </>
        ) : (
          <span className="text-xs text-faint">
            {pending ? "Scoring after it is read" : readyJobs === 0 ? "No open jobs to score against" : "Not scored"}
          </span>
        )}
      </span>
      <span className="col-start-3 row-start-1 self-start text-right text-xs text-faint tabular md:col-start-auto md:row-start-auto md:self-center"
        title={it.received_at ? formatDate(it.received_at, true) : undefined}>
        {relativeTime(it.received_at)}
      </span>
    </button>
  );
}

function SkippedRow({ it, selected, onSelect, to }: { it: PipelineCv; selected: boolean; onSelect: (id: number | null) => void; to: string | null }) {
  return (
    <button type="button" data-row={it.id} aria-pressed={selected} onClick={() => onSelect(selected ? null : it.id)}
      className={cn(rowClass(selected), "grid-cols-[32px_minmax(0,1fr)_auto] md:grid-cols-[32px_minmax(0,1.15fr)_minmax(0,1fr)_76px]")}>
      <SelectedBar on={selected} />
      <span className="grid h-8 w-8 place-items-center rounded-lg bg-sunken text-faint shadow-[inset_0_0_0_1px_var(--border)]"><FileText className="h-4 w-4" /></span>
      <span className="min-w-0">
        <span className="block truncate text-sm font-medium">{it.filename}</span>
        <span className="block truncate text-[0.78125rem] text-faint">{[it.from_name || it.from_address, it.subject, to].filter(Boolean).join(" · ") || "No sender or subject"}</span>
      </span>
      <span className="col-start-2 row-start-2 min-w-0 truncate text-xs text-muted-foreground md:col-start-auto md:row-start-auto">{skipReason(it)}</span>
      <span className="col-start-3 row-start-1 self-start text-right text-xs text-faint tabular md:col-start-auto md:row-start-auto md:self-center">{relativeTime(it.received_at)}</span>
    </button>
  );
}

function skipReason(it: PipelineCv): string {
  if (it.status === "not_cv") return "The AI check found it is not a CV";
  return it.note || "Not a CV";
}

/* ---------------------------------------------------------------- detail of the selected CV */
const BAND_BAR: Record<string, string> = { strong: "bg-primary", good: "bg-primary-mid", partial: "bg-warning/70", weak: "bg-foreground/20" };
const CV_CHECK: Record<string, string> = { likely: "Likely a CV", possible: "Possibly a CV", unlikely: "Unlikely to be a CV" };

function Detail({ item: it, view, readyJobs, onClose, inDialog, mailboxNames }: {
  item: PipelineCv;
  view: "received" | "ignored";
  readyJobs: number;
  onClose: () => void;
  inDialog?: boolean;
  mailboxNames: Map<number, string>;
}) {
  const [preview, setPreview] = useState(false);
  const { can } = useAuth();
  const qc = useQueryClient();
  const received = view === "received";
  const name = received ? it.candidate_name || it.filename : it.filename;
  const canPreview = !!it.document_id && it.status !== "duplicate" && it.status !== "not_cv" && received;
  const retry = useMutation({
    mutationFn: () => api.post(`/documents/${it.document_id}/retry`),
    onSuccess: () => {
      toast.success("Queued to be read again");
      qc.invalidateQueries({ queryKey: ["pipeline-cvs"] });
      qc.invalidateQueries({ queryKey: ["pipeline-summary"] });
      qc.invalidateQueries({ queryKey: ["processing"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Retry failed"),
  });

  return (
    <div className="text-sm">
      {!inDialog && (
        <div className="flex items-start gap-3 border-b border-border px-5 py-4">
          {received ? <Avatar name={name} size={40} /> : <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-sunken text-faint"><FileText className="h-5 w-5" /></span>}
          <div className="min-w-0 flex-1">
            <p className="text-[0.9375rem] font-medium leading-5 [overflow-wrap:anywhere]">{name}</p>
            <p className="mt-0.5 text-[0.8125rem] text-faint [overflow-wrap:anywhere]">{received ? it.current_role || "No current title" : skipReason(it)}</p>
          </div>
          <Button variant="ghost" size="icon" className="-mr-2 -mt-1 shrink-0 text-faint hover:text-foreground" onClick={onClose} aria-label="Close details"><X /></Button>
        </div>
      )}

      <div className={cn("space-y-5", inDialog ? "" : "px-5 py-4")}>
        {received && (it.candidate_id || canPreview) && (
          <div className="flex flex-wrap gap-2">
            {it.candidate_id && <Link to={`/candidates/${it.candidate_id}`}><Button size="sm" variant="outline"><UserRound className="h-3.5 w-3.5" /> Open profile</Button></Link>}
            {canPreview && <Button size="sm" variant="outline" onClick={() => setPreview(true)}><Eye className="h-3.5 w-3.5" /> View CV</Button>}
          </div>
        )}

        {received && it.status !== "completed" && (
          <div className="flex flex-col items-start gap-1.5">
            <Attention it={it} />
            {it.note && <p className="text-[0.8125rem] text-muted-foreground [overflow-wrap:anywhere]">{it.note}</p>}
            {it.status === "failed" && it.document_id && can("recruiter") && (
              <Button size="sm" variant="outline" className="mt-1" loading={retry.isPending} onClick={() => retry.mutate()}>
                {!retry.isPending && <RefreshCw className="h-3.5 w-3.5" />} Retry
              </Button>
            )}
          </div>
        )}

        {received && (
          <DetailSection title="Job scores" hint={it.scores.length ? `${it.scores.length} open job${it.scores.length === 1 ? "" : "s"}` : undefined}>
            {it.scores.length === 0 ? (
              <p className="text-[0.8125rem] text-faint">
                {PENDING_STATUSES.includes(it.status as DocStatus) ? "Scored as soon as the CV is read" : readyJobs === 0 ? "There are no open jobs to score against yet" : "No scores for this CV"}
              </p>
            ) : (
              <ol className="space-y-1">
                {it.scores.map((s) => (
                  <li key={s.job_id}>
                    <Link to={`/jobs/${s.job_id}/match`} className="group -mx-2 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-lg px-2 py-1.5 transition-colors hover:bg-hover">
                      <span className="truncate text-[0.8125rem] group-hover:underline">{s.job_title}</span>
                      <span className="tabular text-right text-[0.8125rem] font-medium">{Math.round(s.score)}</span>
                      <span className="flex items-center gap-2">
                        <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
                          <span className={cn("block h-full origin-left rounded-full", BAND_BAR[s.band] ?? "bg-foreground/20")} style={{ transform: `scaleX(${Math.max(0, Math.min(100, s.score)) / 100})` }} />
                        </span>
                      </span>
                      <span className="whitespace-nowrap text-right text-[0.6875rem] text-faint">{s.band_label.replace(/ match$/i, "")}</span>
                    </Link>
                  </li>
                ))}
              </ol>
            )}
          </DetailSection>
        )}

        {!received && (
          <DetailSection title="Why it was skipped">
            <p className="text-[0.8125rem]">{skipReason(it)}</p>
          </DetailSection>
        )}

        <DetailSection title="E-mail">
          <dl className="grid grid-cols-[84px_minmax(0,1fr)] gap-x-3 gap-y-2 text-[0.8125rem]">
            <dt className="text-faint">From</dt>
            <dd className="[overflow-wrap:anywhere]">{it.from_name ? <>{it.from_name} <span className="text-faint">{it.from_address}</span></> : it.from_address || "Unknown sender"}</dd>
            <dt className="text-faint">To</dt>
            <dd className="[overflow-wrap:anywhere]">
              {(it.mailbox_id !== null && mailboxNames.get(it.mailbox_id)) || it.mailbox || "Unknown mailbox"}
              {it.mailbox && it.mailbox_id !== null && mailboxNames.get(it.mailbox_id) !== it.mailbox && <span className="text-faint"> {it.mailbox}</span>}
              {it.mailbox && (it.mailbox_id === null || !mailboxNames.has(it.mailbox_id)) && <span className="text-faint"> · removed</span>}
            </dd>
            <dt className="text-faint">Subject</dt><dd className="[overflow-wrap:anywhere]">{it.subject || "No subject"}</dd>
            <dt className="text-faint">Received</dt><dd>{it.received_at ? formatDate(it.received_at, true) : "Unknown"}</dd>
            <dt className="text-faint">Attachment</dt><dd className="[overflow-wrap:anywhere]">{it.filename}</dd>
          </dl>
        </DetailSection>

        {received && it.message_id != null && (
          <RejectionPanel key={it.message_id} messageId={it.message_id}
            title={(body) => <DetailSection title="Rejection e-mail">{body}</DetailSection>} />
        )}

        {(it.cv_score !== null || it.reasons.length > 0) && (
          <DetailSection title="CV check" hint="Rule-based, before any AI">
            {it.cv_score !== null && (
              <div className="mb-2 flex items-center gap-3">
                <span className="h-1.5 w-24 overflow-hidden rounded-full bg-muted">
                  <span className="block h-full origin-left rounded-full bg-foreground/40" style={{ transform: `scaleX(${Math.max(0, Math.min(100, it.cv_score)) / 100})` }} />
                </span>
                <span className="tabular text-[0.8125rem]">{it.cv_score}/100</span>
                {it.cv_band && <span className="text-[0.8125rem] text-faint">{CV_CHECK[it.cv_band] ?? it.cv_band}</span>}
              </div>
            )}
            {it.reasons.length > 0 && (
              <ul className="space-y-1">
                {it.reasons.map((r, i) => (
                  <li key={i} className="flex gap-2 text-[0.78125rem] leading-[1.125rem] text-muted-foreground">
                    <span aria-hidden className="mt-1.75 h-1 w-1 shrink-0 rounded-full bg-faint" />{r}
                  </li>
                ))}
              </ul>
            )}
          </DetailSection>
        )}
      </div>
      {canPreview && <DocumentPreview documentId={it.document_id} open={preview} onClose={() => setPreview(false)} />}
    </div>
  );
}

function DetailSection({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section>
      <h4 className="mb-2 flex items-baseline justify-between gap-2 text-[0.8125rem] font-medium">
        {title}{hint && <span className="text-xs font-normal text-faint">{hint}</span>}
      </h4>
      {children}
    </section>
  );
}
