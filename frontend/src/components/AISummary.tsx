/* featureos:global-header@1.0.0 */
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Loader2, ScanText } from "lucide-react";
import { api } from "@/lib/api";
import type { AISummaryState, CandidateJobScoreItem } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button, Dialog, ErrorState, Skeleton } from "./ui";
import { ScoreDial, SkillChip } from "./domain";
import { BandBadge } from "./ScoringModel";

/**
 * The AI summary of one candidate: the header button and the pop-up it opens.
 *
 * A saved summary opens instantly (no AI call). The button writes one when there is none or when the profile
 * changed since it was written. Writing needs the recruiter role; everyone can read a saved summary.
 */
export function useAISummary(candidateId: string | undefined, canWrite: boolean) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);

  const state = useQuery({
    queryKey: ["ai-summary", candidateId],
    queryFn: () => api.get<AISummaryState>(`/candidates/${candidateId}/ai-summary`),
    enabled: !!candidateId,
  });
  const write = useMutation({
    mutationFn: () => api.post<AISummaryState>(`/candidates/${candidateId}/ai-summary`),
    onSuccess: (data) => qc.setQueryData(["ai-summary", candidateId], data),
  });

  // Moving to another candidate closes the pop-up and forgets the previous result.
  useEffect(() => {
    setOpen(false);
    write.reset();
  }, [candidateId]); // only when the candidate changes

  const s = state.data;
  const needsWriting = !s || ((!s.summary || s.stale) && s.available);

  const activate = () => {
    setOpen(true);
    if (canWrite && needsWriting && !write.isPending) write.mutate();
  };
  // Stable, so the dialog does not re-run its open/close effect (focus, scroll lock) on every render.
  const close = useCallback(() => setOpen(false), []);

  return {
    state, write, open, activate, close,
    label: canWrite && s?.summary && s.stale ? "Update AI summary" : "AI summary",
    // Draw attention only when there is something to do: a summary to write (recruiters) or one to read (everyone else).
    attract: canWrite ? !!s && needsWriting : !!s?.summary,
  };
}

export function AISummaryButton({ ai }: { ai: ReturnType<typeof useAISummary> }) {
  const writing = ai.write.isPending;
  return (
    <Button onClick={ai.activate} disabled={writing} aria-haspopup="dialog" aria-busy={writing}
      data-attract={ai.attract && !writing} data-writing={writing}
      title="Summary of this profile, written by AI"
      className="ai-btn disabled:opacity-90">
      <span aria-hidden className="inline-grid">
        <ScanText className="h-4 w-4" />
        <span className="ai-scan-line" />
      </span>
      <span>{writing ? "Writing summary" : ai.label}</span>
    </Button>
  );
}

