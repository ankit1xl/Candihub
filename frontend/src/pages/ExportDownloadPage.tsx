/* featureos:export-anywhere@1.0.1 */
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Clock, Download, FileX2 } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { formatBytesShort } from "@/lib/export/formats";
import { Card, EmptyState, PageHeader, Skeleton } from "@/components/ui";

interface Artefact {
  id: string;
  filename: string;
  size: number;
  rows: number;
  source: string;
  createdAt: string;
  expiresAt: string;
}

/** Where the bell and the e-mail send a large export: signed in, your own export, for 24 hours. */
export default function ExportDownloadPage() {
  const { id = "" } = useParams();
  const q = useQuery({ queryKey: ["export-artefact", id], queryFn: () => api.get<Artefact>(`/exports/artefacts/${encodeURIComponent(id)}`), retry: false });

  if (q.isError) {
    const gone = q.error instanceof ApiError && q.error.status === 410;
    return (
      <>
        <PageHeader title="Export" />
        <Card>
          <EmptyState icon={gone ? <Clock /> : <FileX2 />} title={gone ? "This export has expired" : "Export not found"}
            description={gone ? "Exports are kept for 24 hours. Export it again from the screen it came from." : "The link may be wrong, or the export belongs to another account."} />
        </Card>
      </>
    );
  }
  if (!q.data) return <Skeleton className="h-48" />;
  const a = q.data;
  const expires = new Date(a.expiresAt);
  return (
    <>
      <PageHeader title="Your export is ready" description="Built in the background. Only your account can download it." />
      <Card className="max-w-xl p-5">
        <p className="break-all text-[0.9375rem] font-medium">{a.filename}</p>
        <p className="mt-1 text-[0.8125rem] text-muted-foreground">
          {formatBytesShort(a.size)} · {a.rows.toLocaleString()} row{a.rows === 1 ? "" : "s"} · available until {expires.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
        </p>
        <a href={`/api/exports/artefacts/${encodeURIComponent(a.id)}/file`} download={a.filename}
          className="mt-4 inline-flex h-9 items-center gap-2 rounded-lg bg-primary px-3.5 text-sm font-medium text-primary-foreground hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <Download className="h-4 w-4" /> Download
        </a>
      </Card>
    </>
  );
}
