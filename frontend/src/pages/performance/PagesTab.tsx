/* featureos:page-performance@1.2.0 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Columns3, Eye, Pencil, Sparkles, X } from "lucide-react";
import { cn } from "@/lib/utils";
import {
  ago, fmtInt, fmtMs, fmtPct, KIND_LABEL, KINDS, needsWork, plural, resolveOf, useScope, type Level, type PageRow, type PagesOut,
} from "@/lib/perf";
import { Button, EmptyState, ErrorState, Select, Skeleton } from "@/components/ui";
import { Pagination, SearchInput } from "@/components/ListControls";
import { ExportButton, describeFilters } from "@/components/export/ExportDialog";
import { usePerf } from "./data";
import { Cell, Chip, Hint, levelTone, Sort, SortTh, Sparkline, StatusBadge } from "./parts";
import { useWindows } from "./windows";

export const PAGE_COLUMNS = [
  { key: "trend", label: "Trend" }, { key: "loads", label: "Page loads" }, { key: "avg", label: "Average open" },
  { key: "p50", label: "Typical open" }, { key: "p95", label: "Slowest 5 of 100" }, { key: "p99", label: "Slowest 1 of 100" },
  { key: "ttfb", label: "TTFB" }, { key: "lcp", label: "LCP" }, { key: "errors", label: "Errors" },
  { key: "resolve", label: "How to resolve" }, { key: "lastAt", label: "Last accessed" }, { key: "status", label: "Status" },
] as const;
type ColKey = (typeof PAGE_COLUMNS)[number]["key"];
const COLS_KEY = "candihub:perf-page-columns";
const COMPACT: ColKey[] = ["loads", "avg", "p95", "errors", "status"];

function loadCols(): ColKey[] {
  try {
    const v = JSON.parse(window.localStorage.getItem(COLS_KEY) ?? "null");
    if (Array.isArray(v)) return PAGE_COLUMNS.map((c) => c.key).filter((k) => v.includes(k));
  } catch { /* fall through */ }
  return PAGE_COLUMNS.map((c) => c.key);
}

const STATUSES = ["critical", "slow", "warning", "healthy"] as const;
const SORTS = ["name", "loads", "avg", "p50", "p95", "p99", "ttfb", "lcp", "errors", "lastAt", "status", "total"];

