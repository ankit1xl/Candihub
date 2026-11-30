/* featureos:global-header@1.0.0 */
import type { ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Columns3 } from "lucide-react";
import { api } from "@/lib/api";
import type { MatchResultItem, MatchRun } from "@/lib/types";
import { cn, formatMonths } from "@/lib/utils";
import { Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui";
import { CriterionBar, MandatoryBadge, ScoreDial } from "@/components/domain";
import { BandBadge, CRITERIA, GROUP_LEGEND, GroupChip } from "@/components/ScoringModel";

interface Spec {
  required_groups: { id: number; name: string }[];
  preferred_groups: { id: number; name: string }[];
  responsibilities: { id: number; text: string }[];
}

interface CompareData {
  run: MatchRun;
  job: { id: number; title: string } | null;
  job_spec: Spec;
  candidates: MatchResultItem[];
}

export default function ComparePage() {
  const [params] = useSearchParams();
  const job = params.get("job");  // automatic scores of a job
  const run = params.get("run");  // a saved search (older links)
  const ids = params.get("ids");
  const q = useQuery({
    queryKey: ["compare", job, run, ids],
    queryFn: () => api.get<CompareData>(job ? `/jobs/${job}/scores/compare?ids=${ids}` : `/match-runs/${run}/compare?ids=${ids}`),
    enabled: (!!job || !!run) && !!ids,
  });

  if ((!job && !run) || !ids) return <Card><EmptyState icon={<Columns3 className="h-5 w-5" />} title="Select candidates to compare" description="In the matching workspace, tick two to four candidates and choose Compare" /></Card>;
  if (q.isError) return <ErrorState error={q.error} />;
  if (!q.data) return <Skeleton className="h-96" />;
  const { candidates: cs, job_spec: spec } = q.data;
  // The label column stays on screen while the candidates scroll sideways; it is narrower on phones.
  const cols = { gridTemplateColumns: `var(--cmp-label) repeat(${cs.length}, minmax(var(--cmp-col), 1fr))` };
  const labelCell = "sticky left-0 z-[1] bg-[color-mix(in_oklab,var(--muted)_40%,var(--card))] shadow-[1px_0_0_var(--border)]";

  const Row = ({ label, render }: { label: string; render: (c: MatchResultItem) => ReactNode }) => (
    <div className="grid border-b border-border" style={cols}>
      <div className={cn(labelCell, "px-3 py-3 text-xs font-medium text-muted-foreground [overflow-wrap:break-word] sm:px-4")}>{label}</div>
      {cs.map((c) => <div key={c.candidate_id} className="px-4 py-3 text-sm">{render(c)}</div>)}
    </div>
  );

  const groupRow = (kind: "required_groups" | "preferred_groups", g: { id: number; name: string }) => (
    <Row key={`${kind}-${g.id}`} label={g.name} render={(c) => {
      const r = c[kind].find((x) => x.id === g.id);
      return r ? (
        <div className="flex items-center gap-2">
          <GroupChip name={`${r.credit}%`} status={r.status} matched={r.matched_items} credit={r.credit} />
          <span className="[overflow-wrap:anywhere] text-xs text-muted-foreground">{r.matched_items.join(", ") || (r.status === "semantic" ? "similar work" : "")}</span>
        </div>
      ) : null;
    }} />
  );

  return (
    <>
      {q.data.job && <Link to={job ? `/jobs/${q.data.job.id}/match` : `/jobs/${q.data.job.id}/match?run=${run}`} className="group mb-3 inline-flex items-center gap-1 text-[0.8125rem] text-faint transition-colors hover:text-foreground"><ArrowLeft className="h-3.5 w-3.5 transition-transform group-hover:-translate-x-0.5" /> Back to results</Link>}
      <PageHeader title="Candidate comparison" description={q.data.job?.title} />
      <Card className="relative overflow-x-auto overflow-y-hidden [--cmp-col:12rem] [--cmp-label:7.5rem] sm:[--cmp-col:13.75rem] sm:[--cmp-label:13.75rem]">
        <div className="min-w-fit">
          <div className="grid border-b border-border" style={cols}>
            <div className="sticky left-0 z-[1] bg-card shadow-[1px_0_0_var(--border)]" />
            {cs.map((c) => (
              <div key={c.candidate_id} className="flex items-center gap-3 px-4 py-4">
                <ScoreDial score={c.documented_match_score} upper={c.score_upper_bound} size={56} delay={150} />
                <div className="min-w-0">
                  <Link to={`/candidates/${c.candidate_id}`} className="block [overflow-wrap:anywhere] font-medium hover:underline">{c.candidate_name || `Candidate #${c.candidate_id}`}</Link>
                  <p className="[overflow-wrap:anywhere] text-xs text-muted-foreground">{c.current_role || "No role listed"}</p>
                  <div className="mt-1 flex items-center gap-1"><span className="text-xs text-muted-foreground">#{c.rank}</span><BandBadge band={c.band} label={c.band_label} /></div>
                </div>
              </div>
            ))}
          </div>
          <Row label="Mandatory requirements" render={(c) => <MandatoryBadge status={c.mandatory_requirement_status} />} />
          <Row label="Relevant experience" render={(c) => <span className="tabular">{formatMonths(c.relevant_experience_months)} <span className="text-xs text-muted-foreground">of {formatMonths(c.total_experience_months)} total</span></span>} />
          {CRITERIA.map((cr) => (
            <Row key={cr.key} label={cr.label} render={(c) => {
              const x = c.criteria[cr.key];
              return x ? <CriterionBar label="" score={x.score} upper={x.upper} applicable={x.applicable} weight={x.weight} /> : null;
            }} />
          ))}
          {spec.required_groups.length > 0 && <div className="border-b border-border bg-sunken px-4 py-2 text-xs font-medium text-muted-foreground"><span className="sticky left-4">Required skill groups</span></div>}
          {spec.required_groups.map((g) => groupRow("required_groups", g))}
          {spec.preferred_groups.length > 0 && <div className="border-b border-border bg-sunken px-4 py-2 text-xs font-medium text-muted-foreground"><span className="sticky left-4">Preferred skill groups</span></div>}
          {spec.preferred_groups.map((g) => groupRow("preferred_groups", g))}
          {spec.responsibilities.length > 0 && <div className="border-b border-border bg-sunken px-4 py-2 text-xs font-medium text-muted-foreground"><span className="sticky left-4">Responsibilities</span></div>}
          {spec.responsibilities.map((resp) => (
            <Row key={resp.id} label={resp.text} render={(c) => {
              const ev = c.supporting_evidence.find((e) => e.kind === "responsibility" && e.requirement === resp.text);
              return ev ? (
                <div>
                  <span className="text-xs font-medium tabular">{Math.round(ev.normalized_score ?? 0)}/100</span>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground"><span className="evidence-mark">{ev.cv_text}</span></p>
                </div>
              ) : <span className="text-xs text-muted-foreground">No closely matching work</span>;
            }} />
          ))}
          <Row label="Qualifications" render={(c) => (
            <ul className="space-y-0.5 text-xs">{(c.education ?? []).map((e, i) => <li key={i}>{[e.degree, e.field_of_study].filter(Boolean).join(", ")}{e.institution ? `, ${e.institution}` : ""}</li>)}
              {!c.education?.length && <li className="text-muted-foreground">None listed</li>}</ul>
          )} />
          <Row label="Certifications" render={(c) => <span className="text-xs">{c.certifications?.join(", ") || <span className="text-muted-foreground">None listed</span>}</span>} />
          <Row label="Notes" render={(c) => <ul className="space-y-1 text-xs text-muted-foreground">{c.summary.map((s, i) => <li key={i}>{s}</li>)}</ul>} />
        </div>
        <p className="px-4 py-3 text-xs text-muted-foreground">{GROUP_LEGEND}</p>
      </Card>
    </>
  );
}
