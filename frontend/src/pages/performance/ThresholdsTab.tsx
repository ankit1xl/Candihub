/* featureos:page-performance@1.2.0 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Info, RotateCcw } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  fmtLimit, LEVELS, METRIC_LABEL, METRICS, PERF_KEY, readAs, RULE_KEYS, RULE_LABEL, ruleProblem, thresholdProblem,
  type Metric, type RuleKey, type Rules, type Settings, type Thresholds,
} from "@/lib/perf";
import { Button, ErrorState, Input, Skeleton } from "@/components/ui";
import { Pagination } from "@/components/ListControls";
import { usePerf } from "./data";
import { Cell, Section, SortTh, StatusDot } from "./parts";
import { useWindows, type GuideSection } from "./windows";

type ThForm = Record<Metric, Record<"warning" | "slow" | "critical", string>>;
type RuleForm = Record<RuleKey, string>;

const toForm = (t: Thresholds): ThForm => Object.fromEntries(METRICS.map((m) => [m, Object.fromEntries(LEVELS.map((l) => [l, String(t[m][l])]))])) as ThForm;
const rulesForm = (r: Rules): RuleForm => Object.fromEntries(RULE_KEYS.map((k) => [k, String(r[k])])) as RuleForm;
const GUIDE_FOR: Record<Metric, GuideSection> = { pageLoad: "load", ttfb: "ttfb", lcp: "lcp", api: "api", db: "db", errorRate: "err", degradation: "base" };
const UNIT: Record<Metric, string> = { pageLoad: "s", ttfb: "s", lcp: "s", api: "s", db: "s", errorRate: "%", degradation: "%" };

const MEANS: Record<RuleKey, (v: number) => string> = {
  windowMinutes: (v) => `each minute looks at the last ${v} minutes of opens`,
  consecutiveMinutes: (v) => `over Critical or Slow for ${v} minutes in a row opens an incident`,
  warningMinutes: (v) => `over Warning for ${v} minutes in a row opens a Warning incident`,
  minLoads: (v) => `with fewer than ${v} opens in the window, the minute is skipped`,
  resolveMinutes: (v) => `${v} calm minutes in a row (or no opens) resolve the incident`,
  cooldownMinutes: (v) => `after an email, the same page waits ${v} minutes before another (a worse level is always told)`,
  escalationMinutes: (v) => `still open after ${v} minutes: one escalation email`,
};

export default function ThresholdsTab() {
  const s = usePerf<Settings>("settings", null);
  const qc = useQueryClient();
  const w = useWindows();
  const [th, setTh] = useState<ThForm | null>(null);
  const [rules, setRules] = useState<RuleForm | null>(null);
  const [recovery, setRecovery] = useState<boolean | null>(null);
  const saved = s.data;
  useEffect(() => {
    if (saved && th === null) {
      setTh(toForm(saved.thresholds));
      setRules(rulesForm(saved.rules));
      setRecovery(saved.rules.recoveryEmail);
    }
  }, [saved, th]);
  const problem = th && rules ? thresholdProblem(th) ?? ruleProblem(rules) : null;
  const dirty = !!saved && !!th && !!rules && (JSON.stringify(th) !== JSON.stringify(toForm(saved.thresholds))
    || JSON.stringify(rules) !== JSON.stringify(rulesForm(saved.rules)) || recovery !== saved.rules.recoveryEmail);
  const save = useMutation({
    mutationFn: () => api.put<Settings>("/page-performance/settings", {
      thresholds: Object.fromEntries(METRICS.map((m) => [m, Object.fromEntries(LEVELS.map((l) => [l, Number(th![m][l])]))])),
      rules: { ...Object.fromEntries(RULE_KEYS.map((k) => [k, Number(rules![k])])), recoveryEmail: recovery },
    }),
    onSuccess: (next) => {
      qc.setQueryData([...PERF_KEY, "settings", ""], next);
      setTh(toForm(next.thresholds));
      setRules(rulesForm(next.rules));
      setRecovery(next.rules.recoveryEmail);
      qc.invalidateQueries({ queryKey: PERF_KEY });
      toast.success("Thresholds saved");
    },
  });
  if (s.isError) return <ErrorState error={s.error} onRetry={() => s.refetch()} />;
  if (!saved || !th || !rules || recovery === null) return <Skeleton className="h-96" />;
  const r = Object.fromEntries(RULE_KEYS.map((k) => [k, Number(rules[k]) || 0])) as Record<RuleKey, number>;
  const reset = () => {
    setTh(toForm(saved.defaults.thresholds));
    setRules(rulesForm(saved.defaults.rules));
    setRecovery(saved.defaults.rules.recoveryEmail);
  };
  return (
    <div className="space-y-4">
      <div className="rounded-[14px] bg-sunken px-5 py-4 text-[0.8125rem] text-muted-foreground">
        <ol className="grid gap-3 sm:grid-cols-3">
          <li><span className="mb-1 block text-xs text-faint">1 · Set the limits</span>Each measure has three: Warning, Slow and Critical. A page is at a level once it is <i>over</i> that limit.</li>
          <li><span className="mb-1 block text-xs text-faint">2 · The screen colours itself</span>Every page and organization takes the worst level of its checks.</li>
          <li><span className="mb-1 block text-xs text-faint">3 · Emails follow the rules</span>Only the first row — Page load time — opens incidents and sends emails.</li>
        </ol>
        <p className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
          <span className="inline-flex items-center gap-1.5"><StatusDot status="healthy" />Healthy: within Warning</span>
          <span className="inline-flex items-center gap-1.5"><StatusDot status="warning" />Warning</span>
          <span className="inline-flex items-center gap-1.5"><StatusDot status="slow" />Slow</span>
          <span className="inline-flex items-center gap-1.5"><StatusDot status="critical" />Critical</span>
        </p>
      </div>

      <Section title="Thresholds" description="Times in seconds, failed requests and slowdowns in percent. Per-page and per-organization overrides are set on the page and in Settings & Recipients">
        <div className="relative overflow-x-auto">
          <table className="w-full min-w-[40rem] border-separate border-spacing-0 text-[0.8125rem]">
            <thead><tr><SortTh label="Measure" />{LEVELS.map((l) => <SortTh key={l} label={<span className="inline-flex items-center gap-1.5"><StatusDot status={l} />{l[0].toUpperCase() + l.slice(1)}</span>} />)}</tr></thead>
            <tbody>
              {METRICS.map((m) => (
                <tr key={m} className={cn(m === "pageLoad" && "bg-primary-soft/30")}>
                  <Cell className="min-w-[12rem]">
                    <span className="inline-flex items-center gap-1.5">
                      {METRIC_LABEL[m]}
                      <button type="button" aria-label={`What is ${METRIC_LABEL[m]}?`} onClick={() => w.guide(GUIDE_FOR[m])} className="text-faint hover:text-foreground"><Info className="h-3.5 w-3.5" /></button>
                    </span>
                    {m === "pageLoad" && <p className="text-xs text-primary">Opens incidents and sends emails</p>}
                  </Cell>
                  {LEVELS.map((l) => {
                    const bad = !/^\d*\.?\d+$/.test(th[m][l].trim()) || !(Number(th[m][l]) > 0);
                    return (
                      <Cell key={l}>
                        <div className="relative w-28">
                          <Input inputMode="decimal" maxLength={8} aria-label={`${METRIC_LABEL[m]} ${l}`} value={th[m][l]} aria-invalid={bad}
                            className={cn("h-8 pr-7 tabular", bad && "shadow-[inset_0_0_0_1px_var(--destructive)]")}
                            onChange={(e) => setTh({ ...th, [m]: { ...th[m], [l]: e.target.value } })} />
                          <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-xs text-faint">{UNIT[m]}</span>
                        </div>
                        <p className="mt-1 text-[0.6875rem] text-faint">{readAs(m, th[m][l])}</p>
                      </Cell>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>

      <Section title="Rules" description="Read it as a clock: once a minute, for every page in every organization">
        <div className="grid gap-5 px-5 pb-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <div className="grid gap-3 sm:grid-cols-2">
            {RULE_KEYS.map((k) => {
              const bad = !/^\d{1,5}$/.test(rules[k].trim()) || Number(rules[k]) < 1;
              return (
                <label key={k} className="block text-[0.8125rem]">
                  <span className="mb-1 block font-medium">{RULE_LABEL[k]}</span>
                  <div className="relative">
                    <Input inputMode="numeric" maxLength={5} value={rules[k]} aria-invalid={bad} className={cn("h-8 pr-16 tabular", bad && "shadow-[inset_0_0_0_1px_var(--destructive)]")}
                      onChange={(e) => setRules({ ...rules, [k]: e.target.value })} />
                    <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-xs text-faint">{k === "minLoads" ? "opens" : "minutes"}</span>
                  </div>
                  <span className="mt-1 block text-xs text-faint">Means: {bad ? "—" : MEANS[k](Number(rules[k]))}</span>
                </label>
              );
            })}
            <label className="flex items-start gap-2.5 text-[0.8125rem] sm:col-span-2">
              <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[var(--primary)]" checked={recovery} onChange={(e) => setRecovery(e.target.checked)} />
              <span><span className="font-medium">Send a recovery email</span><span className="block text-xs text-faint">When an incident resolves, tell the same people it is fast again</span></span>
            </label>
          </div>
          <div className="space-y-3">
            <pre className="perf-md rounded-lg bg-sunken p-3 text-foreground">{`IF   P95 of the last ${r.windowMinutes} min > Critical or Slow
     for ${r.consecutiveMinutes} minutes in a row
     (or > Warning for ${r.warningMinutes} minutes in a row)
AND  at least ${r.minLoads} opens in the window
THEN open an incident and email it
     (once per ${r.cooldownMinutes} min; a worse level always)
     escalate once after ${r.escalationMinutes} min
     resolve after ${r.resolveMinutes} calm minutes${recovery ? " + recovery email" : ""}`}</pre>
            <div className="rounded-lg bg-card p-3 text-[0.8125rem] text-muted-foreground shadow-card">
              <p className="mb-1 text-xs text-faint">The rule, as a story</p>
              <p>Every minute, the monitor looks at the last {r.windowMinutes} minutes of a page in one organization. If it had at least {r.minLoads} opens, and the slowest 5 in 100
                took longer than {fmtLimit(Number(th.pageLoad.critical) || 0)} for {r.consecutiveMinutes} minutes running, a Critical incident opens and the recipients get an email.
                If it is still open after {r.escalationMinutes} minutes, they hear again. Once the page stays under {fmtLimit(Number(th.pageLoad.warning) || 0)} for {r.resolveMinutes} minutes,
                the incident closes{recovery ? " and they are told it is fast again" : ""}.</p>
            </div>
          </div>
        </div>
      </Section>

      <div className="sticky bottom-3 z-10 flex flex-wrap items-center gap-2 rounded-[14px] bg-panel px-4 py-3 shadow-pop">
        <p className={cn("text-[0.8125rem]", problem ? "text-destructive" : "text-muted-foreground")}>
          {problem ?? (save.isError ? (save.error instanceof ApiError ? save.error.message : "Could not save") : dirty ? "Unsaved changes" : "Saved")}
        </p>
        <Button variant="ghost" size="sm" className="ml-auto" onClick={reset}><RotateCcw /> Reset to defaults</Button>
        <Button size="sm" loading={save.isPending} disabled={!dirty || !!problem} onClick={() => save.mutate()}>Save Thresholds</Button>
      </div>

      <ChangeLog />
    </div>
  );
}

type AuditItem = { id: number; user: string | null; action: string; created_at: string; details: { scope?: string; changes?: { field: string; from: unknown; to: unknown }[] } };

function ChangeLog() {
  const [page, setPage] = useState(1);
  const size = 10;
  const q = useQuery({
    queryKey: [...PERF_KEY, "change-log", page],
    queryFn: () => api.get<{ items: AuditItem[]; total: number }>(`/audit-logs?action=page_performance&limit=${size}&offset=${(page - 1) * size}`),
  });
  const show = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : Array.isArray(v) ? v.join(", ") || "—" : typeof v === "object" ? JSON.stringify(v) : String(v));
  return (
    <Section title="Change log" description="Every change to thresholds, rules, recipients, pages, organizations and incidents">
      {!q.data ? <div className="px-5 pb-5"><Skeleton className="h-24" /></div> : !q.data.items.length ? <p className="px-5 pb-5 text-[0.8125rem] text-faint">No changes yet</p> : (
        <>
          <div className="relative overflow-x-auto">
            <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
              <thead><tr><SortTh label="When" /><SortTh label="By" /><SortTh label="What" /><SortTh label="Scope" /><SortTh label="Changes" /></tr></thead>
              <tbody>
                {q.data.items.map((a) => (
                  <tr key={a.id}>
                    <Cell className="whitespace-nowrap">{new Date(a.created_at).toLocaleString()}</Cell>
                    <Cell>{a.user ?? "System"}</Cell>
                    <Cell>{a.action.replace("page_performance.", "").replace(/_/g, " ")}</Cell>
                    <Cell className="text-muted-foreground">{a.details.scope ?? "—"}</Cell>
                    <Cell className="min-w-[16rem]">
                      <ul className="grid gap-0.5 text-xs">
                        {(a.details.changes ?? []).slice(0, 6).map((c, i) => <li key={i}><span className="text-faint">{c.field}</span> {show(c.from)} → {show(c.to)}</li>)}
                        {(a.details.changes?.length ?? 0) > 6 && <li className="text-faint">and {(a.details.changes!.length - 6)} more</li>}
                      </ul>
                    </Cell>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={page} pageSize={size} total={q.data.total} onPageChange={setPage} noun="changes" className="border-t border-border px-4 py-3" />
        </>
      )}
    </Section>
  );
}
