/* featureos:global-header@1.0.0 */
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Briefcase, Mail, Search, Upload } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { DocStatus } from "@/lib/types";
import { cn, relativeTime } from "@/lib/utils";
import { useMountedFlag } from "@/lib/motion";
import { Avatar, Button, Card, CardBody, CardHeader, CountUp, EmptyState, ErrorState, PageHeader, Skeleton, Tabs } from "@/components/ui";
import { DocStatusBadge, ScoreDial } from "@/components/domain";
import { BandBadge } from "@/components/ScoringModel";
import { Columns3DChart, type DayPoint } from "@/components/Columns3DChart";
import { KpiCards } from "@/components/KpiCards";

interface Dashboard {
  totals: Record<string, number>;
  recent_uploads: { id: number; filename: string; status: DocStatus; candidate_id: number | null; candidate_name: string | null; source?: "upload" | "email"; created_at: string }[];
  job_matches: { job_id: number; job_title: string; scored: number; strong: number; good: number; partial?: number; weak?: number; top_candidate: string | null; top_score: number | null }[];
  top_skills: { name: string; count: number }[];
  experience_distribution: { bucket: string; count: number }[];
  uploads_by_day: { day: string; count: number }[];
  ai_configured: boolean;
}

interface PeriodCounts { received: number; read: number; pending: number; scored: number; good: number; strong: number }
interface Overview {
  days: number;
  timezone: string;
  current: PeriodCounts;
  previous: PeriodCounts;
  by_day: { day: string; count: number }[];
  strong_candidates: { candidate_id: number; candidate_name: string | null; score: number }[];
  best_matches: {
    candidate_id: number; candidate_name: string | null; current_role: string | null; total_experience_months: number | null;
    job_id: number; job_title: string; score: number; band: string; band_label: string; source: "upload" | "email"; received_at: string;
  }[];
}

const BUCKETS = ["0–2 yrs", "2–5 yrs", "5–10 yrs", "10+ yrs", "Unknown"];
type Range = "7" | "14" | "30";
const TZ = (() => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
})();

