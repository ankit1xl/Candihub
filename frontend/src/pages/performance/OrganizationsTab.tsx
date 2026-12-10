/* featureos:page-performance@1.2.0 */
import { useState } from "react";
import { Eye } from "lucide-react";
import { cn } from "@/lib/utils";
import { fmtInt, fmtMs, fmtPct, plural, useScope, type OrgsOut } from "@/lib/perf";
import { Button, EmptyState, ErrorState, Skeleton } from "@/components/ui";
import { Pagination, SearchInput } from "@/components/ListControls";
import { ExportButton } from "@/components/export/ExportDialog";
import { usePerf } from "./data";
import { Cell, Chip, levelTone, Sort, SortTh, Sparkline, StatusBadge, Tile } from "./parts";

const STATUSES = ["critical", "slow", "warning", "healthy"] as const;

export default function OrganizationsTab() {
  const { scope, set } = useScope();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<string>("");
  const [sort, setSort] = useState<Sort>({ key: "p95", dir: "desc" });
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const data = usePerf<OrgsOut>("organizations", scope, { q, status, sort: sort.key, dir: sort.dir, limit: size, offset: (page - 1) * size });
  if (data.isError) return <ErrorState error={data.error} onRetry={() => data.refetch()} />;
  const d = data.data;
  if (!d) return <Skeleton className="h-96" />;
  const att = d.tiles.attention;
  const needs = att.critical + att.slow + att.warning;
  const ss = (s: Sort) => { setSort(s); setPage(1); };
  const narrow = (id: number) => set({ organization: String(id), tab: "overview" }, true);
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Tile label="Organizations with page loads" value={fmtInt(d.tiles.organizations)} meaning="Opened at least one page in this period" />
        <Tile label="Users" value={fmtInt(d.tiles.users)} meaning="Counted once a day each, per organization" />
        <Tile label="Page loads" value={fmtInt(d.tiles.loads)} meaning="Across every organization" />
        <Tile label="Need attention" value={fmtInt(needs)} status={att.critical ? "critical" : att.slow ? "slow" : att.warning ? "warning" : "healthy"}
          meaning={needs ? `${att.critical} critical · ${att.slow} slow · ${att.warning} warning` : "Every organization is within its limits"} />
      </div>
      <div className="rounded-[14px] bg-card shadow-card">
        <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3">
          <div className="flex flex-wrap gap-1 rounded-[10px] bg-sunken p-0.75 shadow-[inset_0_0_0_1px_var(--border)]">
            <Chip active={!status} onClick={() => { setStatus(""); setPage(1); }} count={d.counts.all}>All</Chip>
            {STATUSES.map((s) => <Chip key={s} status={s} active={status === s} count={d.counts[s]} onClick={() => { setStatus(status === s ? "" : s); setPage(1); }}>{s[0].toUpperCase() + s.slice(1)}</Chip>)}
          </div>
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1); }} placeholder="Search organizations" className="w-56 max-sm:w-full" delay={200} />
          <ExportButton className="ml-auto max-sm:ml-0" request={{ source: "perf-organizations", params: { ...scope, q, status, sort: sort.key, dir: sort.dir },
            filters: [{ label: "Period", value: d.items[0] ? scope.period : scope.period }, ...(q ? [{ label: "Search", value: q }] : []), ...(status ? [{ label: "Status", value: status }] : [])] }} />
        </div>
        {!d.items.length ? (
          <EmptyState title={q || status ? "No organization matches" : "No organization opened a page in this period"}
            description={q || status ? undefined : "Organizations appear here once their people open pages"}
            action={q || status ? <Button variant="outline" size="sm" onClick={() => { setQ(""); setStatus(""); }}>Clear filters</Button> : undefined} />
        ) : (
          <>
            <div className="relative overflow-x-auto">
              <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
                <thead><tr>
                  <SortTh label="SR" /><SortTh k="name" label="Organization" sort={sort} onSort={ss} defaultDir="asc" />
                  <SortTh label="Trend" sub="P95 per hour or day" />
                  <SortTh k="loads" label="Page loads" sub="users" sort={sort} onSort={ss} align="right" />
                  <SortTh k="avg" label="Average" sort={sort} onSort={ss} align="right" />
                  <SortTh k="p95" label="Slowest 5 of 100" sub="P95" sort={sort} onSort={ss} align="right" />
                  <SortTh k="p99" label="Slowest 1 of 100" sub="P99" sort={sort} onSort={ss} align="right" />
                  <SortTh k="errors" label="Errors" sub="loads with a failed request" sort={sort} onSort={ss} align="right" />
                  <SortTh label="Slowest page" sub="by P95" />
                  <SortTh label="Data size" sub="active candidates · open jobs" title="How much this organization holds: more data often means slower pages" align="right" />
                  <SortTh k="incidents" label="Incidents" sub="open" sort={sort} onSort={ss} align="right" />
                  <SortTh k="status" label="Status" sort={sort} onSort={ss} />
                  <SortTh label={<span className="sr-only">View</span>} />
                </tr></thead>
                <tbody>
                  {d.items.map((o, i) => (
                    <tr key={o.id} data-open="" tabIndex={0} onClick={() => narrow(o.id)} onKeyDown={(e) => e.key === "Enter" && e.target === e.currentTarget && narrow(o.id)}>
                      <Cell className="text-faint tabular">{(page - 1) * size + i + 1}</Cell>
                      <Cell className="min-w-[10rem] font-medium">{o.name}</Cell>
                      <Cell>{o.trend.length >= 2 ? <Sparkline points={o.trend.map((t) => t.p95)} label={`P95 trend of ${o.name}`} /> : <span className="text-xs text-faint">No trend yet</span>}</Cell>
                      <Cell right><p>{fmtInt(o.loads)}</p><p className="text-xs text-faint">{plural(o.users, "user")}</p></Cell>
                      <Cell right>{fmtMs(o.avg)}</Cell>
                      <Cell right className={levelTone(o.status)}>{fmtMs(o.p95)}</Cell>
                      <Cell right>{fmtMs(o.p99)}</Cell>
                      <Cell right className={cn(o.errors > 0 && "text-warning")}>{fmtPct(o.errors)}</Cell>
                      <Cell className="min-w-[9rem]">{o.slowest ? <><p>{o.slowest.name}</p><p className="text-xs text-faint">{fmtMs(o.slowest.p95)}</p></> : "—"}</Cell>
                      <Cell right><p>{fmtInt(o.candidates)}</p><p className="text-xs text-faint">{plural(o.jobs, "open job")}</p></Cell>
                      <Cell right className={cn(o.incidents > 0 && "text-destructive")}>{fmtInt(o.incidents)}</Cell>
                      <Cell><StatusBadge status={o.status} /></Cell>
                      <Cell>
                        <Button variant="ghost" size="icon" aria-label={`Show only ${o.name}`} title="Show only this organization"
                          onClick={(e) => { e.stopPropagation(); narrow(o.id); }}><Eye className="h-4 w-4" /></Button>
                      </Cell>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pageSize={size} total={d.total} onPageChange={setPage} onPageSizeChange={(s) => { setSize(s); setPage(1); }} noun="organizations" className="border-t border-border px-4 py-3" />
          </>
        )}
      </div>
    </div>
  );
}