export default function PagesTab() {
  const { scope, params, set } = useScope();
  const w = useWindows();
  const q = params.get("q") ?? "";
  const status = STATUSES.find((s) => s === params.get("status")) ?? "";
  const kind = KINDS.includes(params.get("kind") ?? "") ? params.get("kind")! : "";
  const every = params.get("measured") === "false";
  const sort: Sort = { key: SORTS.includes(params.get("sort") ?? "") ? params.get("sort")! : "p95", dir: params.get("dir") === "asc" ? "asc" : "desc" };
  const page = Math.max(1, Number(params.get("p")) || 1);
  const [size, setSize] = useState(25);
  const [cols, setCols] = useState<ColKey[]>(loadCols);
  const [picked, setPicked] = useState<string[]>([]);
  const extra = { q, status, kind, measured: every ? "false" : null, sort: sort.key, dir: sort.dir, limit: size, offset: (page - 1) * size };
  const data = usePerf<PagesOut>("pages", scope, extra);
  // The summary counts every page in scope, whatever this table is filtered to
  const all = usePerf<PagesOut>("pages", scope, { measured: false, limit: 100 });
  const attention = (all.data?.items ?? []).filter((r) => needsWork(resolveOf(r))).length;
  useEffect(() => setPicked([]), [scope.organization, scope.period]);
  const setCol = (next: ColKey[]) => {
    setCols(next);
    try { window.localStorage.setItem(COLS_KEY, JSON.stringify(next)); } catch { /* private browsing */ }
  };
  const rows = data.data?.items ?? [];
  const filtered = !!q || !!status || !!kind;
  const exportParams: Record<string, string> = Object.fromEntries(Object.entries({ ...scope, q, status, kind, measured: every ? "false" : "", sort: sort.key, dir: sort.dir })
    .filter(([, v]) => v !== "")) as Record<string, string>;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap gap-1 rounded-[10px] bg-sunken p-0.75 shadow-[inset_0_0_0_1px_var(--border)]">
          <Chip active={!status} onClick={() => set({ status: null, p: null })} count={data.data?.counts.all}>All</Chip>
          {STATUSES.map((s) => (
            <Chip key={s} active={status === s} status={s} count={data.data?.counts[s]} onClick={() => set({ status: status === s ? null : s, p: null })}>
              {s[0].toUpperCase() + s.slice(1)}
            </Chip>
          ))}
        </div>
        <Button variant="outline" size="sm" className="ml-auto max-sm:ml-0" onClick={() => w.summary()}>
          Problem summary
          <span className={cn("rounded px-1.5 py-px text-[0.6875rem] tabular", attention ? "bg-warning-soft text-warning" : "bg-muted text-faint")}>{attention}</span>
        </Button>
      </div>
      <div className="rounded-[14px] bg-card shadow-card">
        <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3">
          <SearchInput value={q} onChange={(v) => set({ q: v, p: null })} placeholder="Search pages" className="w-56 max-sm:w-full" delay={200} />
          <Select value={every ? "every" : "loads"} onChange={(v) => set({ measured: v === "every" ? "false" : null, p: null })} aria-label="Which pages"
            options={[{ value: "loads", label: "Pages with loads" }, { value: "every", label: "Every page" }]} className="w-40" />
          <Select value={kind || "all"} onChange={(v) => set({ kind: v === "all" ? null : v, p: null })} aria-label="Page type"
            options={[{ value: "all", label: "Every type" }, ...KINDS.map((k) => ({ value: k, label: KIND_LABEL[k] }))]} className="w-36" />
          {filtered && <Button variant="ghost" size="sm" onClick={() => set({ q: null, status: null, kind: null, p: null })}><X /> Clear</Button>}
          <div className="ml-auto flex items-center gap-2 max-sm:ml-0">
            <ColumnPicker cols={cols} onChange={setCol} />
            <ExportButton request={{ source: "perf-pages", params: exportParams, filters: describeFilters([
              ["Organization", data.data?.scope.organizationName ?? null], ["Period", data.data?.scope.periodLabel ?? null], ["Search", q],
              ["Status", status], ["Type", kind ? KIND_LABEL[kind] : null], ["Pages", every ? "Every page" : null]]) }} />
          </div>
        </div>
        {picked.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 border-b border-border bg-primary-soft/50 px-4 py-2 text-[0.8125rem]">
            <span className="tabular">{picked.length} selected</span>
            <Button variant="ghost" size="sm" onClick={() => setPicked([])}>Clear</Button>
            <Button size="sm" className="ml-auto" onClick={() => w.fixPrompt(picked)}><Sparkles /> Fix prompt ({picked.length})</Button>
          </div>
        )}
        {data.isError ? <div className="p-4"><ErrorState error={data.error} onRetry={() => data.refetch()} /></div> : !data.data ? (
          <div className="p-4"><Skeleton className="h-64" /></div>
        ) : (
          <>
            <PagesTable rows={rows} cols={cols} sort={sort} onSort={(s) => set({ sort: s.key, dir: s.dir, p: null })} picked={picked} onPick={setPicked}
              emptyText={filtered ? "No page matches these filters" : every ? "No pages" : "No page was opened in this period"}
              emptyAction={filtered ? <Button variant="outline" size="sm" onClick={() => set({ q: null, status: null, kind: null, p: null })}>Clear filters</Button>
                : !every ? <Button variant="outline" size="sm" onClick={() => set({ measured: "false" })}>Show every page</Button> : undefined} />
            <Pagination page={page} pageSize={size} total={data.data.total} onPageChange={(p) => set({ p: p > 1 ? String(p) : null })}
              onPageSizeChange={(s) => { setSize(s); set({ p: null }); }} noun="pages" className="border-t border-border px-4 py-3" />
          </>
        )}
      </div>
    </div>
  );
}

function ColumnPicker({ cols, onChange }: { cols: ColKey[]; onChange: (c: ColKey[]) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", close); };
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <Button variant="outline" size="sm" aria-expanded={open} aria-haspopup="true" onClick={() => setOpen((o) => !o)}><Columns3 /> Columns</Button>
      {open && (
        <div className="absolute right-0 top-9 z-30 w-56 rounded-xl bg-panel p-1.5 shadow-pop" role="group" aria-label="Columns">
          {PAGE_COLUMNS.map((c) => (
            <label key={c.key} className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-[0.8125rem] hover:bg-hover">
              <input type="checkbox" className="h-4 w-4 accent-[var(--primary)]" checked={cols.includes(c.key)}
                onChange={(e) => onChange(e.target.checked ? PAGE_COLUMNS.map((x) => x.key).filter((k) => cols.includes(k) || k === c.key) : cols.filter((k) => k !== c.key))} />
              {c.label}
            </label>
          ))}
          <button type="button" className="mt-1 w-full rounded-md px-2 py-1.5 text-left text-xs text-primary hover:bg-hover" onClick={() => onChange(PAGE_COLUMNS.map((c) => c.key))}>Show every column</button>
        </div>
      )}
    </div>
  );
}

