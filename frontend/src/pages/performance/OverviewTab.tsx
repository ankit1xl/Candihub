/* featureos:page-performance@1.2.0 */
import { useState } from "react";
import { Check, Minus } from "lucide-react";
import { cn } from "@/lib/utils";
import { fmtInt, fmtLimit, fmtMs, fmtPct, plural, useScope, when, type Alert, type Level, type Overview, type PagesOut } from "@/lib/perf";
import { ErrorState, Skeleton } from "@/components/ui";
import { usePerf } from "./data";
import { Chip, Delta, LoadChart, Section, StatusBadge, StatusDot, Tile } from "./parts";
import { PagesTable } from "./PagesTab";
import { useWindows } from "./windows";

const ALERT_WORD: Record<string, string> = {
  warning: "Warning", slow: "Slow", critical: "Critical", escalation: "Escalation", recovery: "Recovery", test: "Test",
};

export default function OverviewTab() {
  const { scope, set } = useScope();
  const q = usePerf<Overview>("overview", scope);
  const alerts = usePerf<{ items: Alert[] }>("alerts", null, { organization: scope.organization, limit: 5 });
  const w = useWindows();
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const o = q.data;
  if (!o) return <OverviewSkeleton />;
  const cmp = o.scope.compareLabel;
  const h = o.health;
  const openPages = (status: Level | "") => set({ tab: "pages", status: status || null }, true);
  return (
    <div className="space-y-4">
      <div className="rounded-[14px] bg-card px-5 py-4 shadow-card">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <div className="min-w-[12rem] flex-1">
            <p className="text-[0.8125rem] text-muted-foreground">
              <span className="text-foreground tabular">{h.measured}</span> of {plural(h.total, "page")} measured in {o.scope.periodLabel.toLowerCase()}
            </p>
            <div className="mt-2 flex h-2 overflow-hidden rounded-full bg-muted" role="img"
              aria-label={`${h.counts.healthy} healthy, ${h.counts.warning} warning, ${h.counts.slow} slow, ${h.counts.critical} critical, ${h.total - h.measured} not opened`}>
              {(["healthy", "warning", "slow", "critical"] as const).map((s) => h.counts[s] > 0 && (
                <span key={s} style={{ width: `${(h.counts[s] / h.total) * 100}%` }}
                  className={cn(s === "healthy" ? "bg-success" : s === "warning" ? "bg-warning" : s === "slow" ? "bg-slow" : "bg-destructive")} />
              ))}
            </div>
          </div>
          <div className="flex flex-wrap gap-1">
            {(["critical", "slow", "warning", "healthy"] as const).map((s) => (
              <Chip key={s} status={s} count={h.counts[s]} onClick={() => openPages(s)} title="Open these pages">{s[0].toUpperCase() + s.slice(1)}</Chip>
            ))}
          </div>
          <div className="text-[0.8125rem] text-muted-foreground"><span className="text-foreground tabular">{fmtInt(o.users)}</span> {o.users === 1 ? "user" : "users"}</div>
          <button type="button" onClick={() => set({ tab: "incidents" }, true)}
            className={cn("rounded-lg px-3 py-1.5 text-left text-[0.8125rem] hover:bg-hover", o.openIncidents ? "bg-destructive-soft text-destructive" : "bg-sunken text-muted-foreground")}>
            <span className="tabular font-medium">{o.openIncidents}</span> open {o.openIncidents === 1 ? "incident" : "incidents"}
          </button>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Tile label="Page loads" value={fmtInt(o.tiles.loads.value)} meaning="Pages opened in this period"
          foot={<Delta now={o.tiles.loads.value || null} prev={o.tiles.loads.prev} lowerIsBetter={false} label={cmp} format={(n) => fmtInt(n)} />} />
        <Tile label="Average page load" value={fmtMs(o.tiles.avg.value)} meaning="All opens added up, divided by their number"
          foot={<Delta now={o.tiles.avg.value} prev={o.tiles.avg.prev} label={cmp} />} />
        <Tile label="Slowest 5 of 100 (P95)" value={fmtMs(o.tiles.p95.value)} status={o.tiles.p95.value === null ? undefined : o.tiles.p95.status}
          meaning={`Warning over ${fmtLimit(h.limits.warning)}, Critical over ${fmtLimit(h.limits.critical)}`}
          foot={<Delta now={o.tiles.p95.value} prev={o.tiles.p95.prev} label={cmp} />} />
        <Tile label="Slowest 1 of 100 (P99)" value={fmtMs(o.tiles.p99.value)} meaning="The very slowest opens"
          foot={<Delta now={o.tiles.p99.value} prev={o.tiles.p99.prev} label={cmp} />} />
      </div>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <Section title="Page load time" description={`Every page together · ${o.scope.periodLabel}`}
          action={<button type="button" className="text-xs text-primary hover:underline" onClick={() => w.loadHelp()}>How the load times are worked out</button>}>
          <div className="px-5 pb-4"><LoadChart chart={o.chart} bucket={o.scope.bucket} tz={o.scope.tz} /></div>
        </Section>
        <Section title="Recent alerts" description="The last emails the monitor sent or held back"
          action={<button type="button" className="text-xs text-primary hover:underline" onClick={() => set({ tab: "alerts" }, true)}>All alerts</button>}>
          {!alerts.data ? <div className="px-5 pb-4"><Skeleton className="h-32" /></div> : !alerts.data.items.length ? (
            <div className="px-5 pb-6 pt-2 text-center">
              <p className="text-sm font-medium">All quiet</p>
              <p className="mt-1 text-[0.8125rem] text-faint">No page has stayed over its limit long enough to send an email</p>
            </div>
          ) : (
            <ul className="pb-2">
              {alerts.data.items.map((a) => (
                <li key={a.id} className="flex items-start gap-2.5 border-t border-border px-5 py-2.5 text-[0.8125rem]">
                  <StatusDot status={a.kind === "recovery" ? "healthy" : a.kind === "critical" || a.kind === "escalation" ? "critical" : a.kind === "slow" ? "slow" : a.kind === "warning" ? "warning" : "none"} className="mt-1.5" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate"><span className="font-medium">{ALERT_WORD[a.kind] ?? a.kind}</span> · {a.page ?? "Test email"}{a.company ? ` · ${a.company}` : ""}</p>
                    <p className="text-xs text-faint">{when(a.at)} · {a.delivery === "sent" ? `sent to ${plural(a.recipients.length, "recipient")}` : a.delivery}</p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>

      <SlowestPages />

      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="At a glance" description={o.scope.organizationName ? `${o.scope.organizationName} · ${o.scope.periodLabel}` : `Every organization · ${o.scope.periodLabel}`}>
          <dl className="pb-2 text-[0.8125rem]">
            <Glance label="Failed requests" value={o.glance.loads ? `About ${Math.round(o.glance.errorPct ?? 0)} of every 100 opens` : "No opens yet"}
              meaning="Opens where at least one request to the server failed" limit={`limit ${o.glance.errorLimit} of 100`}
              status={o.glance.loads ? o.glance.errorLevel : "none"} onClick={() => set({ tab: "pages", sort: "errors" }, true)} />
            <Glance label="People" value={plural(o.users, "user")} meaning="Counted once a day each, never identified" />
            <Glance label="Pages opened" value={`${o.glance.pagesOpened} of ${o.glance.pagesTotal}`} meaning="Pages of the app opened at least once"
              onClick={() => set({ tab: "pages", measured: "false" }, true)} />
            <Glance label="Open incidents" value={String(o.openIncidents)}
              meaning={o.newestIncident ? `Newest: ${o.newestIncident.page}${o.newestIncident.company ? ` at ${o.newestIncident.company}` : ""}, since ${when(o.newestIncident.startedAt)}` : "None right now"}
              status={o.openIncidents ? o.newestIncident?.severity ?? "critical" : "healthy"} onClick={() => set({ tab: "incidents" }, true)} />
          </dl>
        </Section>
        <Section title="What is recorded" description="Each page open keeps timings only">
          <div className="space-y-3 px-5 pb-4 text-[0.8125rem]">
            <div className="flex flex-wrap gap-1.5">
              {["Page pattern, e.g. /candidates/:id", "Load time", "First byte, main content", "API call timings and sizes", "Database table and command", "Device type and browser", "A daily anonymous code"].map((t) => (
                <span key={t} className="inline-flex items-center gap-1 rounded-md bg-success-soft px-2 py-0.5 text-xs text-success"><Check className="h-3 w-3" />{t}</span>
              ))}
            </div>
            <p className="text-xs text-faint">Never recorded</p>
            <div className="flex flex-wrap gap-1.5">
              {["Names or emails", "Record ids", "Search words", "What was on the page", "Query values", "IP addresses", "The super admin's pages"].map((t) => (
                <span key={t} className="inline-flex items-center gap-1 rounded-md bg-muted px-2 py-0.5 text-xs text-muted-foreground"><Minus className="h-3 w-3" />{t}</span>
              ))}
            </div>
          </div>
        </Section>
      </div>
    </div>
  );
}

function Glance({ label, value, meaning, limit, status, onClick }: {
  label: string; value: string; meaning: string; limit?: string; status?: Level | "none"; onClick?: () => void;
}) {
  const body = (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0">
        <p className="flex flex-wrap items-center gap-2 font-medium">{value}{status && status !== "none" && status !== "healthy" && <StatusBadge status={status} />}</p>
        <p className="text-xs text-faint">{meaning}{limit ? ` · ${limit}` : ""}</p>
      </dd>
    </>
  );
  const cls = "grid w-full grid-cols-[8rem_minmax(0,1fr)] gap-3 border-t border-border px-5 py-2.5 text-left";
  return onClick ? <button type="button" onClick={onClick} className={cn(cls, "hover:bg-hover")}>{body}</button> : <div className={cls}>{body}</div>;
}

function SlowestPages() {
  const { scope, set } = useScope();
  const [size, setSize] = useState(5);
  const q = usePerf<PagesOut>("pages", scope, { limit: 100, sort: "p95", dir: "desc" });
  return (
    <Section title="Slowest pages" description="By the slowest 5 of 100 opens · open a page for where its time goes"
      action={<>
        <div className="flex gap-0.5 rounded-lg bg-sunken p-0.5 text-xs" role="group" aria-label="Rows">
          {[5, 10, 25].map((n) => (
            <button key={n} type="button" aria-pressed={size === n} onClick={() => setSize(n)}
              className={cn("rounded-md px-2 py-1", size === n ? "bg-panel text-foreground shadow-raise dark:bg-muted" : "text-muted-foreground hover:text-foreground")}>{n}</button>
          ))}
        </div>
        <button type="button" className="text-xs text-primary hover:underline" onClick={() => set({ tab: "pages" }, true)}>Every page</button>
      </>}>
      {!q.data ? <div className="px-5 pb-4"><Skeleton className="h-40" /></div> : (
        <PagesTable rows={q.data.items} compact limit={size} emptyText="No page was opened in this period" />
      )}
      {q.data && q.data.items.length > 0 && (
        <p className="border-t border-border px-5 py-2.5 text-xs text-faint tabular">
          Waited in total across these pages: {fmtMs(q.data.items.reduce((n, r) => n + r.total, 0))} · failed requests {fmtPct(avgErr(q.data.items))}
        </p>
      )}
    </Section>
  );
}

const avgErr = (rows: { loads: number; failedLoads: number }[]) => {
  const loads = rows.reduce((n, r) => n + r.loads, 0);
  return loads ? (100 * rows.reduce((n, r) => n + r.failedLoads, 0)) / loads : null;
};

function OverviewSkeleton() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-20" />
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-32" />)}</div>
      <Skeleton className="h-72" />
    </div>
  );
}
