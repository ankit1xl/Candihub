/* featureos:global-header@1.0.0 */
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, CircleDashed, Clock, Copy, Download, HelpCircle, Loader2, XCircle } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { DocStatus, MandatoryStatus } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useCountUp, useMountedFlag } from "@/lib/motion";
import { Badge, Button, Dialog, Skeleton } from "./ui";

const DOC_STATUS: Record<DocStatus, { label: string; tone: "neutral" | "primary" | "success" | "warning" | "danger"; spin?: boolean }> = {
  uploaded: { label: "Uploaded", tone: "neutral" },
  queued: { label: "Queued", tone: "neutral" },
  extracting_text: { label: "Extracting text", tone: "primary", spin: true },
  processing_ai: { label: "Processing with AI", tone: "primary", spin: true },
  generating_embeddings: { label: "Generating embeddings", tone: "primary", spin: true },
  completed: { label: "Completed", tone: "success" },
  duplicate: { label: "Duplicate", tone: "warning" },
  failed: { label: "Failed", tone: "danger" },
  not_cv: { label: "Not a CV", tone: "neutral" },
};

export const PENDING_STATUSES: DocStatus[] = ["uploaded", "queued", "extracting_text", "processing_ai", "generating_embeddings"];

export function DocStatusBadge({ status }: { status: DocStatus }) {
  const s = DOC_STATUS[status] ?? { label: status, tone: "neutral" as const };
  const Icon = s.spin ? Loader2 : status === "completed" ? CheckCircle2 : status === "failed" ? XCircle : status === "duplicate" ? Copy : Clock;
  return (
    <Badge tone={s.tone}>
      <Icon className={cn("h-3 w-3", s.spin && "animate-spin")} aria-hidden />
      {s.label}
    </Badge>
  );
}

const MANDATORY: Record<MandatoryStatus, { label: string; tone: "neutral" | "success" | "warning" | "danger"; icon: typeof CheckCircle2; help: string }> = {
  met: { label: "Mandatory met", tone: "success", icon: CheckCircle2, help: "All mandatory requirements are documented in the CV." },
  requires_verification: { label: "Verify", tone: "warning", icon: HelpCircle, help: "Some mandatory requirements are listed without supporting detail or cannot be determined." },
  missing_evidence: { label: "Missing evidence", tone: "warning", icon: CircleDashed, help: "Some mandatory requirements are not mentioned in the CV. This is not a confirmed mismatch." },
  not_met: { label: "Not met", tone: "danger", icon: AlertTriangle, help: "The CV confirms a mandatory requirement is not met (e.g. documented experience below the minimum)." },
  none: { label: "No mandatory", tone: "neutral", icon: CircleDashed, help: "This job has no mandatory requirements." },
};

export function MandatoryBadge({ status, compact }: { status: MandatoryStatus; compact?: boolean }) {
  const m = MANDATORY[status] ?? MANDATORY.none;
  const Icon = m.icon;
  return (
    <Badge tone={m.tone} title={m.help}>
      <Icon className="h-3 w-3" aria-hidden />
      {!compact && m.label}
    </Badge>
  );
}

export function mandatoryItemLabel(s: MandatoryStatus) {
  return MANDATORY[s]?.label ?? s;
}

/** Score color follows the bands: strong is the accent, good a lighter accent, partial amber, weak faint. */
export function scoreTone(score: number): string {
  if (score >= 80) return "text-primary";
  if (score >= 65) return "text-primary-mid";
  if (score >= 50) return "text-warning";
  return "text-faint";
}

const GAUGE_SWEEP = 0.75; // a 270° gauge, open at the bottom

/**
 * The score instrument: a 270° gauge that draws in when it appears. The solid arc is the documented
 * score; the faint arc runs on to the upper bound (if unknown evidence is confirmed).
 */
