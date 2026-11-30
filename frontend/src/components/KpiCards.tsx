/* featureos:global-header@1.0.0 */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowDown, ArrowUp, Briefcase, Gauge, Inbox, Star } from "lucide-react";
import { cn } from "@/lib/utils";
import { useMountedFlag } from "@/lib/motion";
import { Avatar, CountUp } from "./ui";

export interface KpiJob {
  job_id: number;
  job_title: string;
  strong: number;
  good: number;
  partial?: number;
  weak?: number;
}

export interface KpiData {
  days: number;
  received: number;
  prevReceived: number;
  read: number;
  scored: number;
  pending: number;
  strong: number;
  prevStrong: number;
  strongPeople: { candidate_id: number; candidate_name: string | null }[];
  openJobs: number;
  candidates: number;
  jobs: KpiJob[];
}

/** Change against the previous period, as a small pill. */
function Delta({ cur, prev, percent, onInk }: { cur: number; prev: number; percent?: boolean; onInk?: boolean }) {
  let label: ReactNode;
  let tone: "up" | "down" | "flat";
  if (cur === prev) {
    label = "No change";
    tone = "flat";
  } else if (prev === 0) {
    label = "New";
    tone = "up";
  } else {
    const d = cur - prev;
    tone = d > 0 ? "up" : "down";
    const v = percent ? `${Math.abs(Math.round((d / prev) * 100))}%` : `${Math.abs(d)}`;
    label = <>{d > 0 ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />}{v}</>;
  }
  return (
    <span
      title={`vs the previous period: ${prev}`}
      className={cn(
        "ml-auto inline-flex h-5.5 shrink-0 items-center gap-0.5 rounded-[7px] px-1.75 text-xs font-medium",
        onInk
          ? tone === "up" ? "bg-white/12 text-[color-mix(in_oklab,var(--acc)_32%,white)]" : "bg-white/10 text-white/70"
          : tone === "up" ? "bg-success-soft text-success" : "bg-sunken text-faint",
      )}
    >
      {label}
    </span>
  );
}

function CardTop({ icon, label, children, onInk }: { icon: ReactNode; label: string; children?: ReactNode; onInk?: boolean }) {
  return (
    <div className={cn("flex items-center gap-2 text-[0.8125rem]", onInk ? "text-white/75" : "text-muted-foreground")}>
      <span className={cn(
        "grid h-6.5 w-6.5 shrink-0 place-items-center rounded-lg [&_svg]:h-3.5 [&_svg]:w-3.5",
        onInk ? "bg-white/10 text-white shadow-[inset_0_0_0_1px_rgb(255_255_255/0.14)]" : "bg-sunken text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]",
      )}>
        {icon}
      </span>
      <span className="min-w-0 leading-[1.125rem] [overflow-wrap:anywhere]">{label}</span>
      {children}
    </div>
  );
}

/**
 * Makes the whole card a link without nesting links: an invisible link covers the card, and the card's own
 * small links (avatars, job bars) sit above it and keep working.
 */
function CardLink({ to, label }: { to: string; label: string }) {
  return <Link to={to} aria-label={label} className="kpi-link" />;
}

const Big = ({ value, delay }: { value: number; delay: number }) => (
  <p className="text-[2.25rem] font-medium leading-10 tracking-[-0.035em] sm:text-[2.5rem]">
    <CountUp value={value} delay={delay} />
  </p>
);

