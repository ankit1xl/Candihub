/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { Link } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Activity, RotateCcw } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { DocStatus } from "@/lib/types";
import { cn, relativeTime } from "@/lib/utils";
import { listQuery, useListState } from "@/lib/listState";
import { Badge, Button, Card, EmptyState, ErrorState, PageHeader, Select, Skeleton, StatCard, StatGroup, Table, Tabs, Td, Th } from "@/components/ui";
import { FilterBar, NoMatches, Pagination, SearchInput } from "@/components/ListControls";
import { DocStatusBadge } from "@/components/domain";
import { describeFilters, ExportButton, exportParams } from "@/components/export/ExportDialog";

interface Job {
  id: number;
  job_type: "cv_process" | "jd_extract" | "jd_embed" | "cv_reembed" | "cv_score" | "job_score";
  status: "queued" | "running" | "completed" | "failed";
  document_id: number | null;
  document_status: DocStatus | null;
  job_description_id: number | null;
  label: string | null;
  attempts: number;
  max_attempts: number;
  run_after: string;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

const TYPE_LABEL: Record<Job["job_type"], string> = {
  cv_process: "CV processing", jd_extract: "JD extraction", jd_embed: "JD embeddings", cv_reembed: "CV re-embedding",
  cv_score: "Scoring CV against open jobs", job_score: "Scoring all candidates for job",
};
const STATUS_TONE = { queued: "neutral", running: "primary", completed: "success", failed: "danger" } as const;

type TabKey = "active" | "failed" | "completed" | "all";
const TAB_STATUS: Record<TabKey, string> = { active: "queued,running", failed: "failed", completed: "completed", all: "" };
const TAB_OPTIONS = [
  { value: "active", label: "Pending & active" }, { value: "failed", label: "Failed" }, { value: "completed", label: "Completed" }, { value: "all", label: "All" },
];
const TYPE_OPTIONS = [
  { value: "", label: "All job types" },
  { value: "cv_process", label: TYPE_LABEL.cv_process },
  { value: "cv_score,job_score", label: "Scoring", description: "CVs against open jobs, and jobs against all candidates" },
  { value: "jd_extract", label: TYPE_LABEL.jd_extract },
  { value: "jd_embed", label: TYPE_LABEL.jd_embed },
  { value: "cv_reembed", label: TYPE_LABEL.cv_reembed },
];

export default function ProcessingPage() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const list = useListState({ filters: { tab: "active", q: "", type: "" } });
  const { q: search, type } = list.filters;
  const tab: TabKey = list.filters.tab in TAB_STATUS ? (list.filters.tab as TabKey) : "active";
  const qs = listQuery(list, { status: TAB_STATUS[tab], job_type: type, q: search });
  const q = useQuery({
    queryKey: ["processing", qs],
    queryFn: () => api.get<{ counts: Record<string, number>; items: Job[]; total: number }>(`/processing?${qs}`),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => ((query.state.data?.counts.queued ?? 0) + (query.state.data?.counts.running ?? 0) > 0 ? 2000 : 10000),
  });
  const filtered = Boolean(search || type);
  const clear = () => list.setFilters({ q: "", type: "" });
  const retry = useMutation({
    mutationFn: (id: number) => api.post(`/processing/${id}/retry`),
    onSuccess: () => { toast.success("Queued again"); qc.invalidateQueries({ queryKey: ["processing"] }); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Retry failed"),
  });
  const counts = q.data?.counts ?? {};

  return (
    <>
      <PageHeader title="Processing center" description="Background jobs for CV and job description processing. Failed jobs are retried automatically with back-off before being marked failed." />
      <StatGroup className="mb-6 grid-cols-2 md:grid-cols-4">
        <StatCard label="Queued" value={counts.queued ?? 0} />
        <StatCard label="Running" value={counts.running ?? 0} />
        <StatCard label="Completed" value={counts.completed ?? 0} />
        <StatCard label="Failed" value={counts.failed ?? 0} />
      </StatGroup>
      <Card data-list>
        <FilterBar isFiltered={filtered} onClear={clear} className="border-b border-border">
          <Tabs value={tab} onChange={(v) => list.setFilter("tab", v)} items={[{ value: "active", label: "Pending & active" }, { value: "failed", label: "Failed" }, { value: "completed", label: "Completed" }, { value: "all", label: "All" }]} />
          <SearchInput className="min-w-50 flex-1" value={search} onChange={(v) => list.setFilter("q", v)} placeholder="Search file, job or error" label="Search processing jobs" />
          <Select size="sm" className="w-48" value={type} onChange={(v) => list.setFilter("type", v)} options={TYPE_OPTIONS} aria-label="Job type" />
          <ExportButton className="ml-auto" request={{ source: "processing", params: exportParams(qs),
            filters: describeFilters([["Showing", tab, TAB_OPTIONS], ["Search", search], ["Job type", type, TYPE_OPTIONS]]) }} />
        </FilterBar>
        {q.isError ? <div className="p-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div> : q.isLoading ? <div className="p-4"><Skeleton className="h-40" /></div> : !q.data?.items.length ? (
          filtered ? <NoMatches noun="jobs" onClear={clear} />
            : <EmptyState icon={<Activity className="h-5 w-5" />} title={tab === "active" ? "Nothing in the queue" : "No jobs"} description={tab === "active" ? "All uploaded documents have been processed" : undefined} />
        ) : (
          <>
          <Table className={cn("transition-opacity duration-150", q.isPlaceholderData && "opacity-60")}>
            <thead><tr><Th>Item</Th><Th>Type</Th><Th>Status</Th><Th>Attempts</Th><Th>Updated</Th><Th /></tr></thead>
            <tbody>
              {q.data.items.map((j) => (
                <tr key={j.id} className="transition-colors hover:bg-hover">
                  <Td>
                    {j.job_description_id ? (
                      <Link to={`/jobs/${j.job_description_id}`} className="font-medium hover:underline">{j.label || `Job #${j.job_description_id}`}</Link>
                    ) : <span className="font-medium">{j.label || `Document #${j.document_id}`}</span>}
                    {j.last_error && <p className={j.status === "failed" ? "mt-0.5 max-w-lg text-xs text-destructive" : "mt-0.5 max-w-lg text-xs text-muted-foreground"}>{j.last_error}</p>}
                  </Td>
                  <Td className="text-xs">{TYPE_LABEL[j.job_type]}</Td>
                  <Td>
                    <div className="flex flex-col gap-1">
                      <Badge tone={STATUS_TONE[j.status]}>{j.status}</Badge>
                      {j.document_status && j.status === "running" && <DocStatusBadge status={j.document_status} />}
                      {j.status === "queued" && new Date(j.run_after) > new Date() && <span className="text-xs text-muted-foreground">retry at {new Date(j.run_after).toLocaleTimeString()}</span>}
                    </div>
                  </Td>
                  <Td className="tabular text-xs">{j.attempts} / {j.max_attempts}</Td>
                  <Td className="whitespace-nowrap text-xs text-muted-foreground">{relativeTime(j.updated_at)}</Td>
                  <Td className="text-right">
                    {j.status === "failed" && can("recruiter") && (
                      <Button variant="outline" size="sm" loading={retry.isPending && retry.variables === j.id} onClick={() => retry.mutate(j.id)}><RotateCcw className="h-3.5 w-3.5" /> Retry</Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pagination noun="jobs" page={list.page} pageSize={list.pageSize} total={q.data.total} onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
          </>
        )}
      </Card>
    </>
  );
}
