/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { useCallback, useRef, useState, type DragEvent } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CloudUpload, Eye, FileText, RotateCcw, X } from "lucide-react";
import { api, uploadWithProgress } from "@/lib/api";
import type { DocStatus, DocumentItem, Paged, UploadResult } from "@/lib/types";
import { listQuery, useListState } from "@/lib/listState";
import { cn, formatBytes, relativeTime } from "@/lib/utils";
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, PageHeader, Progress, Select, Skeleton, Table, Td, Th } from "@/components/ui";
import { FilterBar, NoMatches, Pagination, SearchInput } from "@/components/ListControls";
import { DocStatusBadge, DocumentPreview, PENDING_STATUSES } from "@/components/domain";
import { describeFilters, ExportButton, exportParams } from "@/components/export/ExportDialog";

const ACCEPT = ".pdf,.docx,.png,.jpg,.jpeg";

const STATUS_OPTIONS = [
  { value: "", label: "All statuses" },
  { value: PENDING_STATUSES.join(","), label: "In progress" },
  { value: "completed", label: "Completed" },
  { value: "failed", label: "Failed" },
  { value: "duplicate", label: "Duplicate" },
  { value: "not_cv", label: "Not a CV" },
];
const SOURCE_OPTIONS = [
  { value: "", label: "All sources" },
  { value: "upload", label: "Uploaded" },
  { value: "email", label: "From e-mail" },
];
type DocList = Paged<DocumentItem> & { status_counts: Record<string, number>; filtered_counts: Record<string, number> };

