/* featureos:global-header@1.0.0 */
import { useQuery } from "@tanstack/react-query";
import { Lock } from "lucide-react";
import { api } from "@/lib/api";
import type { CriterionKey, GroupStatus, ScoringModel } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Card, CardBody, CardHeader, Skeleton } from "./ui";

export const CRITERIA: { key: CriterionKey; label: string; short: string; help: string }[] = [
  { key: "required_skills", label: "Required skills", short: "Skills", help: "Coverage of the JD's required skill groups (core groups count double)" },
  { key: "responsibilities", label: "Responsibilities", short: "Duties", help: "How closely the CV's work matches the JD's duties" },
  { key: "experience", label: "Relevant experience", short: "Exp.", help: "Months in relevant roles vs. the minimum required" },
  { key: "preferred_skills", label: "Preferred skills", short: "Pref.", help: "Coverage of nice-to-have skill groups" },
  { key: "education", label: "Education", short: "Edu.", help: "Degree / certification alignment" },
];

export function useScoringModel() {
  return useQuery({ queryKey: ["scoring-model"], queryFn: () => api.get<ScoringModel>("/scoring-model"), staleTime: Infinity });
}

export function ScoringModelCard({ compact }: { compact?: boolean }) {
  const q = useScoringModel();
  return (
    <Card>
      <CardHeader
        title="How scores are calculated"
        description="One fixed, calibrated model for every job. It cannot be edited"
        action={<Lock className="h-4 w-4 text-muted-foreground" aria-label="Fixed" />}
      />
      <CardBody className="space-y-3">
        {!q.data ? (
          <Skeleton className="h-32" />
        ) : (
          <>
            {CRITERIA.map((c) => (
              <div key={c.key} title={c.help}>
                <div className="mb-2 flex justify-between text-xs">
                  <span>{c.label}</span>
                  <span className="tabular text-muted-foreground">{q.data.weights[c.key]}%</span>
                </div>
                <div className="h-1 overflow-hidden rounded-full bg-muted">
                  <div className="h-full rounded-full bg-foreground/35" style={{ width: `${q.data.weights[c.key]}%` }} />
                </div>
              </div>
            ))}
            {!compact && (
              <div className="space-y-2 border-t border-border pt-4 text-xs leading-5 text-muted-foreground">
                <p>Skills are matched as groups: knowing one of the listed alternatives (e.g. one vector database) satisfies a group.</p>
                <p>Skills described in work or projects count fully; skills only listed count {Math.round(q.data.credits.listed * 100)}%.</p>
                <p>Criteria that do not apply to a job are left out and the rest are rebalanced. Nobody is rejected automatically.</p>
              </div>
            )}
            <div className="flex flex-wrap gap-x-4 gap-y-2 border-t border-border pt-4">
              {q.data.bands.map((b) => (
                <BandBadge key={b.key} band={b.key} label={b.min > 0 ? `${b.label} ≥ ${b.min}` : b.label} />
              ))}
            </div>
          </>
        )}
      </CardBody>
    </Card>
  );
}

const BAND_DOT: Record<string, string> = {
  strong: "bg-primary",
  good: "shadow-[inset_0_0_0_1.6px_var(--primary)] bg-transparent",
  partial: "bg-warning",
  weak: "bg-faint/60",
};

/** Bands read as a dot and a word, the dot echoing the score gauge color. */
export function BandBadge({ band, label }: { band: string; label: string }) {
  return (
    <span className="inline-flex h-5 items-center gap-1.5 whitespace-nowrap text-[0.78125rem] text-muted-foreground">
      <span aria-hidden className={cn("h-1.75 w-1.75 shrink-0 rounded-full", BAND_DOT[band] ?? BAND_DOT.weak)} />
      <span className={band === "strong" || band === "good" ? "text-foreground" : undefined}>{label}</span>
    </span>
  );
}

const GROUP_STYLE: Record<GroupStatus, { dot: string | null; title: string }> = {
  documented: { dot: "bg-success", title: "Evidenced in work or project history" },
  listed: { dot: "bg-warning", title: "Mentioned in the CV without work detail, needs checking" },
  semantic: { dot: "shadow-[inset_0_0_0_1.5px_var(--success)] bg-transparent", title: "Similar work described, exact tool not named" },
  partial: { dot: "bg-faint/60", title: "Weak evidence" },
  missing: { dot: null, title: "No evidence in the CV" },
};

export function GroupChip({ name, status, matched, credit }: { name: string; status: GroupStatus; matched?: string[]; credit?: number }) {
  const s = GROUP_STYLE[status] ?? GROUP_STYLE.missing;
  const detail = matched && matched.length ? `: ${matched.join(", ")}` : "";
  return (
    <span title={`${s.title}${detail}${credit !== undefined ? ` (${credit}%)` : ""}`} className={cn(
      "inline-flex min-h-5.5 max-w-full items-center gap-1.5 rounded-md px-1.75 py-0.75 text-xs leading-4",
      s.dot ? "text-foreground shadow-[inset_0_0_0_1px_var(--input)]" : "text-faint outline outline-1 -outline-offset-1 outline-dashed outline-input",
    )}>
      {s.dot && <span aria-hidden className={cn("h-1.5 w-1.5 shrink-0 rounded-full", s.dot)} />}
      <span className="[overflow-wrap:anywhere]">{name}</span>
      {matched && matched.length > 0 && matched.join(", ").toLowerCase() !== name.toLowerCase() && (
        <span className="[overflow-wrap:anywhere] text-faint">{matched.slice(0, 2).join(", ")}{matched.length > 2 ? "…" : ""}</span>
      )}
    </span>
  );
}

export const GROUP_LEGEND = "Green dot = described in work/projects · amber dot = listed only (verify) · open dot = similar work, tool not named · dashed = no evidence";
