/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Briefcase, FileUp, Plus, Search } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { listQuery, useListState } from "@/lib/listState";
import type { Job, JobStatus, Paged } from "@/lib/types";
import { cn, formatMonths, relativeTime } from "@/lib/utils";
import { Badge, Button, Card, Dialog, EmptyState, ErrorState, Input, Label, PageHeader, Select, Skeleton, Table, Tabs, Td, Textarea, Th } from "@/components/ui";
import { FilterBar, NoMatches, Pagination, SearchInput } from "@/components/ListControls";
import { describeFilters, ExportButton, exportParams } from "@/components/export/ExportDialog";

/** Jobs per status for a status filter option ("ready", "draft,processing", "" = all but archived, "all"). */
function statusCount(counts: Record<string, number> | undefined, value: string): number | undefined {
  if (!counts) return undefined;
  const sum = (keys: string[]) => keys.reduce((n, k) => n + (counts[k] ?? 0), 0);
  if (value === "all") return sum(Object.keys(counts));
  if (value === "") return sum(Object.keys(counts).filter((k) => k !== "archived"));
  return sum(value.split(","));
}

export const JOB_STATUS: Record<JobStatus, { label: string; tone: "neutral" | "primary" | "success" | "warning" | "danger" }> = {
  draft: { label: "Draft", tone: "neutral" },
  processing: { label: "Extracting requirements", tone: "primary" },
  review: { label: "Needs review", tone: "warning" },
  embedding: { label: "Preparing search", tone: "primary" },
  ready: { label: "Ready", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  archived: { label: "Archived", tone: "neutral" },
};

const STATUS_FILTER_OPTIONS = [
  { value: "", label: "All open jobs", description: "Everything except archived" },
  { value: "ready", label: JOB_STATUS.ready.label },
  { value: "review", label: JOB_STATUS.review.label },
  { value: "draft,processing,embedding", label: "In progress", description: "Draft, extracting or embedding" },
  { value: "failed", label: JOB_STATUS.failed.label },
  { value: "archived", label: JOB_STATUS.archived.label },
  { value: "all", label: "All jobs", description: "Including archived" },
];
const ALL_STATUSES = "draft,processing,review,embedding,ready,failed,archived";
const SORT_OPTIONS = [
  { value: "recent", label: "Newest first" },
  { value: "updated", label: "Recently updated" },
  { value: "title", label: "Title A–Z" },
];

export default function JobsPage() {
  const { can } = useAuth();
  const [open, setOpen] = useState(false);
  const list = useListState({ filters: { q: "", status: "", sort: "recent" } });
  const { q: search, status, sort } = list.filters;
  const filtered = Boolean(search || status);
  const qs = listQuery(list, { q: search, sort, status: status === "all" ? ALL_STATUSES : status });
  const q = useQuery({
    queryKey: ["jobs", qs],
    queryFn: () => api.get<Paged<Job> & { status_counts: Record<string, number> }>(`/jobs?${qs}`),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => (query.state.data?.items.some((j) => j.status === "processing" || j.status === "embedding") ? 2000 : false),
  });
  const clear = () => list.setFilters({ q: "", status: "" });

  return (
    <>
      <PageHeader
        title="Job descriptions"
        description="Each JD is processed once. Every candidate is then scored against it from stored CV data, with no AI calls."
        actions={
          <>
            {can("recruiter") && <Button onClick={() => setOpen(true)}><Plus className="h-4 w-4" /> New job</Button>}
          </>
        }
      />
      <Card data-list>
        <FilterBar isFiltered={filtered} onClear={clear} className="border-b border-border">
          <SearchInput className="min-w-55 flex-1" value={search} onChange={(v) => list.setFilter("q", v)} placeholder="Search title, department or location" label="Search jobs" />
          <Select className="w-44" value={status} onChange={(v) => list.setFilter("status", v)} aria-label="Status"
            options={STATUS_FILTER_OPTIONS.map((o) => ({ ...o, meta: statusCount(q.data?.status_counts, o.value) }))} />
          <Select className="w-44" value={sort} onChange={(v) => list.setFilter("sort", v)} options={SORT_OPTIONS} aria-label="Sort" />
          <ExportButton className="ml-auto" request={{ source: "jobs", params: exportParams(qs),
            filters: describeFilters([["Search", search], ["Status", status, STATUS_FILTER_OPTIONS]]) }} />
        </FilterBar>
        {q.isError ? (
          <div className="p-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
        ) : q.isLoading ? (
          <div className="space-y-2 p-4">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-12" />)}</div>
        ) : !q.data?.items.length ? (
          filtered ? <NoMatches noun="jobs" onClear={clear} /> : <EmptyState icon={<Briefcase className="h-5 w-5" />} title="No job descriptions yet" description="Paste or upload a job description. AI extracts the requirements for you to review."
            action={can("recruiter") && <Button onClick={() => setOpen(true)}><Plus className="h-4 w-4" /> New job</Button>} />
        ) : (
          <>
          <Table className={cn("transition-opacity duration-150", q.isPlaceholderData && "opacity-60")}>
            <thead>
              <tr><Th>Job</Th><Th>Status</Th><Th>Requirements</Th><Th>Min. experience</Th><Th>Shortlisted</Th><Th>Last search</Th><Th /></tr>
            </thead>
            <tbody>
              {q.data.items.map((j) => {
                const rc = j.requirement_counts ?? {};
                return (
                  <tr key={j.id} className="transition-colors hover:bg-hover">
                    <Td>
                      <Link to={`/jobs/${j.id}`} className="font-medium hover:underline">{j.title}</Link>
                      <p className="text-xs text-muted-foreground">{[j.department, j.location].filter(Boolean).join(" · ") || `Created ${relativeTime(j.created_at)}`}</p>
                    </Td>
                    <Td><Badge tone={JOB_STATUS[j.status].tone}>{JOB_STATUS[j.status].label}</Badge></Td>
                    <Td className="text-xs text-muted-foreground">
                      {(rc.required_skill ?? 0)} required groups · {(rc.preferred_skill ?? 0)} preferred · {(rc.responsibility ?? 0)} duties
                    </Td>
                    <Td className="tabular">{j.min_experience_months ? formatMonths(j.min_experience_months) : "Not specified"}</Td>
                    <Td className="tabular">{j.shortlisted ?? 0}</Td>
                    <Td className="text-xs text-muted-foreground">{j.last_search_at ? relativeTime(j.last_search_at) : "Never"}</Td>
                    <Td className="text-right">
                      {j.status === "ready" ? (
                        <Link to={`/jobs/${j.id}/match`}><Button size="sm"><Search className="h-3.5 w-3.5" /> Scores</Button></Link>
                      ) : (
                        <Link to={`/jobs/${j.id}`}><Button size="sm" variant="outline">{j.status === "review" ? "Review" : "Open"}</Button></Link>
                      )}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
          <Pagination noun="jobs" page={list.page} pageSize={list.pageSize} total={q.data.total} onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
          </>
        )}
      </Card>
      <NewJobDialog open={open} onClose={() => setOpen(false)} />
    </>
  );
}

function NewJobDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const nav = useNavigate();
  const qc = useQueryClient();
  const [mode, setMode] = useState<"paste" | "upload" | "manual">("paste");
  const [title, setTitle] = useState("");
  const [department, setDepartment] = useState("");
  const [location, setLocation] = useState("");
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const create = useMutation({
    mutationFn: async () => {
      if (mode === "upload") {
        if (!file) throw new Error("Choose a PDF or DOCX file");
        const form = new FormData();
        form.append("file", file);
        if (title) form.append("title", title);
        if (department) form.append("department", department);
        if (location) form.append("location", location);
        return api.form<Job>("/jobs/upload", form);
      }
      return api.post<Job>("/jobs", { title: title || null, department: department || null, location: location || null, text: mode === "paste" ? text : null, manual: mode === "manual" });
    },
    onSuccess: (job) => {
      qc.invalidateQueries({ queryKey: ["jobs"] });
      onClose();
      nav(`/jobs/${job.id}`);
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not create job"),
  });

  return (
    <Dialog open={open} onClose={onClose} title="New job description" description="AI extracts the requirements; you review and confirm them before scoring"
      footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button loading={create.isPending} onClick={() => create.mutate()}>{mode === "manual" ? "Create and add requirements" : "Extract requirements"}</Button></>}>
      <div className="space-y-4">
        <Tabs value={mode} onChange={setMode} items={[{ value: "paste", label: "Paste text" }, { value: "upload", label: "Upload file" }, { value: "manual", label: "Enter manually" }]} />
        <div className="grid gap-3 sm:grid-cols-3">
          <div className="sm:col-span-3"><Label htmlFor="jt" hint={mode !== "manual" ? "(optional, detected from the JD)" : undefined}>Job title</Label><Input id="jt" value={title} onChange={(e) => setTitle(e.target.value)} /></div>
          <div className="sm:col-span-2"><Label htmlFor="jd">Department</Label><Input id="jd" value={department} onChange={(e) => setDepartment(e.target.value)} /></div>
          <div><Label htmlFor="jl">Location</Label><Input id="jl" value={location} onChange={(e) => setLocation(e.target.value)} /></div>
        </div>
        {mode === "paste" && (
          <div>
            <Label htmlFor="jtext">Job description</Label>
            <Textarea id="jtext" rows={12} value={text} onChange={(e) => setText(e.target.value)} placeholder="Paste the full job description, including required skills, preferred skills and responsibilities." />
          </div>
        )}
        {mode === "upload" && (
          <button type="button" onClick={() => fileRef.current?.click()} className="flex w-full flex-col items-center rounded-xl border border-dashed border-input px-4 py-8 text-sm transition-colors hover:border-primary/60 hover:bg-muted/40">
            <FileUp className="h-6 w-6 text-muted-foreground" />
            <span className="mt-2">{file ? file.name : "Choose a PDF or DOCX job description"}</span>
            <input ref={fileRef} type="file" accept=".pdf,.docx" className="hidden" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </button>
        )}
        {mode === "manual" && <p className="text-sm text-muted-foreground">You will add skills, responsibilities and experience requirements on the next screen. No AI extraction is used.</p>}
      </div>
    </Dialog>
  );
}