export function ScoreDial({ score, upper, size = 52, delay = 0 }: { score: number; upper?: number; size?: number; delay?: number }) {
  const mounted = useMountedFlag(delay);
  const shown = useCountUp(Math.round(score), { delay, duration: 1000 });
  const w = size >= 72 ? 6 : size >= 44 ? 4 : 3.5;
  const cx = size / 2;
  const r = cx - w / 2 - 1;
  const c = 2 * Math.PI * r;
  const arc = c * GAUGE_SWEEP;
  const pct = Math.max(0, Math.min(100, score)) / 100;
  const upPct = upper !== undefined ? Math.max(pct, Math.min(100, upper) / 100) : pct;
  const tone = scoreTone(score);
  const off = (p: number) => (mounted ? arc - arc * p : arc);
  return (
    <div
      className={cn("relative shrink-0", tone)}
      style={{ width: size, height: size }}
      role="img"
      aria-label={`Score ${Math.round(score)} of 100`}
      title={upper !== undefined && upper > score ? `Documented ${score.toFixed(0)} · up to ${upper.toFixed(0)} if unknown evidence is confirmed` : undefined}
    >
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden className="block">
        <g transform={`rotate(135 ${cx} ${cx})`}>
          <circle cx={cx} cy={cx} r={r} strokeWidth={w} strokeDasharray={`${arc} ${c}`} strokeLinecap="round" className="fill-none stroke-muted" />
          {upPct > pct && (
            <circle cx={cx} cy={cx} r={r} strokeWidth={w} strokeDasharray={`${arc} ${c}`} strokeDashoffset={off(upPct)} strokeLinecap="round"
              className="fill-none stroke-current opacity-25 transition-[stroke-dashoffset] duration-[1100ms] ease-out" />
          )}
          <circle cx={cx} cy={cx} r={r} strokeWidth={w} strokeDasharray={`${arc} ${c}`} strokeDashoffset={off(pct)} strokeLinecap="round"
            className={cn("fill-none stroke-current transition-[stroke-dashoffset] duration-[1100ms] ease-out", pct === 0 && "opacity-0")} />
        </g>
      </svg>
      <span className="tabular absolute inset-0 grid place-items-center font-medium leading-none text-foreground" style={{ fontSize: Math.max(11, Math.round(size * 0.3)) }}>
        {shown}
      </span>
    </div>
  );
}

export function CriterionBar({ label, score, upper, applicable, weight }: { label: string; score: number; upper: number; applicable: boolean; weight?: number }) {
  const mounted = useMountedFlag(150);
  if (!applicable) {
    return (
      <div className="flex items-center justify-between text-[0.8125rem] text-faint">
        <span>{label}</span>
        <span>Not applicable</span>
      </div>
    );
  }
  const v = Math.max(0, Math.min(100, score)) / 100;
  const u = Math.max(v, Math.min(100, upper) / 100);
  return (
    <div>
      <div className="mb-1.5 flex items-baseline justify-between gap-3 text-[0.8125rem]">
        <span className="text-foreground">
          {label}
          {weight !== undefined && <span className="tabular ml-2 text-faint">{weight}%</span>}
        </span>
        <span className="tabular font-medium">
          {score.toFixed(0)}
          {upper > score + 0.5 && <span className="font-normal text-faint"> ≤ {upper.toFixed(0)}</span>}
        </span>
      </div>
      <div className="relative h-1.5 overflow-hidden rounded-full bg-muted">
        {u > v && (
          <div className="hatch absolute inset-0 origin-left rounded-full transition-transform duration-[900ms] ease-out" style={{ transform: `scaleX(${mounted ? u : 0})` }} />
        )}
        <div className="absolute inset-0 origin-left rounded-full bg-primary transition-transform duration-[900ms] ease-out" style={{ transform: `scaleX(${mounted ? v : 0})` }} />
      </div>
    </div>
  );
}

