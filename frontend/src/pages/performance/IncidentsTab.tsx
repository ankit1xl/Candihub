/* featureos:page-performance@1.2.0 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  addEmails, duration, emailOk, fmtInt, fmtMs, INCIDENT_STATUS_LABEL, PERF_KEY, splitEmails, useScope, when,
  type Incident, type IncidentStatus,
} from "@/lib/perf";
import { Button, Dialog, EmptyState, ErrorState, Input, Label, Select, Skeleton, Textarea } from "@/components/ui";
import { Pagination, SearchInput } from "@/components/ListControls";
import { ExportButton } from "@/components/export/ExportDialog";
import { usePerf } from "./data";
import { Cell, Sort, SortTh, StatusBadge } from "./parts";

const STATUS_OPTIONS = [{ value: "all", label: "Every status" }, ...Object.entries(INCIDENT_STATUS_LABEL).map(([value, label]) => ({ value, label }))];
const SEVERITY_OPTIONS = [{ value: "all", label: "Every severity" }, { value: "critical", label: "Critical" }, { value: "slow", label: "Slow" }, { value: "warning", label: "Warning" }];

export default function IncidentsTab() {
  const { scope } = useScope();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("all");
  const [severity, setSeverity] = useState("all");
  const [sort, setSort] = useState<Sort>({ key: "started", dir: "desc" });
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const [open, setOpen] = useState<Incident | null>(null);
  const data = usePerf<{ items: Incident[]; total: number; open: number }>("incidents", null, {
    organization: scope.organization, q, status: status === "all" ? "" : status, severity: severity === "all" ? "" : severity,
    sort: sort.key, dir: sort.dir, limit: size, offset: (page - 1) * size,
  });
  const ss = (s: Sort) => { setSort(s); setPage(1); };
  const filtered = !!q || status !== "all" || severity !== "all";
  return (
    <div className="rounded-[14px] bg-card shadow-card">
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3">
        <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1); }} placeholder="Search incidents" className="w-56 max-sm:w-full" delay={200} />
        <Select value={status} onChange={(v) => { setStatus(v); setPage(1); }} options={STATUS_OPTIONS} aria-label="Status" className="w-40" />
        <Select value={severity} onChange={(v) => { setSeverity(v); setPage(1); }} options={SEVERITY_OPTIONS} aria-label="Severity" className="w-40" />
        {filtered && <Button variant="ghost" size="sm" onClick={() => { setQ(""); setStatus("all"); setSeverity("all"); }}><X /> Clear</Button>}
        <ExportButton className="ml-auto max-sm:ml-0" request={{ source: "perf-incidents",
          params: { organization: scope.organization, q, status: status === "all" ? "" : status, severity: severity === "all" ? "" : severity, sort: sort.key, dir: sort.dir },
          filters: [...(q ? [{ label: "Search", value: q }] : []), ...(status !== "all" ? [{ label: "Status", value: INCIDENT_STATUS_LABEL[status as IncidentStatus] }] : []),
            ...(severity !== "all" ? [{ label: "Severity", value: severity }] : [])] }} />
      </div>
      {data.isError ? <div className="p-4"><ErrorState error={data.error} onRetry={() => data.refetch()} /></div> : !data.data ? <div className="p-4"><Skeleton className="h-64" /></div>
        : !data.data.items.length ? (
          <EmptyState title={filtered ? "No incident matches" : "No incidents"}
            description={filtered ? undefined : "An incident appears when a page stays over its threshold for the configured minutes."} />
        ) : (
          <>
            <div className="relative overflow-x-auto">
              <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
                <thead><tr>
                  <SortTh label="SR" /><SortTh label="Incident" sub="number · title" />
                  <SortTh k="page" label="Page" sub="organization" sort={sort} onSort={ss} defaultDir="asc" />
                  <SortTh k="severity" label="Severity" sort={sort} onSort={ss} />
                  <SortTh k="started" label="Started" sort={sort} onSort={ss} />
                  <SortTh k="duration" label="Duration" sort={sort} onSort={ss} align="right" />
                  <SortTh k="p95" label="P95 / threshold" sub="peak" sort={sort} onSort={ss} align="right" />
                  <SortTh k="affected" label="Affected loads" sub="over the threshold" sort={sort} onSort={ss} align="right" />
                  <SortTh label="Suspected cause" /><SortTh label="Assigned to" />
                  <SortTh k="status" label="Status" sort={sort} onSort={ss} />
                </tr></thead>
                <tbody>
                  {data.data.items.map((i, n) => (
                    <tr key={i.id} data-open="" tabIndex={0} onClick={() => setOpen(i)} onKeyDown={(e) => e.key === "Enter" && setOpen(i)}>
                      <Cell className="text-faint tabular">{(page - 1) * size + n + 1}</Cell>
                      <Cell className="min-w-[11rem]"><p className="font-medium">#{i.id} {i.title}</p></Cell>
                      <Cell className="min-w-[9rem]"><p>{i.page}</p><p className="text-xs text-faint">{i.company ?? "—"}</p></Cell>
                      <Cell><StatusBadge status={i.severity} /></Cell>
                      <Cell className="whitespace-nowrap">{when(i.startedAt)}</Cell>
                      <Cell right className="whitespace-nowrap">{duration(i.duration)}</Cell>
                      <Cell right className="whitespace-nowrap">{fmtMs(i.peak)} <span className="text-faint">/ {fmtMs(i.threshold)}</span></Cell>
                      <Cell right>{fmtInt(i.affected)}</Cell>
                      <Cell className="min-w-[12rem] max-w-[18rem] text-muted-foreground">{i.cause ?? "No single cause found"}</Cell>
                      <Cell className="max-w-[12rem] truncate text-muted-foreground">{i.assignees.length ? i.assignees.join(", ") : "—"}</Cell>
                      <Cell><span className={cn("rounded-md px-1.5 py-0.5 text-xs", i.status === "open" ? "bg-destructive-soft text-destructive" : i.status === "investigating" ? "bg-warning-soft text-warning" : "bg-muted text-muted-foreground")}>{INCIDENT_STATUS_LABEL[i.status]}</span></Cell>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pageSize={size} total={data.data.total} onPageChange={setPage} onPageSizeChange={(s) => { setSize(s); setPage(1); }} noun="incidents" className="border-t border-border px-4 py-3" />
          </>
        )}
      {open && <IncidentWindow incident={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function IncidentWindow({ incident, onClose }: { incident: Incident; onClose: () => void }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<IncidentStatus>(incident.status);
  const [assignees, setAssignees] = useState<string[]>(incident.assignees);
  const [typed, setTyped] = useState("");
  const [notes, setNotes] = useState(incident.notes ?? "");
  const bad = assignees.filter((e) => !emailOk(e));
  const commit = (text: string) => {
    const parts = splitEmails(text);
    if (parts.length) setAssignees((a) => addEmails(a, parts));
    setTyped("");
  };
  const save = useMutation({
    mutationFn: () => api.patch<Incident>(`/page-performance/incidents/${incident.id}`, { status, assignees: addEmails(assignees, splitEmails(typed)), notes }),
    onSuccess: () => {
      toast.success(`Incident #${incident.id} saved`);
      qc.invalidateQueries({ queryKey: PERF_KEY });
      onClose();
    },
  });
  const rows: [string, string][] = [
    ["Page", `${incident.page} (${incident.route})`], ["Organization", incident.company ?? "—"], ["Started", when(incident.startedAt)],
    ["Resolved", incident.resolvedAt ? when(incident.resolvedAt) : "Not yet"], ["Duration", duration(incident.duration)],
    ["Slowest 5 of 100 at its peak", `${fmtMs(incident.peak)} over the ${fmtMs(incident.threshold)} limit`],
    ["Normally opens in", incident.baseline ? fmtMs(incident.baseline) : "Not enough history yet"], ["Opens over the limit", fmtInt(incident.affected)],
    ["Suspected cause", incident.cause ?? "No single cause found"], ["Escalated", incident.escalatedAt ? when(incident.escalatedAt) : "No"],
    ["Last email", incident.lastEmailAt ? when(incident.lastEmailAt) : "None sent"],
  ];
  return (
    <Dialog open onClose={onClose} medium title={`Incident #${incident.id} · ${incident.title}`}
      description="PDF reports are not available on this server; every figure is shown here"
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button loading={save.isPending} disabled={bad.length > 0} onClick={() => save.mutate()}>Save</Button>
      </>}>
      <div className="space-y-4 text-[0.8125rem]">
        <div className="flex items-center gap-2"><StatusBadge status={incident.severity} /><span className="text-muted-foreground">{INCIDENT_STATUS_LABEL[incident.status]}</span></div>
        <dl className="grid gap-x-4 gap-y-1.5 sm:grid-cols-[11rem_minmax(0,1fr)]">
          {rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-faint">{k}</dt><dd>{v}</dd></div>)}
        </dl>
        <div>
          <Label>Status</Label>
          <Select<IncidentStatus> value={status} onChange={setStatus} aria-label="Status"
            options={Object.entries(INCIDENT_STATUS_LABEL).map(([value, label]) => ({ value: value as IncidentStatus, label }))} />
        </div>
        <div>
          <Label htmlFor="perf-assignees" hint="they get this incident's emails">Assigned to</Label>
          <div className="flex min-h-9 flex-wrap items-center gap-1.5 rounded-lg px-2 py-1.5 shadow-[inset_0_0_0_1px_var(--input)]">
            {assignees.map((e) => (
              <span key={e} className={cn("inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs", emailOk(e) ? "bg-muted" : "bg-destructive-soft text-destructive")}>
                {e}<button type="button" aria-label={`Remove ${e}`} onClick={() => setAssignees((a) => a.filter((x) => x !== e))}><X className="h-3 w-3" /></button>
              </span>
            ))}
            <Input id="perf-assignees" className="h-7 min-w-[10rem] flex-1 border-0 px-1 shadow-none focus-visible:ring-0" value={typed} maxLength={2000}
              placeholder={assignees.length ? "" : "name@company.com"} onChange={(e) => (/[\s,;]$/.test(e.target.value) ? commit(e.target.value) : setTyped(e.target.value))}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); commit(typed); } else if (e.key === "Backspace" && !typed && assignees.length) setAssignees((a) => a.slice(0, -1)); }}
              onBlur={() => typed && commit(typed)} onPaste={(e) => { e.preventDefault(); commit(typed + " " + e.clipboardData.getData("text")); }} />
          </div>
          {bad.length > 0 && <p className="mt-1 text-xs text-destructive">Invalid Email ID: {bad[0]}. Fix or remove it to save.</p>}
        </div>
        <div>
          <Label htmlFor="perf-notes" hint={`${notes.length} / 4000`}>Notes</Label>
          <Textarea id="perf-notes" rows={4} maxLength={4000} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="What was found, what was changed" />
        </div>
        {save.isError && <p className="text-destructive">{save.error instanceof ApiError ? save.error.message : "Could not save"}</p>}
      </div>
    </Dialog>
  );
}