/** The load-time level of a row against its own limits (the limits travel with the row). */
const loadLevel = (r: PageRow): Level => {
  if (r.p95 === null) return "healthy";
  for (const lv of ["critical", "slow", "warning"] as const) if (r.p95 > r.limits[lv] * 1000) return lv;
  return "healthy";
};

/** The pages table, used by the Pages tab and (compact) by the overview's slowest pages. */
export function PagesTable({ rows, cols = COMPACT, compact, limit, sort, onSort, picked, onPick, emptyText, emptyAction }: {
  rows: PageRow[]; cols?: ColKey[]; compact?: boolean; limit?: number; sort?: Sort; onSort?: (s: Sort) => void;
  picked?: string[]; onPick?: (p: string[]) => void; emptyText: string; emptyAction?: ReactNode;
}) {
  const { set } = useScope();
  const w = useWindows();
  const shown = useMemo(() => (limit ? rows.filter((r) => r.loads).slice(0, limit) : rows), [rows, limit]);
  const show = (k: ColKey) => (compact ? COMPACT : cols).includes(k);
  const open = (route: string, focus?: string) => set({ tab: "page", page: route, focus: focus ?? null }, true);
  const selectable = !!onPick && !compact;
  const pickable = shown.filter((r) => r.loads).map((r) => r.route);
  const allPicked = pickable.length > 0 && pickable.every((r) => picked?.includes(r));
  if (!shown.length) return <EmptyState title={emptyText} description="Pages appear here once people open them" action={emptyAction} />;
  const th = (k: string, label: string, sub?: string, title?: string, right = true) =>
    <SortTh k={k} label={label} sub={sub} title={title} sort={sort} onSort={onSort} align={right ? "right" : "left"} />;
  return (
    <div className="relative overflow-x-auto">
      <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
        <thead>
          <tr>
            {selectable && (
              <th className="w-10 border-b border-border pl-4">
                <input type="checkbox" aria-label="Select every page with loads" className="h-4 w-4 accent-[var(--primary)]" checked={allPicked}
                  onChange={(e) => onPick!(e.target.checked ? [...new Set([...(picked ?? []), ...pickable])] : (picked ?? []).filter((r) => !pickable.includes(r)))} />
              </th>
            )}
            <SortTh label="SR" className="w-10" />
            <SortTh k="name" label="Page" sub="name · route" sort={sort} onSort={onSort} defaultDir="asc" />
            {show("trend") && <SortTh label="Trend" sub="P95 per hour · needs opens in 2+ hours" title="The slowest 5 of 100 opens in each hour or day of the period" />}
            {show("loads") && th("loads", "Page loads", "users · waited", "How many times the page was opened")}
            {show("avg") && th("avg", "Average open", "all opens ÷ count")}
            {show("p50") && th("p50", "Typical open", "P50", "The open in the middle: half were faster")}
            {show("p95") && (
              <SortTh k="p95" sort={sort} onSort={onSort} align="right" sub="P95 · limit"
                label={<span className="inline-flex items-center gap-1">Slowest 5 of 100<button type="button" aria-label="How the load times are worked out" className="text-faint hover:text-foreground"
                  onClick={(e) => { e.stopPropagation(); w.loadHelp(); }}><Hint text="Only 5 opens in 100 were slower. Limits are checked against this one" /></button></span>} />
            )}
            {show("p99") && th("p99", "Slowest 1 of 100", "P99")}
            {show("ttfb") && th("ttfb", "TTFB", "P95 · full loads", "Time to first byte after a reload")}
            {show("lcp") && th("lcp", "LCP", "P75 · full loads", "When the main content appeared after a reload")}
            {show("errors") && th("errors", "Errors", "loads with a failed request", "Opens in which at least one request failed")}
            {show("resolve") && !compact && <SortTh label="How to resolve" sub="worked out from this page's figures" />}
            {show("lastAt") && !compact && th("lastAt", "Last accessed", "newest open", undefined, false)}
            {show("status") && <SortTh k="status" label="Status" sub="worst of four checks" sort={sort} onSort={onSort} />}
            {!compact && <SortTh label={<span className="sr-only">Actions</span>} />}
          </tr>
        </thead>
        <tbody>
          {shown.map((r, i) => {
            const res = resolveOf(r);
            const p95Level = loadLevel(r);
            return (
              <tr key={r.route} data-open="" tabIndex={0} onClick={() => open(r.route)}
                onKeyDown={(e) => { if (e.key === "Enter" && e.target === e.currentTarget) open(r.route); }}>
                {selectable && (
                  <Cell className="w-10 !pl-4" >
                    <input type="checkbox" aria-label={`Select ${r.name}`} disabled={!r.loads} className="h-4 w-4 accent-[var(--primary)]"
                      checked={picked?.includes(r.route) ?? false} onClick={(e) => e.stopPropagation()}
                      onChange={(e) => onPick!(e.target.checked ? [...(picked ?? []), r.route] : (picked ?? []).filter((x) => x !== r.route))} />
                  </Cell>
                )}
                <Cell className="text-faint tabular">{i + 1}</Cell>
                <Cell className="min-w-[11rem]">
                  <p className="font-medium">{r.name}</p>
                  <p className="text-xs text-faint">{r.route}{!r.monitored && " · monitoring paused"}</p>
                </Cell>
                {show("trend") && (
                  <Cell>
                    {r.trend.length >= 2 ? <Sparkline points={r.trend.map((t) => t.p95)} warning={r.limits.warning * 1000} label={`P95 trend of ${r.name}`} />
                      : <span className="text-xs text-faint">{r.loads ? "No trend yet · opened in 1 hour only — the line needs 2+" : "No opens in this period"}</span>}
                  </Cell>
                )}
                {show("loads") && (
                  <Cell right>
                    <p>{fmtInt(r.loads)}</p>
                    {r.loads > 0 && <p className="text-xs text-faint">{plural(r.users, "user")} · ⏱ {fmtMs(r.total)} waited in total</p>}
                  </Cell>
                )}
                {show("avg") && <Cell right>{fmtMs(r.avg)}</Cell>}
                {show("p50") && <Cell right>{fmtMs(r.p50)}</Cell>}
                {show("p95") && (
                  <Cell right>
                    <p className={cn(r.p95 !== null && levelTone(p95Level))}>{fmtMs(r.p95)}</p>
                    <p className="text-xs text-faint">limit {fmtMs(r.limits.warning * 1000)}</p>
                  </Cell>
                )}
                {show("p99") && <Cell right>{fmtMs(r.p99)}</Cell>}
                {show("ttfb") && <Cell right>{fmtMs(r.ttfb)}</Cell>}
                {show("lcp") && <Cell right>{fmtMs(r.lcp)}</Cell>}
                {show("errors") && (
                  <Cell right>
                    <p className={cn(r.failedLoads > 0 && "text-warning")}>{fmtPct(r.errors)}</p>
                    {r.failedLoads > 0 && <p className="text-xs text-faint">{plural(r.failedLoads, "load")}</p>}
                  </Cell>
                )}
                {show("resolve") && !compact && (
                  <Cell className="min-w-[16rem] max-w-[22rem]">
                    {!res ? <span className="text-xs text-faint">Not opened in this period</span> : (
                      <div>
                        <p className={cn(res.kind === "ok" ? "text-muted-foreground" : res.kind === "unknown" ? "text-faint" : "text-foreground")}>{res.text}</p>
                        {res.why && <p className="mt-0.5 text-xs text-faint">{res.why}</p>}
                        {needsWork(res) && (
                          <p className="mt-1 flex flex-wrap gap-x-3 text-xs" onClick={(e) => e.stopPropagation()}>
                            <button type="button" className="text-primary hover:underline" onClick={() => w.fixPrompt([r.route])}>Fix prompt</button>
                            <button type="button" className="text-primary hover:underline" onClick={() => open(r.route)}>Open page →</button>
                            {res.link === "api" && <button type="button" className="text-primary hover:underline" onClick={() => open(r.route, "api")}>See the API calls</button>}
                            {res.link === "db" && <button type="button" className="text-primary hover:underline" onClick={() => open(r.route, "db")}>See the database commands</button>}
                          </p>
                        )}
                      </div>
                    )}
                  </Cell>
                )}
                {show("lastAt") && !compact && <Cell className="whitespace-nowrap text-muted-foreground" >{r.lastAt ? <span title={new Date(r.lastAt).toLocaleString()}>{ago(r.lastAt)}</span> : "—"}</Cell>}
                {show("status") && <Cell><StatusBadge status={r.status} /></Cell>}
                {!compact && (
                  <Cell className="whitespace-nowrap">
                    <span className="flex justify-end gap-0.5" onClick={(e) => e.stopPropagation()}>
                      <Button variant="ghost" size="icon" aria-label={`Open ${r.name}`} title="Open page detail" onClick={() => open(r.route)}><Eye className="h-4 w-4" /></Button>
                      <Button variant="ghost" size="icon" aria-label={`Edit ${r.name}`} title="Edit page & thresholds" onClick={() => w.editPage(r.route)}><Pencil className="h-4 w-4" /></Button>
                    </span>
                  </Cell>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