export function AISummaryDialog({ ai, canWrite, scores, name }: {
  ai: ReturnType<typeof useAISummary>;
  canWrite: boolean;
  scores?: CandidateJobScoreItem[];
  name: string;
}) {
  const { state, write } = ai;
  const s = state.data;
  const summary = s?.summary;
  const writing = write.isPending;

  return (
    <Dialog open={ai.open} onClose={ai.close} wide
      title={<span className="inline-flex items-center gap-2"><ScanText className="h-4.5 w-4.5 text-muted-foreground" /> AI summary · {name}</span>}
      description="Written by AI from the stored profile. Check important details against the CV">
      <div className="space-y-5" aria-busy={writing}>
      {write.isError && (
        <ErrorState error={write.error} onRetry={() => write.mutate()} />
      )}
      {state.isError && !summary && <ErrorState error={state.error} onRetry={() => state.refetch()} />}

      {writing && !summary ? (
        <div aria-live="polite" className="space-y-4">
          <p className="inline-flex items-center gap-2 text-[0.8125rem] text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Reading the profile and writing the summary</p>
          <Skeleton className="h-5 w-2/3" />
          <Skeleton className="h-16" />
          <div className="grid gap-4 md:grid-cols-2"><Skeleton className="h-28" /><Skeleton className="h-28" /></div>
        </div>
      ) : summary ? (
        <>
          {writing ? (
            <p aria-live="polite" className="inline-flex items-center gap-2 text-[0.8125rem] text-muted-foreground"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Updating the summary for the changed profile</p>
          ) : s?.stale && (
            <p className="flex items-start gap-2 rounded-lg bg-warning-soft px-3 py-2 text-[0.8125rem] text-warning">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              {canWrite
                ? (s.available ? "The profile changed since this summary was written" : `The profile changed since this summary was written. ${s.reason ?? ""}`)
                : "The profile changed since this summary was written. A recruiter can update it"}
            </p>
          )}
          <div className={cn("space-y-5 transition-opacity duration-200", writing && "opacity-50")}>
            <div>
              <p className="text-[0.9375rem] font-medium leading-6">{summary.headline}</p>
              <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">{summary.overview}</p>
            </div>

            <div className="grid gap-5 md:grid-cols-2">
              {summary.strengths.length > 0 && (
                <Section title="Strengths">
                  <ul className="space-y-2.5">
                    {summary.strengths.map((x, i) => (
                      <li key={i} className="text-sm leading-5">
                        <span className="font-medium">{x.title}</span>
                        <span className="block text-muted-foreground">{x.detail}</span>
                      </li>
                    ))}
                  </ul>
                </Section>
              )}
              {summary.experience_highlights.length > 0 && (
                <Section title="Experience highlights">
                  <Bullets items={summary.experience_highlights} />
                </Section>
              )}
            </div>

            {summary.core_skills.length > 0 && (
              <Section title="Core skills" hint="Green: described in work or projects · amber: listed only">
                <div className="flex flex-wrap gap-1.5">
                  {summary.core_skills.map((k) => <SkillChip key={k.name} name={k.name} status={k.evidence === "documented" ? "documented" : "self_reported"} />)}
                </div>
              </Section>
            )}

            <div className="grid gap-5 md:grid-cols-2">
              {summary.to_verify.length > 0 && (
                <Section title="Things to verify">
                  <Bullets items={summary.to_verify} />
                </Section>
              )}
              {summary.interview_questions.length > 0 && (
                <Section title="Suggested interview questions">
                  <ol className="space-y-2">
                    {summary.interview_questions.map((q, i) => (
                      <li key={i} className="flex gap-2.5 text-sm leading-5">
                        <span className="tabular w-4 shrink-0 text-right text-faint">{i + 1}</span><span>{q}</span>
                      </li>
                    ))}
                  </ol>
                </Section>
              )}
            </div>

            {scores && scores.length > 0 && (
              <Section title="Best job matches" hint="From the automatic scores, not written by AI">
                <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {scores.slice(0, 3).map((m) => (
                    <li key={m.job_id}>
                      <Link to={`/jobs/${m.job_id}/match`} className="group flex items-center gap-3 rounded-lg p-2 transition-colors hover:bg-hover">
                        <ScoreDial score={m.score} upper={m.upper} size={38} />
                        <span className="min-w-0">
                          <span className="block truncate text-sm group-hover:underline">{m.job_title}</span>
                          <BandBadge band={m.band} label={m.band_label} />
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </Section>
            )}
          </div>
        </>
      ) : state.isLoading ? (
        <Skeleton className="h-24" />
      ) : s && !s.available ? (
        <p className="text-sm text-muted-foreground">{s.reason}</p>
      ) : !canWrite && s ? (
        <p className="text-sm text-muted-foreground">No AI summary yet. A recruiter can create one with the AI summary button</p>
      ) : null}
      </div>
    </Dialog>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section>
      <h4 className="mb-2 text-[0.8125rem] font-medium">
        {title}
        {hint && <span className="ml-2 font-normal text-faint">{hint}</span>}
      </h4>
      {children}
    </section>
  );
}

function Bullets({ items }: { items: string[] }) {
  return (
    <ul className="space-y-2">
      {items.map((t, i) => (
        <li key={i} className="flex gap-2.5 text-sm leading-5">
          <span aria-hidden className="mt-1.75 h-1 w-1 shrink-0 rounded-full bg-faint" /><span>{t}</span>
        </li>
      ))}
    </ul>
  );
}