function dayKey(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Two consecutive periods of `days` days ending today, oldest first, with empty days filled in. */
function splitDays(rows: { day: string; count: number }[], days: number): { current: DayPoint[]; previous: DayPoint[] } {
  const by = new Map(rows.map((r) => [r.day, r.count]));
  const all: DayPoint[] = [];
  for (let i = days * 2 - 1; i >= 0; i--) {
    const d = new Date();
    d.setHours(12, 0, 0, 0);
    d.setDate(d.getDate() - i);
    const key = dayKey(d);
    all.push({ key, date: d, count: by.get(key) ?? 0 });
  }
  return { previous: all.slice(0, days), current: all.slice(days) };
}

export default function DashboardPage() {
  const navigate = useNavigate();
  const { can } = useAuth();
  const [range, setRange] = useState<Range>("14");
  const days = Number(range);
  const q = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api.get<Dashboard>("/dashboard"),
    refetchInterval: (query) => ((query.state.data?.totals.pending_cvs ?? 0) > 0 ? 4000 : 30000),
  });
  const ov = useQuery({
    queryKey: ["dashboard-overview", days, TZ],
    queryFn: () => api.get<Overview>(`/dashboard/overview?days=${days}&tz=${encodeURIComponent(TZ)}`),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => ((query.state.data?.current.pending ?? 0) > 0 ? 4000 : 30000),
  });

  const d = q.data;
  const t = d?.totals;
  const o = ov.data;
  const series = useMemo(() => (o ? splitDays(o.by_day, o.days) : null), [o]);
  const maxSkill = Math.max(1, ...(d?.top_skills.map((s) => s.count) ?? [1]));
  const expMap = Object.fromEntries((d?.experience_distribution ?? []).map((e) => [e.bucket, e.count]));
  const maxExp = Math.max(1, ...Object.values(expMap));

  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;

  return (
    <>
      <PageHeader
        title="Dashboard"
        description={new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}
        actions={
          <>
            <Tabs value={range} onChange={setRange} items={[{ value: "7", label: "7 days" }, { value: "14", label: "14 days" }, { value: "30", label: "30 days" }]} />
            {can("recruiter") && <Link to="/upload" className="sm:hidden"><Button variant="outline"><Upload /> Upload CVs</Button></Link>}
            <Link to="/jobs"><Button><Search /> View job matches</Button></Link>
          </>
        }
      />

      {d && !d.ai_configured && (
        <div className="rise mb-5 flex items-start gap-3 rounded-xl bg-warning-soft px-4 py-3 text-sm text-warning shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--warning)_22%,transparent)]">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <p>AI is not set up yet. New CVs and job descriptions cannot be read until the super admin adds the OpenAI API key in Settings → AI &amp; processing.</p>
        </div>
      )}

      {/* This period */}
      {ov.isError ? (
        <ErrorState error={ov.error} onRetry={() => ov.refetch()} />
      ) : !o || !t ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-[1.15fr_1fr_1fr_1fr]">{Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-37 rounded-2xl" />)}</div>
      ) : (
        <KpiCards data={{
          days: o.days,
          received: o.current.received, prevReceived: o.previous.received,
          read: o.current.read, scored: o.current.scored, pending: o.current.pending,
          strong: o.current.strong, prevStrong: o.previous.strong, strongPeople: o.strong_candidates ?? [],
          openJobs: t.ready_jobs, candidates: t.candidates,
          jobs: d?.job_matches ?? [],
        }} />
      )}

      {t && t.identity_reviews > 0 && (
        <Link to="/candidates?tab=duplicates" className="rise mt-3 flex items-center gap-3 rounded-xl bg-card px-5 py-3 text-sm shadow-card transition-shadow hover:shadow-raise">
          <span aria-hidden className="h-1.5 w-1.5 shrink-0 rounded-full bg-warning" />
          <span className="min-w-0 flex-1">
            <span className="font-medium">{t.identity_reviews} possible duplicate {t.identity_reviews === 1 ? "candidate needs" : "candidates need"} review</span>
            <span className="text-muted-foreground">. Resolve them in the candidate database</span>
          </span>
          <ArrowRight className="h-4 w-4 shrink-0 text-faint" />
        </Link>
      )}

      {/* Trend and funnel */}
      <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1.85fr)_minmax(0,1fr)]">
        <Card className="rise min-w-0" style={{ ["--i" as string]: 5 }}>
          <CardHeader
            title="CVs received"
            description="Uploads and the HR inbox, per day"
            action={
              <div className="hidden items-center gap-4 text-xs text-faint sm:flex">
                <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-[3px] bg-primary" />This period</span>
                <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-[3px] shadow-[inset_0_0_0_1.5px_var(--faint)]" />Previous period</span>
              </div>
            }
          />
          <div className="px-3 pb-3">
            {!series || !o ? <Skeleton className="h-82.5" /> : <Columns3DChart key={o.days} current={series.current} previous={series.previous} />}
          </div>
        </Card>

        <Card className="rise min-w-0" style={{ ["--i" as string]: 6 }}>
          <CardHeader title="From inbox to shortlist" description={`CVs received in the last ${days} days`} />
          <CardBody>{!o ? <Skeleton className="h-56" /> : <Funnel c={o.current} />}</CardBody>
        </Card>
      </div>

      {/* Best new matches and open jobs */}
      <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-[minmax(0,1.85fr)_minmax(0,1fr)]">
        <Card className="rise min-w-0" style={{ ["--i" as string]: 7 }}>
          <CardHeader title="Best new matches" description="Scored automatically the moment the CV was read"
            action={<Link to="/candidates" className="group inline-flex items-center gap-1 text-[0.8125rem] text-muted-foreground transition-colors hover:text-foreground">All candidates <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" /></Link>} />
          {!o ? (
            <CardBody><Skeleton className="h-48" /></CardBody>
          ) : o.best_matches.length === 0 ? (
            <EmptyState icon={<Briefcase />} title="No scored CVs in this period"
              description={t?.ready_jobs ? "New CVs are scored against every open job as soon as they are read" : "Confirm a job description: every candidate is then scored against it automatically"} />
          ) : (
            <div className="relative overflow-x-auto overflow-y-hidden">
              <table className="tbl w-full border-separate border-spacing-0 text-sm">
                <thead>
                  <tr>
                    {["Candidate", "Best job", "Score", "Received", ""].map((h, i) => (
                      <th key={i} className="h-9 whitespace-nowrap border-b border-border px-3 text-left text-[0.78125rem] font-normal text-faint first:pl-5 last:pr-5">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {o.best_matches.map((m, i) => (
                    <tr key={m.candidate_id} onClick={() => navigate(`/candidates/${m.candidate_id}`)}
                      className="group cursor-pointer transition-colors hover:bg-hover">
                      <td className="border-b border-border py-2.5 pl-5 pr-3">
                        <div className="flex min-w-0 items-center gap-3">
                          <Avatar name={m.candidate_name} />
                          <div className="min-w-0">
                            <p className="[overflow-wrap:anywhere] font-medium">{m.candidate_name || `Candidate #${m.candidate_id}`}</p>
                            <p className="max-w-[15rem] [overflow-wrap:anywhere] text-[0.78125rem] text-faint">{m.current_role || "No role listed"}</p>
                          </div>
                        </div>
                      </td>
                      <td className="border-b border-border px-3 py-2.5">
                        <Link to={`/jobs/${m.job_id}/match`} onClick={(e) => e.stopPropagation()} className="block max-w-[13.75rem] [overflow-wrap:anywhere] text-[0.84375rem] hover:underline">{m.job_title}</Link>
                        <BandBadge band={m.band} label={m.band_label} />
                      </td>
                      <td className="border-b border-border px-3 py-2.5"><ScoreDial score={m.score} size={42} delay={250 + i * 70} /></td>
                      <td className="whitespace-nowrap border-b border-border px-3 py-2.5 text-[0.78125rem]">
                        <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                          {m.source === "email" ? <Mail className="h-3.5 w-3.5" /> : <Upload className="h-3.5 w-3.5" />}
                          {m.source === "email" ? "Inbox" : "Upload"}
                        </span>
                        <p className="text-faint">{relativeTime(m.received_at)}</p>
                      </td>
                      <td className="w-10 border-b border-border py-2.5 pl-1 pr-5">
                        <ArrowRight className="h-4 w-4 -translate-x-1 text-faint opacity-0 transition-[opacity,translate] duration-200 group-hover:translate-x-0 group-hover:opacity-100" />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card className="rise min-w-0" style={{ ["--i" as string]: 8 }}>
          <CardHeader title="Job matches" description="Every candidate is scored automatically"
            action={<Link to="/jobs" className="group inline-flex items-center gap-1 text-[0.8125rem] text-muted-foreground transition-colors hover:text-foreground">All jobs <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" /></Link>} />
          {!d ? (
            <CardBody><Skeleton className="h-40" /></CardBody>
          ) : d.job_matches.length === 0 ? (
            <EmptyState icon={<Briefcase />} title="No open jobs yet" description="Create and confirm a job description: every candidate is then scored against it automatically" />
          ) : (
            <ul className="px-2 pb-2">
              {d.job_matches.map((j, i) => <JobRow key={j.job_id} j={j} index={i} />)}
            </ul>
          )}
        </Card>
      </div>

      {/* Database totals */}
      {t && (
        <div className="rise mt-3 grid grid-cols-2 gap-px overflow-hidden rounded-[14px] bg-border shadow-card md:grid-cols-3 xl:grid-cols-6" style={{ ["--i" as string]: 9 }}>
          {([
            ["Total candidates", t.candidates, null],
            ["Uploaded CVs", t.uploaded_cvs, `${t.duplicate_cvs} duplicate${t.duplicate_cvs === 1 ? "" : "s"}`],
            ["Processed", t.processed_cvs, null],
            ["Pending", t.pending_cvs, null],
            ["Failed", t.failed_cvs, t.failed_cvs ? <Link className="text-primary hover:underline" to="/processing">Review failures</Link> : null],
            ["Active jobs", t.active_jobs, `${t.ready_jobs} open for scoring`],
          ] as const).map(([label, value, hint]) => (
            <div key={label} className="min-w-0 bg-card px-5 py-3.5">
              <p className="[overflow-wrap:anywhere] text-[0.78125rem] text-faint">{label}</p>
              <p className="mt-1 flex min-w-0 items-baseline gap-2">
                <span className="text-xl font-medium"><CountUp value={value} /></span>
                {hint && <span className="[overflow-wrap:anywhere] text-xs text-faint">{hint}</span>}
              </p>
            </div>
          ))}
        </div>
      )}

      <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-3">
        <Card className="rise min-w-0" style={{ ["--i" as string]: 10 }}>
          <CardHeader title="Recent uploads" action={<Link to="/processing" className="text-[0.8125rem] text-muted-foreground transition-colors hover:text-foreground">View all</Link>} />
          {!d ? (
            <CardBody><Skeleton className="h-40" /></CardBody>
          ) : d.recent_uploads.length === 0 ? (
            <EmptyState icon={<Upload />} title="No CVs uploaded yet" action={can("recruiter") && <Link to="/upload"><Button size="sm">Upload CVs</Button></Link>} />
          ) : (
            <ul className="px-2 pb-2">
              {d.recent_uploads.map((u) => (
                <li key={u.id} className="flex items-center justify-between gap-3 rounded-[10px] px-3 py-2.5 transition-colors hover:bg-hover">
                  <div className="flex min-w-0 items-center gap-3">
                    <Avatar name={u.candidate_name || u.filename} size={28} />
                    <div className="min-w-0">
                      <p className="[overflow-wrap:anywhere] text-[0.84375rem] font-medium">
                        {u.candidate_id ? <Link to={`/candidates/${u.candidate_id}`} className="hover:underline">{u.candidate_name || u.filename}</Link> : u.filename}
                      </p>
                      <p className="flex items-center gap-1 [overflow-wrap:anywhere] text-xs text-faint">
                        {u.source === "email" && <Mail className="h-3 w-3 shrink-0" aria-label="Received by e-mail" />}
                        <span className="[overflow-wrap:anywhere]">{u.filename} · {relativeTime(u.created_at)}</span>
                      </p>
                    </div>
                  </div>
                  <DocStatusBadge status={u.status} />
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card className="rise min-w-0" style={{ ["--i" as string]: 11 }}>
          <CardHeader title="Most common skills" description="Across active candidates" />
          <CardBody className="space-y-3">
            {!d ? <Skeleton className="h-40" /> : d.top_skills.length === 0 ? (
              <p className="text-sm text-faint">No skills extracted yet</p>
            ) : (
              d.top_skills.map((s, i) => (
                <div key={s.name} className="grid grid-cols-[minmax(0,7rem)_1fr_2rem] items-center gap-3 text-[0.8125rem]">
                  <span className="[overflow-wrap:anywhere]">{s.name}</span>
                  <div className="h-1.5 overflow-hidden rounded-full bg-muted">
                    <div className={cn("anim-grow-x h-full rounded-full", i === 0 ? "bg-primary" : "bg-foreground/25")}
                      style={{ width: `${(s.count / maxSkill) * 100}%`, ["--i" as string]: i }} />
                  </div>
                  <span className="tabular text-right text-xs text-faint">{s.count}</span>
                </div>
              ))
            )}
          </CardBody>
        </Card>

        <Card className="rise min-w-0" style={{ ["--i" as string]: 12 }}>
          <CardHeader title="Experience distribution" description="Total documented employment, overlaps counted once" />
          <CardBody>
            {!d ? <Skeleton className="h-40" /> : <ExperienceBars expMap={expMap} maxExp={maxExp} />}
          </CardBody>
        </Card>
      </div>
    </>
  );
}

function Funnel({ c }: { c: PeriodCounts }) {
  const mounted = useMountedFlag(250);
  const steps: [string, number][] = [
    ["Received", c.received],
    ["Read and structured", c.read],
    ["Scored against open jobs", c.scored],
    ["Good match or better", c.good],
    ["Strong match", c.strong],
  ];
  const base = Math.max(1, c.received);
  const rate = c.scored ? Math.round((c.good / c.scored) * 100) : null;
  return (
    <div className="flex flex-col gap-3.5">
      {steps.map(([label, value], i) => (
        <div key={label}>
          <div className="mb-1.5 flex items-baseline justify-between gap-3 text-[0.8125rem]">
            <span className="text-muted-foreground">{label}</span>
            <span className="font-medium"><CountUp value={value} delay={200 + i * 80} /></span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-muted">
            <div
              className={cn("h-full w-full origin-left rounded-full transition-transform duration-[900ms] ease-out", i === steps.length - 1 ? "bg-primary" : "bg-foreground/20")}
              style={{ transform: `scaleX(${mounted ? Math.min(1, value / base) : 0})`, transitionDelay: `${i * 80}ms` }}
            />
          </div>
          {i === 2 && rate !== null && <p className="mt-1.5 text-xs text-faint">{rate}% of scored candidates reach a good match</p>}
        </div>
      ))}
    </div>
  );
}

function JobRow({ j, index }: { j: Dashboard["job_matches"][number]; index: number }) {
  const parts: [string, number, string][] = [
    ["strong", j.strong, "bg-primary"],
    ["good", j.good, "bg-primary-mid"],
    ["partial", j.partial ?? 0, "bg-warning/70"],
    ["weak", j.weak ?? 0, "bg-input"],
  ];
  const total = parts.reduce((a, p) => a + p[1], 0);
  return (
    <li>
      <Link to={`/jobs/${j.job_id}/match`} className="group block rounded-[10px] px-3 py-3 transition-colors hover:bg-hover">
        <div className="flex flex-col gap-1 min-[480px]:flex-row min-[480px]:items-start min-[480px]:justify-between min-[480px]:gap-3">
          <div className="min-w-0">
            <p className="[overflow-wrap:anywhere] font-medium">{j.job_title}</p>
            <p className="[overflow-wrap:anywhere] text-[0.78125rem] text-faint">
              {j.top_candidate ? `Top: ${j.top_candidate} (${Math.round(j.top_score ?? 0)})` : "No candidates scored yet"}
            </p>
          </div>
          <span className="tabular whitespace-nowrap text-xs text-faint">
            <span className="font-medium text-primary">{j.strong}</span> strong · <span className="font-medium text-foreground">{j.good}</span> good · {j.scored} scored
          </span>
        </div>
        {total > 0 && (
          <div className="mt-2.5 flex h-1.5 gap-0.5 overflow-hidden rounded-full">
            {parts.filter((p) => p[1] > 0).map(([k, n, cls]) => (
              <span key={k} title={`${n} ${k}`} className={cn("anim-grow-x h-full", cls)} style={{ width: `${(n / total) * 100}%`, ["--i" as string]: index }} />
            ))}
          </div>
        )}
      </Link>
    </li>
  );
}

function ExperienceBars({ expMap, maxExp }: { expMap: Record<string, number>; maxExp: number }) {
  const mounted = useMountedFlag(200);
  const leaders = BUCKETS.filter((b) => (expMap[b] ?? 0) === maxExp && maxExp > 0);
  return (
    <div className="flex h-44 items-end gap-3">
      {BUCKETS.map((b, i) => {
        const n = expMap[b] ?? 0;
        const lead = n > 0 && leaders.length === 1 && leaders[0] === b;
        return (
          <div key={b} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-2">
            <span className={cn("tabular text-xs", lead ? "text-foreground" : "text-faint")}>{n}</span>
            <div className="flex w-full flex-1 items-end">
              <div
                className={cn("w-full origin-bottom rounded-t-[5px] transition-transform duration-[900ms] ease-out", lead ? "bg-primary" : "bg-chart-bar")}
                style={{ height: `${Math.max(2, (n / maxExp) * 100)}%`, transform: `scaleY(${mounted ? 1 : 0})`, transitionDelay: `${i * 60}ms` }}
              />
            </div>
            <span className="whitespace-nowrap text-[0.6875rem] text-faint">{b}</span>
          </div>
        );
      })}
    </div>
  );
}
