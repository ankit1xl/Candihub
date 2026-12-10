/* featureos:page-performance@1.2.0 */
import { useEffect, useState } from "react";
import { AlertTriangle, BookOpen, Pencil, Sparkles } from "lucide-react";
import { cn } from "@/lib/utils";
import {
  fmtInt, fmtKb, fmtLimit, fmtMs, fmtPct, KIND_LABEL, levelOf, plural, STATUS_LABEL, useScope, when,
  type ApiCall, type Command, type Detail, type Figures, type Level, type Thresholds,
} from "@/lib/perf";
import { Button, EmptyState, ErrorState, Select, Skeleton } from "@/components/ui";
import { Pagination, SearchInput } from "@/components/ListControls";
import { ExportButton } from "@/components/export/ExportDialog";
import { prefersReducedMotion } from "@/lib/motion";
import { usePerf } from "./data";
import { Cell, Delta, LoadChart, PART_COLOR, PART_LABEL, Section, Sort, SortTh, SplitBar, StatusBadge, Tile, levelTone } from "./parts";
import { useWindows } from "./windows";

const FEW = 20;

export default function PageDetailTab({ route }: { route: string }) {
  const { scope, params, set } = useScope();
  const w = useWindows();
  const q = usePerf<Detail>("pages/detail", scope, { route });
  const focus = params.get("focus");
  useEffect(() => {
    if (!q.data || (focus !== "api" && focus !== "db")) return;
    const t = setTimeout(() => document.getElementById(`perf-${focus}`)?.scrollIntoView({ block: "start", behavior: prefersReducedMotion() ? "auto" : "smooth" }), 60);
    return () => clearTimeout(t);
  }, [q.data, focus]);
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  if (!d) return <Skeleton className="h-96" />;
  const f = d.figures;
  const p = d.previous;
  const cmp = d.scope.compareLabel;
  const th = d.limits;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-[14px] bg-card px-5 py-4 shadow-card">
        <div className="min-w-0">
          <h2 className="flex flex-wrap items-center gap-2 text-lg font-medium">{d.page.name} <StatusBadge status={d.status} /></h2>
          <p className="mt-0.5 text-[0.8125rem] text-faint">{d.page.route} · Type: {KIND_LABEL[d.page.kind] ?? d.page.kind}{!d.page.monitored && " · monitoring paused"}
            {d.incident && <> · <button type="button" className="text-destructive hover:underline" onClick={() => set({ tab: "incidents" }, true)}>incident #{d.incident.id} open since {when(d.incident.startedAt)}</button></>}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="ghost" size="sm" onClick={() => w.guide("how")}><BookOpen /> How these are measured</Button>
          <Button variant="outline" size="sm" disabled={!f} onClick={() => w.fixPrompt([route])}><Sparkles /> Fix prompt</Button>
          <Button variant="outline" size="sm" onClick={() => w.editPage(route)}><Pencil /> Edit page & thresholds</Button>
        </div>
      </div>

      {!f ? (
        <div className="rounded-[14px] bg-card shadow-card">
          <EmptyState title="Not opened in this period" description="Pick a longer period above, or another organization, to see this page's figures" />
        </div>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-3 xl:grid-cols-6">
            <Tile label="Page loads" value={fmtInt(f.loads)} meaning={plural(f.users, "user")} foot={<Delta now={f.loads} prev={p?.loads} lowerIsBetter={false} label={cmp} format={fmtInt} />} />
            <Tile label="Average open" value={fmtMs(f.avg)} meaning="All opens ÷ count" foot={<Delta now={f.avg} prev={p?.avg} label={cmp} />} />
            <Tile label="Typical open" value={fmtMs(f.p50)} meaning="P50: half were faster" foot={<Delta now={f.p50} prev={p?.p50} label={cmp} />} />
            <Tile label="Slowest 5 of 100" value={fmtMs(f.p95)} status={levelOf(f.p95, th, "pageLoad")} meaning={`P95 · Warning over ${fmtLimit(th.pageLoad.warning)}`} foot={<Delta now={f.p95} prev={p?.p95} label={cmp} />} />
            <Tile label="Slowest 1 of 100" value={fmtMs(f.p99)} meaning="P99: the very slowest" foot={<Delta now={f.p99} prev={p?.p99} label={cmp} />} />
            <Tile label="Waited in total" value={fmtMs(f.total)} meaning="Every open added up" foot={<Delta now={f.total} prev={p?.total} label={cmp} />} />
          </div>

          <PlainWords f={f} th={th} name={d.page.name} />

          <div className="grid gap-3 sm:grid-cols-3 xl:grid-cols-6">
            <Vital label="First byte (TTFB)" sub="P95 · full loads" value={fmtMs(f.ttfb)} level={f.ttfb === null ? null : levelOf(f.ttfb, th, "ttfb")} none={!f.fullLoads} help={() => w.guide("ttfb")} />
            <Vital label="First content (FCP)" sub="P75 · full loads" value={fmtMs(f.fcp)} level={f.fcp === null ? null : f.fcp > 3000 ? "slow" : f.fcp > 1800 ? "warning" : "healthy"} none={!f.fullLoads} help={() => w.guide("fcp")} />
            <Vital label="Main content (LCP)" sub="P75 · full loads" value={fmtMs(f.lcp)} level={f.lcp === null ? null : levelOf(f.lcp, th, "lcp")} none={!f.fullLoads} help={() => w.guide("lcp")} />
            <Vital label="Layout shift (CLS)" sub="P75" value={f.cls === null ? "—" : f.cls.toFixed(2)} level={f.cls === null ? null : f.cls > 0.25 ? "slow" : f.cls > 0.1 ? "warning" : "healthy"} help={() => w.guide("cls")} />
            <Vital label="Responsiveness (INP)" sub="P75" value={fmtMs(f.inp)} level={f.inp === null ? null : f.inp > 500 ? "slow" : f.inp > 200 ? "warning" : "healthy"} help={() => w.guide("inp")} />
            <Vital label="Loads with a failed request" sub={`${plural(f.failedLoads, "load")} of ${fmtInt(f.loads)}`} value={fmtPct(f.errors)} level={levelOf(f.errors, th, "errorRate")} help={() => w.guide("err")} />
          </div>

          <Section title="Load time" description={`${d.page.name} · ${d.scope.periodLabel}`}
            action={<button type="button" className="text-xs text-primary hover:underline" onClick={() => w.loadHelp()}>How the load times are worked out</button>}>
            <div className="px-5 pb-4"><LoadChart chart={d.chart} bucket={d.scope.bucket} tz={d.scope.tz} /></div>
          </Section>

          <WhereTimeGoes d={d} />
          <ApiCalls route={route} d={d} />
          <Commands route={route} d={d} />
          <WhoAndHow d={d} />
        </>
      )}

      <Section title="Same page, other organizations" description="Every organization, whatever the filter above says: is it the page, or one organization's data?">
        {!d.others.length ? <p className="px-5 pb-5 text-[0.8125rem] text-faint">No organization opened this page in this period</p> : (
          <div className="relative overflow-x-auto">
            <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
              <thead><tr><SortTh label="Organization" /><SortTh label="Page loads" align="right" /><SortTh label="Users" align="right" /><SortTh label="Average" align="right" /><SortTh label="Slowest 5 of 100" align="right" /></tr></thead>
              <tbody>
                {d.others.map((o) => (
                  <tr key={o.id} data-open="" tabIndex={0} onClick={() => set({ organization: String(o.id) })} onKeyDown={(e) => e.key === "Enter" && set({ organization: String(o.id) })}
                    className={cn(String(o.id) === scope.organization && "bg-primary-soft/40")}>
                    <Cell className="font-medium">{o.name}</Cell><Cell right>{fmtInt(o.loads)}</Cell><Cell right>{fmtInt(o.users)}</Cell>
                    <Cell right>{fmtMs(o.avg)}</Cell><Cell right className={levelTone(levelOf(o.p95, th, "pageLoad"))}>{fmtMs(o.p95)}</Cell>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Section title="Incident and alert history" description="This page's incidents and the emails about them">
        {!d.history.length ? <p className="px-5 pb-5 text-[0.8125rem] text-faint">No incidents or alerts for this page in this scope</p> : (
          <ul className="pb-2 text-[0.8125rem]">
            {d.history.map((h) => (
              <li key={`${h.type}-${h.id}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border px-5 py-2.5">
                <span className="w-32 shrink-0 tabular text-faint">{when(h.at)}</span>
                {h.type === "incident" ? (
                  <><StatusBadge status={h.severity} /><span>Incident #{h.id} · {h.status.replace("_", " ")}</span><span className="text-faint">peak {fmtMs(h.p95)} over {fmtMs(h.threshold)}{h.company ? ` · ${h.company}` : ""}</span></>
                ) : (
                  <><span className="rounded bg-muted px-1.5 text-xs">{h.kind} email</span><span>{h.delivery}</span><span className="text-faint">{plural(h.recipients.length, "recipient")}{h.company ? ` · ${h.company}` : ""}</span></>
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  );
}

function Vital({ label, sub, value, level, none, help }: { label: string; sub: string; value: string; level: Level | null; none?: boolean; help: () => void }) {
  const verdict = none ? "No full loads in this period" : level === null ? "Not measured by this browser" : level === "healthy" ? "Good" : `${STATUS_LABEL[level]}`;
  return (
    <button type="button" onClick={help} className="flex min-w-0 flex-col rounded-[14px] bg-card px-4 py-3.5 text-left shadow-card hover:bg-hover">
      <span className="text-[0.8125rem] text-muted-foreground">{label}</span>
      <span className="text-[0.6875rem] text-faint">{sub}</span>
      <span className={cn("mt-2 text-xl font-medium tabular", level && !none && levelTone(level))}>{none ? "—" : value}</span>
      <span className={cn("mt-0.5 text-xs", level && level !== "healthy" && !none ? levelTone(level) : "text-faint")}>{verdict}</span>
    </button>
  );
}

function PlainWords({ f, th, name }: { f: Figures; th: Thresholds; name: string }) {
  const level = levelOf(f.p95, th, "pageLoad");
  const half = fmtMs(f.p50);
  return (
    <div className="space-y-2">
      <p className="rounded-[14px] bg-sunken px-5 py-3 text-[0.8125rem] leading-5 text-muted-foreground">
        <span className="font-medium text-foreground">In plain words: </span>
        {name} was opened {plural(f.loads, "time")} by {plural(f.users, "person", "people")}. Half the opens took {half} or less; the slowest 5 in 100 took {fmtMs(f.p95)} or more,
        {level === "healthy" ? ` within the ${fmtLimit(th.pageLoad.warning)} limit.` : ` over the ${fmtLimit(th.pageLoad[level === "warning" ? "warning" : level === "slow" ? "slow" : "critical"])} ${STATUS_LABEL[level]} limit.`}
        {f.failedLoads > 0 ? ` ${plural(f.failedLoads, "open")} had a failed request.` : " No open had a failed request."}
      </p>
      {f.loads < FEW && (
        <p className="flex items-start gap-2 rounded-[14px] bg-warning-soft px-5 py-3 text-[0.8125rem] text-foreground">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
          Only {plural(f.loads, "open")} — with so few, 'typical' and 'slowest' are simply those opens. The figures start to mean something from about 20 opens.
        </p>
      )}
    </div>
  );
}

function WhereTimeGoes({ d }: { d: Detail }) {
  const parts = d.parts;
  const total = parts ? parts.db + parts.api + parts.network + parts.render : 0;
  const r = d.resolve;
  return (
    <Section title="Where the time goes" description="An average open, split by what it waited for">
      <div className="grid gap-4 px-5 pb-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="space-y-3">
          {parts && total > 0 && <SplitBar className="h-2.5" parts={(["db", "api", "network", "render"] as const).map((k) => ({ key: k, value: parts[k], color: PART_COLOR[k], label: PART_LABEL[k] }))} />}
          <ul className="grid gap-2 text-[0.8125rem]">
            {(["db", "api", "network", "render"] as const).map((k) => (
              <li key={k} className="flex items-center gap-2.5">
                <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: PART_COLOR[k] }} />
                <span className="flex-1">{PART_LABEL[k]}</span>
                <span className="tabular">{parts ? fmtMs(parts[k]) : "—"}</span>
                <span className="w-12 text-right tabular text-faint">{parts && total ? `${Math.round((parts[k] / total) * 100)} %` : ""}</span>
              </li>
            ))}
          </ul>
        </div>
        <div className={cn("rounded-lg px-4 py-3 text-[0.8125rem]", !r || r.kind === "ok" ? "bg-success-soft" : "bg-warning-soft")}>
          <p className="text-xs text-faint">How to resolve</p>
          {d.scope.organization === "all" && r && r.kind !== "ok" ? (
            <p className="mt-1 text-foreground">Pick one organization in the filter above for a diagnosis — causes are attributed per organization</p>
          ) : (
            <>
              <p className="mt-1 font-medium text-foreground">{r?.text ?? "Not opened in this period"}</p>
              {r?.problem && <p className="mt-1 text-muted-foreground">{r.problem}</p>}
              {r?.action && <p className="mt-1 text-muted-foreground">{r.action}</p>}
              {r?.why && <p className="mt-1 text-xs text-faint">{r.why}</p>}
            </>
          )}
        </div>
      </div>
    </Section>
  );
}

const API_SORTS = ["endpoint", "perLoad", "calls", "avg", "p95", "fb", "server", "db", "kb", "errors", "status"];

function ApiCalls({ route, d }: { route: string; d: Detail }) {
  const { scope } = useScope();
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<"" | "slow" | "errors">("");
  const [sort, setSort] = useState<Sort>({ key: "avg", dir: "desc" });
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const data = usePerf<{ items: ApiCall[]; total: number; loads: number }>("pages/detail/api-calls", scope,
    { route, q, filter, sort: API_SORTS.includes(sort.key) ? sort.key : "avg", dir: sort.dir, limit: size, offset: (page - 1) * size });
  const a = d.api;
  return (
    <Section id="perf-api" title="API calls" description="Every request the page made while it was opening, by address pattern"
      action={<ExportButton request={{ source: "perf-api-calls", params: { ...scope, page: route, q, filter, sort: sort.key, dir: sort.dir }, filters: [{ label: "Page", value: route }] }} />}>
      <div className="grid grid-cols-2 gap-px border-y border-border bg-border text-[0.8125rem] sm:grid-cols-4">
        {[["Endpoints", fmtInt(a.endpoints)], ["Calls per open", a.callsPerLoad === null ? "—" : a.callsPerLoad.toFixed(1)],
          ["API time per open", fmtMs(a.apiTimePerLoad)], ["Slowest", a.slowest ? `${a.slowest.m} ${a.slowest.p} · ${fmtMs(a.slowest.avg)}` : "—"]].map(([k, v]) => (
          <div key={k} className="min-w-0 bg-card px-5 py-2.5"><p className="text-xs text-faint">{k}</p><p className="truncate tabular" title={v}>{v}</p></div>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2 px-4 py-3">
        <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1); }} placeholder="Search endpoints" className="w-56 max-sm:w-full" delay={200} />
        <Select value={filter || "all"} onChange={(v) => { setFilter(v === "all" ? "" : (v as "slow" | "errors")); setPage(1); }} aria-label="Show"
          options={[{ value: "all", label: "Every call" }, { value: "slow", label: "Over a limit" }, { value: "errors", label: "With errors" }]} className="w-36" />
        <span className="ml-auto flex flex-wrap items-center gap-3 text-xs text-faint max-sm:ml-0">
          {(["db", "api", "network"] as const).map((k) => <span key={k} className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: PART_COLOR[k] }} />{k === "db" ? "Database" : k === "api" ? "API work" : "Network"}</span>)}
        </span>
      </div>
      {!data.data ? <div className="px-4 pb-4"><Skeleton className="h-40" /></div> : !data.data.items.length ? (
        <p className="px-5 pb-5 text-[0.8125rem] text-faint">{q || filter ? "No call matches" : "This page made no API calls while opening"}</p>
      ) : (
        <>
          <div className="relative overflow-x-auto">
            <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
              <thead>
                <tr>
                  <SortTh label="SR" />
                  <SortTh k="endpoint" label="Endpoint" sub="method · pattern" sort={sort} onSort={(s) => { setSort(s); setPage(1); }} defaultDir="asc" />
                  {([["perLoad", "Per open"], ["calls", "Calls"], ["avg", "Avg"], ["p95", "P95"], ["fb", "First byte"]] as const).map(([k, l]) =>
                    <SortTh key={k} k={k} label={l} sort={sort} onSort={(s) => { setSort(s); setPage(1); }} align="right" />)}
                  <SortTh label="Split" sub="db · api · network" />
                  {([["server", "API time"], ["db", "Database"], ["kb", "Size"], ["errors", "Errors"]] as const).map(([k, l]) =>
                    <SortTh key={k} k={k} label={l} sort={sort} onSort={(s) => { setSort(s); setPage(1); }} align="right" />)}
                  <SortTh k="status" label="Status" sort={sort} onSort={(s) => { setSort(s); setPage(1); }} />
                </tr>
              </thead>
              <tbody>
                {data.data.items.map((c, i) => (
                  <tr key={c.endpoint}>
                    <Cell className="text-faint tabular">{(page - 1) * size + i + 1}</Cell>
                    <Cell className="min-w-[14rem]"><p className="font-mono text-xs">{c.endpoint}</p>{c.dbn !== null && <p className="text-xs text-faint">{c.dbn.toFixed(1)} database commands per call</p>}</Cell>
                    <Cell right>{c.perLoad === null ? "—" : c.perLoad.toFixed(1)}</Cell>
                    <Cell right>{fmtInt(c.calls)}</Cell>
                    <Cell right>{fmtMs(c.avg)}</Cell>
                    <Cell right className={levelTone(c.status)}>{fmtMs(c.p95)}</Cell>
                    <Cell right>{fmtMs(c.fb)}</Cell>
                    <Cell className="w-28">{c.split ? <SplitBar parts={(["db", "api", "network"] as const).map((k) => ({ key: k, value: c.split![k], color: PART_COLOR[k], label: k }))} /> : <span className="text-faint">—</span>}</Cell>
                    <Cell right>{fmtMs(c.server)}</Cell>
                    <Cell right>{fmtMs(c.db)}</Cell>
                    <Cell right>{fmtKb(c.kb)}</Cell>
                    <Cell right className={cn(c.errors > 0 && "text-destructive")}>{fmtInt(c.errors)}</Cell>
                    <Cell><StatusBadge status={c.status} /></Cell>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pageSize={size} total={data.data.total} onPageChange={setPage} onPageSizeChange={(s) => { setSize(s); setPage(1); }} noun="endpoints" className="border-t border-border px-4 py-3" />
        </>
      )}
    </Section>
  );
}

const CMD_SORTS = ["label", "endpoint", "avg", "max", "runs", "share", "status"];

function Commands({ route, d }: { route: string; d: Detail }) {
  const { scope } = useScope();
  const [q, setQ] = useState("");
  const [over, setOver] = useState(false);
  const [sort, setSort] = useState<Sort>({ key: "avg", dir: "desc" });
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const data = usePerf<{ items: Command[]; total: number }>("pages/detail/commands", scope,
    { route, q, filter: over ? "over" : "", sort: CMD_SORTS.includes(sort.key) ? sort.key : "avg", dir: sort.dir, limit: size, offset: (page - 1) * size });
  const c = d.commands;
  const ss = (s: Sort) => { setSort(s); setPage(1); };
  return (
    <Section id="perf-db" title="Slow database commands" description="Table and command only · never a query's values"
      action={<ExportButton request={{ source: "perf-commands", params: { ...scope, page: route, q, filter: over ? "over" : "", sort: sort.key, dir: sort.dir }, filters: [{ label: "Page", value: route }] }} />}>
      <div className="grid grid-cols-3 gap-px border-y border-border bg-border text-[0.8125rem]">
        {[["Commands", fmtInt(c.commands)], ["Runs", fmtInt(c.runs)], [`Over ${fmtLimit(d.limits.db.warning)} on average`, fmtInt(c.over)]].map(([k, v]) => (
          <div key={k} className="bg-card px-5 py-2.5"><p className="text-xs text-faint">{k}</p><p className="tabular">{v}</p></div>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2 px-4 py-3">
        <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1); }} placeholder="Search commands" className="w-56 max-sm:w-full" delay={200} />
        <Select value={over ? "over" : "all"} onChange={(v) => { setOver(v === "over"); setPage(1); }} aria-label="Show"
          options={[{ value: "all", label: "Every command" }, { value: "over", label: "Over the limit" }]} className="w-40" />
      </div>
      {!data.data ? <div className="px-4 pb-4"><Skeleton className="h-32" /></div> : !data.data.items.length ? (
        <p className="px-5 pb-5 text-[0.8125rem] text-faint">{q || over ? "No command matches" : "No database commands were reported for this page"}</p>
      ) : (
        <>
          <div className="relative overflow-x-auto">
            <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
              <thead><tr>
                <SortTh label="SR" /><SortTh k="label" label="Command" sub="table.command" sort={sort} onSort={ss} defaultDir="asc" />
                <SortTh k="endpoint" label="Behind" sub="the API call" sort={sort} onSort={ss} defaultDir="asc" />
                <SortTh k="avg" label="Avg" sort={sort} onSort={ss} align="right" /><SortTh k="max" label="Max" sort={sort} onSort={ss} align="right" />
                <SortTh k="runs" label="Seen" sub="runs" sort={sort} onSort={ss} align="right" /><SortTh k="share" label="Share" sub="of database time" sort={sort} onSort={ss} align="right" />
                <SortTh k="status" label="Status" sort={sort} onSort={ss} />
              </tr></thead>
              <tbody>
                {data.data.items.map((x, i) => (
                  <tr key={`${x.label}|${x.endpoint}`}>
                    <Cell className="text-faint tabular">{(page - 1) * size + i + 1}</Cell>
                    <Cell className="font-mono text-xs">{x.label}</Cell>
                    <Cell className="font-mono text-xs text-muted-foreground">{x.endpoint}</Cell>
                    <Cell right className={levelTone(x.status)}>{fmtMs(x.avg)}</Cell>
                    <Cell right>{fmtMs(x.max)}</Cell>
                    <Cell right>{fmtInt(x.runs)}</Cell>
                    <Cell right>{fmtPct(x.share * 100)}</Cell>
                    <Cell><StatusBadge status={x.status} /></Cell>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pageSize={size} total={data.data.total} onPageChange={setPage} onPageSizeChange={(s) => { setSize(s); setPage(1); }} noun="commands" className="border-t border-border px-4 py-3" />
        </>
      )}
    </Section>
  );
}

function WhoAndHow({ d }: { d: Detail }) {
  const total = d.who.devices.reduce((n, x) => n + x.loads, 0) || 1;
  const btotal = d.who.browsers.reduce((n, x) => n + x.loads, 0) || 1;
  const both = (d.who.full?.loads ?? 0) + (d.who.spa?.loads ?? 0) || 1;
  const bar = (share: number) => <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted"><span className="block h-full rounded-full bg-primary" style={{ width: `${share * 100}%` }} /></span>;
  return (
    <Section title="Who and how" description="The devices and browsers it was opened on, and how it was reached">
      <div className="grid gap-6 px-5 pb-5 text-[0.8125rem] md:grid-cols-3">
        <div>
          <p className="mb-2 text-xs text-faint">Device</p>
          <ul className="grid gap-2">{d.who.devices.map((x) => (
            <li key={x.device} className="flex items-center gap-2"><span className="w-16 capitalize">{x.device}</span>{bar(x.loads / total)}<span className="w-24 text-right tabular text-faint">{Math.round((x.loads / total) * 100)} % · {fmtMs(x.p95)}</span></li>
          ))}</ul>
        </div>
        <div>
          <p className="mb-2 text-xs text-faint">Browser</p>
          <ul className="grid gap-2">{d.who.browsers.map((x) => (
            <li key={x.browser} className="flex items-center gap-2"><span className="w-16">{x.browser}</span>{bar(x.loads / btotal)}<span className="w-10 text-right tabular text-faint">{Math.round((x.loads / btotal) * 100)} %</span></li>
          ))}</ul>
        </div>
        <div>
          <p className="mb-2 text-xs text-faint">How it was reached</p>
          <ul className="grid gap-2">
            {([["Full load", d.who.full, "after a reload or a link"], ["In-app", d.who.spa, "a click inside the app"]] as const).map(([l, x, hint]) => (
              <li key={l} className="flex items-center gap-2" title={hint}><span className="w-16">{l}</span>{bar((x?.loads ?? 0) / both)}<span className="w-24 text-right tabular text-faint">{fmtInt(x?.loads ?? 0)} · {x ? fmtMs(x.p95) : "—"}</span></li>
            ))}
          </ul>
        </div>
      </div>
    </Section>
  );
}