/** CVs received: a deep ink card holding a small stack of CVs, one sheet per CV up to three. */
function ReceivedCard({ d }: { d: KpiData }) {
  const sheets = Math.min(3, Math.max(1, d.received));
  return (
    <div className="kpi-card kpi-lead rise" style={{ ["--i" as string]: 1 }}>
      <CardLink to="/candidates" label={`CVs received: ${d.received} in the last ${d.days} days. Open the candidate list, newest first`} />
      <CardTop onInk icon={<Inbox />} label="CVs received">
        <Delta onInk cur={d.received} prev={d.prevReceived} percent />
      </CardTop>
      <div className="mt-auto flex items-end justify-between gap-3">
        <div className="min-w-0">
          <Big value={d.received} delay={60} />
          <p className="mt-1.5 text-[0.78125rem] leading-4 text-white/70">
            {d.prevReceived ? <><span className="font-medium text-white">{d.prevReceived}</span> in the previous {d.days} days</> : `None in the previous ${d.days} days`}
          </p>
        </div>
        <div aria-hidden className={cn("cv-stack", d.received === 0 && "opacity-40")}>
          {Array.from({ length: sheets }).map((_, i) => (
            <div key={i} className="cv-sheet">
              <span className="cv-photo" />
              <i className="w-[70%] bg-[color-mix(in_oklab,var(--acc)_45%,white)]" /><i /><i className="w-[85%]" /><i className="w-[60%]" /><i />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

const TICKS = 28;

/** Scored: a ring of ticks that light up for the share of read CVs scored against open jobs. */
function ScoredCard({ d }: { d: KpiData }) {
  const mounted = useMountedFlag(250);
  const base = Math.max(d.read, d.scored);
  const pct = base ? Math.min(100, Math.round((d.scored / base) * 100)) : 0;
  const on = Math.round((pct / 100) * TICKS);
  const R = 30, cx = 35;
  return (
    <div className="kpi-card rise" style={{ ["--i" as string]: 2 }}>
      <CardLink to={d.openJobs ? "/jobs?status=ready" : "/jobs"}
        label={`${d.scored} CVs scored against open jobs. Open the ${d.openJobs ? "open jobs and their scores" : "jobs list"}`} />
      <CardTop icon={<Gauge />} label="Scored against open jobs" />
      <div className="mt-auto flex items-end justify-between gap-3">
        <div className="min-w-0">
          <Big value={d.scored} delay={120} />
          <p className="mt-1.5 text-[0.78125rem] leading-4 text-faint">
            {d.openJobs === 0 ? "No open jobs to score against"
              : d.pending ? <><span className="font-medium text-foreground">{d.pending}</span> still being read</>
              : <>of <span className="font-medium text-foreground">{d.read}</span> CVs read</>}
          </p>
        </div>
        <div className="relative h-17.5 w-17.5 shrink-0" role="img" aria-label={`${pct}% of read CVs scored`}>
          <svg width={70} height={70} aria-hidden>
            {Array.from({ length: TICKS }).map((_, i) => {
              const a = ((-90 + (i / TICKS) * 360) * Math.PI) / 180;
              return (
                <line key={i}
                  x1={cx + (R - 6) * Math.cos(a)} y1={cx + (R - 6) * Math.sin(a)} x2={cx + R * Math.cos(a)} y2={cx + R * Math.sin(a)}
                  strokeWidth={3} strokeLinecap="round"
                  className={cn("transition-[stroke] duration-300", mounted && i < on ? "stroke-primary" : "stroke-muted")}
                  style={{ transitionDelay: `${i * 28}ms` }}
                />
              );
            })}
          </svg>
          <span className="tabular absolute inset-0 grid place-items-center text-[0.84375rem] font-medium">{pct}%</span>
        </div>
      </div>
    </div>
  );
}

/** Strong matches: the people themselves. */
function StrongCard({ d }: { d: KpiData }) {
  const people = d.strongPeople.slice(0, 3);
  const more = Math.max(0, d.strong - people.length);
  const names = d.strongPeople.slice(0, 2).map((p) => (p.candidate_name || "Candidate").split(" ")[0]);
  const others = Math.max(0, d.strong - names.length);
  let caption: ReactNode;
  if (d.strong === 0) caption = "Nobody scores 80+ yet";
  else if (names.length === 0) caption = `${d.strong} candidate${d.strong === 1 ? "" : "s"} score 80+`;
  else caption = <>{names.join(", ")}{others ? ` and ${others} more` : ""} score 80+</>;
  const strongJobs = d.jobs.filter((j) => j.strong > 0);
  const to = strongJobs.length === 1 ? `/jobs/${strongJobs[0]!.job_id}/match?min=80` : d.openJobs ? "/jobs?status=ready" : "/jobs";
  return (
    <div className="kpi-card rise" style={{ ["--i" as string]: 3 }}>
      <CardLink to={to} label={`${d.strong} strong matches, scoring 80 or more. ${strongJobs.length === 1
        ? `Open the strong matches for ${strongJobs[0]!.job_title}` : "Open the open jobs to see each job's strong matches"}`} />
      <CardTop icon={<Star />} label="Strong matches">
        <Delta cur={d.strong} prev={d.prevStrong} />
      </CardTop>
      <div className="mt-auto flex items-end justify-between gap-3">
        <div className="min-w-0">
          <Big value={d.strong} delay={180} />
          <p className="mt-1.5 text-[0.78125rem] leading-4 text-faint [overflow-wrap:anywhere]">{caption}</p>
        </div>
        {people.length > 0 && (
          <div className="kpi-above mb-1 flex shrink-0 items-center">
            {people.map((p, i) => (
              <Link key={p.candidate_id} to={`/candidates/${p.candidate_id}`} title={p.candidate_name ?? undefined}
                className="kpi-face relative inline-flex rounded-full ring-[2.5px] ring-card transition-transform hover:z-10 hover:-translate-y-0.5 focus-visible:outline-none focus-visible:ring-primary"
                style={{ marginLeft: i ? -8 : 0, animationDelay: `${300 + i * 80}ms` }}>
                <Avatar name={p.candidate_name} size={30} />
              </Link>
            ))}
            {more > 0 && (
              <span className="kpi-face tabular grid h-7.5 min-w-7.5 place-items-center rounded-full bg-sunken px-1.5 text-[0.6875rem] text-muted-foreground ring-[2.5px] ring-card"
                style={{ marginLeft: -8, animationDelay: `${300 + people.length * 80}ms` }}>+{more}</span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/** Open jobs: where each job's candidates land across the bands. */
function JobsCard({ d }: { d: KpiData }) {
  const jobs = d.jobs.slice(0, 3);
  const extra = d.jobs.length - jobs.length;
  return (
    <div className="kpi-card rise" style={{ ["--i" as string]: 4 }}>
      <CardLink to={d.openJobs ? "/jobs?status=ready" : "/jobs"} label={`${d.openJobs} open jobs. Open the ${d.openJobs ? "open jobs" : "jobs list"}`} />
      <CardTop icon={<Briefcase />} label="Open jobs" />
      <div className="mt-auto flex items-end justify-between gap-3">
        <div className="shrink-0">
          <Big value={d.openJobs} delay={240} />
          <p className="mt-1.5 text-[0.78125rem] leading-4 text-faint">
            {d.openJobs ? <><span className="font-medium text-foreground">{d.candidates}</span> candidates each</> : "Confirm a job to start"}
          </p>
        </div>
        {jobs.length > 0 && (
          <div className="kpi-above flex min-w-0 max-w-[10.625rem] flex-1 flex-col gap-1.5">
            {jobs.map((j, k) => {
              const parts: [number, string][] = [[j.strong, "bg-primary"], [j.good, "bg-primary-mid"], [j.partial ?? 0, "bg-warning/70"], [j.weak ?? 0, "bg-muted"]];
              const total = parts.reduce((a, p) => a + p[0], 0);
              return (
                <Link key={j.job_id} to={`/jobs/${j.job_id}/match`} className="group block min-w-0" title={`${j.job_title}: ${j.strong} strong, ${j.good} good, ${j.partial ?? 0} partial, ${j.weak ?? 0} weak`}>
                  <span className="block [overflow-wrap:anywhere] text-[0.6875rem] leading-[0.875rem] text-faint transition-colors group-hover:text-foreground">{j.job_title}</span>
                  <span className="mt-0.75 flex h-1.25 gap-0.5 overflow-hidden rounded-full bg-muted">
                    {total > 0 && parts.filter((p) => p[0] > 0).map(([n, cls], i) => (
                      <span key={i} className={cn("anim-grow-x h-full", cls)} style={{ width: `${(n / total) * 100}%`, ["--i" as string]: k }} />
                    ))}
                  </span>
                </Link>
              );
            })}
            {extra > 0 && (
              <Link to="/jobs?status=ready" className="text-[0.6875rem] leading-[0.875rem] text-faint transition-colors hover:text-foreground">+{extra} more</Link>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export function KpiCards({ data }: { data: KpiData }) {
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-[1.15fr_1fr_1fr_1fr]">
      <ReceivedCard d={data} />
      <ScoredCard d={data} />
      <StrongCard d={data} />
      <JobsCard d={data} />
    </div>
  );
}