export default function UploadPage() {
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [batches, setBatches] = useState<string[]>([]);
  const [rejected, setRejected] = useState<UploadResult[]>([]);
  const [preview, setPreview] = useState<number | null>(null);

  const addFiles = useCallback((list: FileList | null) => {
    if (!list) return;
    const next = Array.from(list).filter((f) => /\.(pdf|docx|png|jpe?g)$/i.test(f.name));
    if (next.length < list.length) toast.warning("Some files were skipped: only PDF, DOCX, PNG and JPG are supported.");
    setFiles((prev) => {
      const seen = new Set(prev.map((f) => f.name + f.size));
      return [...prev, ...next.filter((f) => !seen.has(f.name + f.size))];
    });
  }, []);

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    addFiles(e.dataTransfer.files);
  };

  const upload = useMutation({
    mutationFn: async () => {
      const form = new FormData();
      files.forEach((f) => form.append("files", f));
      setProgress(0);
      return uploadWithProgress<{ batch_id: string; results: UploadResult[]; counts: Record<string, number> }>("/documents/upload", form, setProgress);
    },
    onSuccess: (res) => {
      setFiles([]);
      setProgress(null);
      setBatches((b) => [res.batch_id, ...b]);
      setRejected((r) => [...res.results.filter((x) => x.status === "rejected"), ...r]);
      const { queued = 0, duplicate = 0, rejected: rej = 0 } = res.counts;
      toast.success(`${queued} queued for processing${duplicate ? `, ${duplicate} duplicate` : ""}${rej ? `, ${rej} rejected` : ""}.`, {
        description: "Processing continues in the background, so you can leave this page.",
      });
      qc.invalidateQueries({ queryKey: ["documents"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (e) => {
      setProgress(null);
      toast.error(e instanceof Error ? e.message : "Upload failed");
    },
  });

  const list = useListState({ filters: { q: "", status: "", source: "" } });
  const { q: search, status, source } = list.filters;
  const qs = listQuery(list, { q: search, status, source });
  const docs = useQuery({
    queryKey: ["documents", "recent", qs],
    queryFn: () => api.get<DocList>(`/documents?${qs}`),
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.items.some((d) => PENDING_STATUSES.includes(d.status)) ? 2000 : 15000),
  });
  // Progress of this session's uploads, counted on the server (a batch can be larger than one page).
  const batchQs = new URLSearchParams({ batch_ids: batches.join(","), limit: "1" }).toString();
  const batch = useQuery({
    queryKey: ["documents", "batches", batchQs],
    queryFn: () => api.get<DocList>(`/documents?${batchQs}`),
    enabled: batches.length > 0,
    refetchInterval: (q) => (Object.entries(q.state.data?.filtered_counts ?? {}).some(([s, n]) => n > 0 && PENDING_STATUSES.includes(s as DocStatus)) ? 2000 : false),
  });

  const retry = useMutation({
    mutationFn: (id: number) => api.post(`/documents/${id}/retry`),
    onSuccess: () => {
      toast.success("Queued for another attempt");
      qc.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Retry failed"),
  });

  const items = docs.data?.items ?? [];
  const batchCounts = batch.data?.filtered_counts ?? {};
  const batchTotal = Object.values(batchCounts).reduce((a, b) => a + b, 0);
  const batchDone = batchTotal - Object.entries(batchCounts).reduce((n, [s, c]) => n + (PENDING_STATUSES.includes(s as DocStatus) ? c : 0), 0);
  const totalSize = files.reduce((s, f) => s + f.size, 0);

  return (
    <>
      <PageHeader title="Upload CVs" description="PDF, DOCX and scanned resumes. Each CV is processed once and stored for every future search." />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => inputRef.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && inputRef.current?.click()}
          className={cn(
            "flex min-h-55 cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed bg-card px-6 text-center transition-colors",
            dragging ? "border-primary bg-primary-soft" : "border-input hover:border-primary/60 hover:bg-muted/40",
          )}
        >
          <CloudUpload className="h-8 w-8 text-muted-foreground" />
          <p className="mt-3 text-sm font-medium">Drag and drop CVs here, or click to browse</p>
          <p className="mt-1 text-xs text-muted-foreground">Upload one file or hundreds at once. Scanned documents are read with OCR.</p>
          <input ref={inputRef} type="file" multiple accept={ACCEPT} className="hidden" onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
        </div>

        <Card className="flex flex-col">
          <CardHeader title="Selected files" description={files.length ? `${files.length} files · ${formatBytes(totalSize)}` : "Nothing selected"} />
          <ul className="max-h-56 flex-1 divide-y divide-border overflow-y-auto">
            {files.map((f, i) => (
              <li key={f.name + f.size} className="flex items-center gap-2 px-4 py-2 text-sm">
                <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{f.name}</span>
                <span className="text-xs text-muted-foreground">{formatBytes(f.size)}</span>
                <button className="text-muted-foreground hover:text-foreground" onClick={() => setFiles((p) => p.filter((_, j) => j !== i))} aria-label={`Remove ${f.name}`}>
                  <X className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
          </ul>
          <div className="space-y-3 border-t border-border p-4">
            {progress !== null && (
              <div>
                <div className="mb-1 flex justify-between text-xs text-muted-foreground"><span>Uploading</span><span>{progress}%</span></div>
                <Progress value={progress} />
              </div>
            )}
            <div className="flex gap-2">
              <Button variant="outline" className="flex-1" disabled={!files.length || upload.isPending} onClick={() => setFiles([])}>Clear</Button>
              <Button className="flex-1" disabled={!files.length} loading={upload.isPending} onClick={() => upload.mutate()}>
                Upload {files.length ? files.length : ""}
              </Button>
            </div>
          </div>
        </Card>
      </div>

      {batches.length > 0 && batchTotal > 0 && (
        <Card className="mt-6 p-4">
          <div className="mb-2 flex items-center justify-between text-sm">
            <span className="font-medium">This session: <span className="tabular">{batchDone} of {batchTotal}</span> finished</span>
            <span className="text-xs text-muted-foreground">Processing runs on the server, so closing the browser will not stop it.</span>
          </div>
          <Progress value={(batchDone / batchTotal) * 100} tone={batchDone === batchTotal ? "success" : "primary"} />
        </Card>
      )}

      {rejected.length > 0 && (
        <Card className="mt-6">
          <CardHeader title="Rejected files" action={<Button variant="ghost" size="sm" onClick={() => setRejected([])}>Dismiss</Button>} />
          <ul className="divide-y divide-border">
            {rejected.map((r, i) => (
              <li key={i} className="flex items-center justify-between gap-3 px-5 py-2.5 text-sm">
                <span className="[overflow-wrap:anywhere]">{r.filename}</span>
                <span className="text-xs text-destructive">{r.message}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card className="mt-6" data-list>
        <CardHeader
          title="Recent documents"
          description="Statuses update automatically"
          action={<Link to="/processing" className="text-xs text-primary hover:underline">Processing center</Link>}
        />
        <FilterBar isFiltered={list.isFiltered} onClear={list.clear} className="pt-0">
          <SearchInput className="min-w-50 flex-1" value={search} onChange={(v) => list.setFilter("q", v)} placeholder="Search file or candidate" label="Search documents" />
          <Select className="w-40" value={status} onChange={(v) => list.setFilter("status", v)} options={STATUS_OPTIONS} aria-label="Status" />
          <Select className="w-40" value={source} onChange={(v) => list.setFilter("source", v)} options={SOURCE_OPTIONS} aria-label="Source" />
          <ExportButton className="ml-auto" request={{ source: "documents", params: exportParams(qs),
            filters: describeFilters([["Search", search], ["Status", status, STATUS_OPTIONS], ["Source", source, SOURCE_OPTIONS]]) }} />
        </FilterBar>
        {docs.isError ? (
          <div className="px-5 pb-5"><ErrorState error={docs.error} onRetry={() => docs.refetch()} /></div>
        ) : docs.isLoading ? (
          <div className="space-y-2 px-5 pb-5">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-12" />)}</div>
        ) : items.length === 0 ? (
          list.isFiltered ? <NoMatches noun="documents" onClear={list.clear} />
            : <EmptyState icon={<FileText className="h-5 w-5" />} title="No documents yet" description="Uploaded CVs appear here with their processing status" />
        ) : (
          <>
          <Table className={cn("transition-opacity duration-150", docs.isPlaceholderData && "opacity-60")}>
            <thead>
              <tr><Th>File</Th><Th>Candidate</Th><Th>Status</Th><Th>Uploaded</Th><Th className="text-right">Actions</Th></tr>
            </thead>
            <tbody>
              {items.map((d) => (
                <tr key={d.id} className="transition-colors hover:bg-hover">
                  <Td>
                    <div className="flex items-center gap-2">
                      <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                      <div className="min-w-0">
                        <p className="max-w-[17.5rem] [overflow-wrap:anywhere] font-medium">{d.filename}</p>
                        <p className="text-xs text-muted-foreground">
                          {formatBytes(d.file_size)}{d.page_count ? ` · ${d.page_count} page${d.page_count === 1 ? "" : "s"}` : ""}{d.used_ocr ? " · OCR" : ""}
                        </p>
                      </div>
                    </div>
                  </Td>
                  <Td className="min-w-40">
                    {d.candidate_id ? <Link className="hover:underline" to={`/candidates/${d.candidate_id}`}>{d.candidate_name || `Candidate #${d.candidate_id}`}</Link> : <span className="text-muted-foreground">No candidate yet</span>}
                    {d.version_number && d.version_number > 1 && <Badge className="ml-2" tone="primary">v{d.version_number}</Badge>}
                  </Td>
                  <Td>
                    <div className="space-y-1">
                      <DocStatusBadge status={d.status} />
                      {d.error_message && <p className={cn("max-w-xs text-xs", d.status === "failed" ? "text-destructive" : "text-muted-foreground")}>{d.error_message}</p>}
                      {d.security_flags.length > 0 && <p className="text-xs text-warning">Flags: {d.security_flags.join(", ")}</p>}
                    </div>
                  </Td>
                  <Td className="whitespace-nowrap text-xs text-muted-foreground">{relativeTime(d.created_at)}</Td>
                  <Td className="text-right">
                    <div className="flex justify-end gap-1">
                      {d.status !== "duplicate" && (
                        <Button variant="ghost" size="sm" onClick={() => setPreview(d.id)}><Eye className="h-3.5 w-3.5" /> Preview</Button>
                      )}
                      {d.status === "failed" && (
                        <Button variant="outline" size="sm" loading={retry.isPending && retry.variables === d.id} onClick={() => retry.mutate(d.id)}>
                          <RotateCcw className="h-3.5 w-3.5" /> Retry
                        </Button>
                      )}
                    </div>
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pagination noun="documents" page={list.page} pageSize={list.pageSize} total={docs.data?.total} onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
          </>
        )}
      </Card>
      <DocumentPreview documentId={preview} open={preview !== null} onClose={() => setPreview(null)} />
    </>
  );
}