export function SkillChip({ name, status }: { name: string; status: "documented" | "self_reported" | "related" | "missing" | "preferred" }) {
  const dot = {
    documented: "bg-success",
    self_reported: "bg-warning",
    related: "bg-faint",
    missing: null,
    preferred: "bg-primary",
  }[status];
  const title = {
    documented: "Evidenced in work or project history",
    self_reported: "Listed without supporting detail, needs checking",
    related: "Related technology only, does not meet the requirement",
    missing: "Not found in the CV",
    preferred: "Preferred skill present",
  }[status];
  return (
    <span title={title} className={cn(
      "inline-flex min-h-5.5 max-w-full items-center gap-1.5 rounded-md px-1.75 py-0.75 text-xs leading-4 transition-colors [overflow-wrap:anywhere]",
      status === "missing" ? "text-faint outline outline-1 -outline-offset-1 outline-dashed outline-input" : "text-foreground shadow-[inset_0_0_0_1px_var(--input)]",
    )}>
      {dot && <span aria-hidden className={cn("h-1.5 w-1.5 shrink-0 rounded-full", dot)} />}
      {name}
    </span>
  );
}

/* ---------------------------------------------------------------- Document preview */
export function DocumentPreview({ documentId, open, onClose, initialPage = 1, highlight }: {
  documentId: number | null;
  open: boolean;
  onClose: () => void;
  initialPage?: number;
  highlight?: string;
}) {
  const [page, setPage] = useState(initialPage);
  const [view, setView] = useState<"page" | "text">(highlight ? "text" : "page");
  // The original file is for recruiters and developers (the server refuses everyone else, the read-only view too).
  const canDownload = useAuth().can("recruiter");
  useEffect(() => {
    if (open) {
      setPage(initialPage);
      setView(highlight ? "text" : "page");
    }
  }, [open, initialPage, highlight]);
  const q = useQuery({
    queryKey: ["doc-text", documentId],
    queryFn: () => api.get<{ pages: string[]; page_count: number | null; is_pdf: boolean; filename: string }>(`/documents/${documentId}/text`),
    enabled: open && documentId !== null,
  });
  const pages = q.data?.pages ?? [];
  const total = q.data?.page_count ?? pages.length ?? 1;
  const showImage = q.data?.is_pdf && view === "page";
  const text = pages[page - 1] ?? "";

  const renderText = () => {
    if (!highlight) return text;
    const idx = text.toLowerCase().indexOf(highlight.toLowerCase().slice(0, 60));
    if (idx < 0) return text;
    const len = Math.min(highlight.length, text.length - idx);
    return (
      <>
        {text.slice(0, idx)}
        <mark className="evidence-mark bg-transparent">{text.slice(idx, idx + len)}</mark>
        {text.slice(idx + len)}
      </>
    );
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      wide
      title={q.data?.filename ?? "Document"}
      description={total ? `Page ${page} of ${total}` : undefined}
      footer={
        <div className="flex w-full flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-1">
            {q.data?.is_pdf && (
              <>
                <Button variant={view === "page" ? "secondary" : "ghost"} size="sm" onClick={() => setView("page")}>Original</Button>
                <Button variant={view === "text" ? "secondary" : "ghost"} size="sm" onClick={() => setView("text")}>Extracted text</Button>
              </>
            )}
            {documentId && canDownload && (
              <a href={`/api/documents/${documentId}/file`} className="inline-flex h-8 items-center gap-2 rounded-lg px-3 text-xs font-medium transition-colors hover:bg-hover">
                <Download className="h-3.5 w-3.5" /> Download
              </a>
            )}
          </div>
          <div className="ml-auto flex items-center gap-1">
            <Button variant="outline" size="icon" disabled={page <= 1} onClick={() => setPage((p) => p - 1)} aria-label="Previous page">
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <Button variant="outline" size="icon" disabled={page >= total} onClick={() => setPage((p) => p + 1)} aria-label="Next page">
              <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        </div>
      }
    >
      {q.isLoading ? (
        <Skeleton className="h-[60vh] w-full" />
      ) : showImage ? (
        <img src={`/api/documents/${documentId}/pages/${page}`} alt={`Page ${page}`} className="anim-fade mx-auto max-h-[70vh] rounded-lg bg-white shadow-card" />
      ) : (
        <pre className="max-h-[65vh] overflow-auto whitespace-pre-wrap rounded-xl bg-sunken p-5 font-sans text-sm leading-6 shadow-[inset_0_0_0_1px_var(--border)]">{renderText()}</pre>
      )}
    </Dialog>
  );
}
