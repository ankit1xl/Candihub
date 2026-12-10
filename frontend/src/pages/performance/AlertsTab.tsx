/* featureos:page-performance@1.2.0 */
import { useState } from "react";
import { Info, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { plural, useScope, type Alert } from "@/lib/perf";
import { Button, EmptyState, ErrorState, Select, Skeleton } from "@/components/ui";
import { Pagination, SearchInput } from "@/components/ListControls";
import { ExportButton } from "@/components/export/ExportDialog";
import { usePerf } from "./data";
import { Cell, SortTh } from "./parts";
import { useWindows } from "./windows";

const TYPES = [{ value: "all", label: "Every type" }, { value: "critical", label: "Critical" }, { value: "slow", label: "Slow" },
  { value: "warning", label: "Warning" }, { value: "escalation", label: "Escalation" }, { value: "recovery", label: "Recovery" },
  { value: "test", label: "Test" }, { value: "suppressed", label: "Held back (cooldown)" }];
const DELIVERIES = [{ value: "all", label: "Every delivery" }, { value: "sent", label: "Sent" }, { value: "failed", label: "Failed" },
  { value: "skipped", label: "Skipped" }, { value: "suppressed", label: "Held back" }];
const DELIVERY_TONE: Record<string, string> = {
  sent: "bg-success-soft text-success", failed: "bg-destructive-soft text-destructive", skipped: "bg-warning-soft text-warning", suppressed: "bg-muted text-muted-foreground",
};
const DELIVERY_WORD: Record<string, string> = { sent: "Sent", failed: "Failed", skipped: "Skipped", suppressed: "Held back" };

export default function AlertsTab() {
  const { scope, set } = useScope();
  const w = useWindows();
  const [q, setQ] = useState("");
  const [type, setType] = useState("all");
  const [delivery, setDelivery] = useState("all");
  const [dir, setDir] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const data = usePerf<{ items: Alert[]; total: number }>("alerts", null, {
    organization: scope.organization, q, type: type === "all" ? "" : type, delivery: delivery === "all" ? "" : delivery, dir, limit: size, offset: (page - 1) * size,
  });
  const filtered = !!q || type !== "all" || delivery !== "all";
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-3 rounded-[14px] bg-sunken px-5 py-3.5 text-[0.8125rem] text-muted-foreground">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
        <p>Alerts are emails about the page load time only. One goes out when an incident opens, gets worse, is still open at the escalation time, or recovers.
          A repeat inside the cooldown is held back and listed here, so nothing goes unrecorded.{" "}
          <button type="button" className="text-primary hover:underline" onClick={() => w.emailHelp()}>When is an email sent?</button>{" · "}
          <button type="button" className="text-primary hover:underline" onClick={() => set({ tab: "settings" }, true)}>Recipients</button></p>
      </div>
      <div className="rounded-[14px] bg-card shadow-card">
        <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3">
          <SearchInput value={q} onChange={(v) => { setQ(v); setPage(1); }} placeholder="Search alerts" className="w-56 max-sm:w-full" delay={200} />
          <Select value={type} onChange={(v) => { setType(v); setPage(1); }} options={TYPES} aria-label="Type" className="w-44" />
          <Select value={delivery} onChange={(v) => { setDelivery(v); setPage(1); }} options={DELIVERIES} aria-label="Delivery" className="w-40" />
          {filtered && <Button variant="ghost" size="sm" onClick={() => { setQ(""); setType("all"); setDelivery("all"); }}><X /> Clear</Button>}
          <ExportButton className="ml-auto max-sm:ml-0" request={{ source: "perf-alerts",
            params: { organization: scope.organization, q, type: type === "all" ? "" : type, delivery: delivery === "all" ? "" : delivery, dir },
            filters: [...(q ? [{ label: "Search", value: q }] : []), ...(type !== "all" ? [{ label: "Type", value: type }] : []), ...(delivery !== "all" ? [{ label: "Delivery", value: delivery }] : [])] }} />
        </div>
        {data.isError ? <div className="p-4"><ErrorState error={data.error} onRetry={() => data.refetch()} /></div> : !data.data ? <div className="p-4"><Skeleton className="h-64" /></div>
          : !data.data.items.length ? (
            <EmptyState title={filtered ? "No alert matches" : "No alerts yet"} description={filtered ? undefined : "Alerts appear here when an incident opens, escalates or recovers."} />
          ) : (
            <>
              <div className="relative overflow-x-auto">
                <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
                  <thead><tr>
                    <SortTh label="SR" />
                    <SortTh k="at" label="When" sort={{ key: "at", dir }} onSort={(s) => { setDir(s.dir); setPage(1); }} />
                    <SortTh label="Type" /><SortTh label="Page" sub="organization" /><SortTh label="Incident" /><SortTh label="Recipients" /><SortTh label="Delivery" />
                  </tr></thead>
                  <tbody>
                    {data.data.items.map((a, i) => (
                      <tr key={a.id}>
                        <Cell className="text-faint tabular">{(page - 1) * size + i + 1}</Cell>
                        <Cell className="whitespace-nowrap">{new Date(a.at).toLocaleString()}</Cell>
                        <Cell className="capitalize">{a.kind}</Cell>
                        <Cell className="min-w-[9rem]"><p>{a.page ?? "Test email"}</p><p className="text-xs text-faint">{a.company ?? "—"}</p></Cell>
                        <Cell>{a.incidentId ? <button type="button" className="text-primary hover:underline" onClick={() => set({ tab: "incidents" }, true)}>#{a.incidentId}</button> : "—"}</Cell>
                        <Cell className="max-w-[16rem]"><p className="truncate" title={a.recipients.join(", ")}>{a.recipients.length ? a.recipients.join(", ") : "Nobody"}</p>
                          {a.recipients.length > 1 && <p className="text-xs text-faint">{plural(a.recipients.length, "recipient")}</p>}</Cell>
                        <Cell className="max-w-[16rem]">
                          <span className={cn("rounded-md px-1.5 py-0.5 text-xs", DELIVERY_TONE[a.delivery])}>{DELIVERY_WORD[a.delivery]}</span>
                          {a.error && <p className="mt-1 text-xs text-faint" title={a.error}>{a.error.length > 90 ? `${a.error.slice(0, 90)}…` : a.error}</p>}
                        </Cell>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination page={page} pageSize={size} total={data.data.total} onPageChange={setPage} onPageSizeChange={(s) => { setSize(s); setPage(1); }} noun="alerts" className="border-t border-border px-4 py-3" />
            </>
          )}
      </div>
    </div>
  );
}
