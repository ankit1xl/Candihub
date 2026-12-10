/* featureos:multi-smtp@1.0.0 */
// The Failover simulator: what the pool would do with the saved order. Runs on the server through the same rules as
// real mail; no connection is opened and no health is written.
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Check, FlaskConical, Info, Loader2, Square, X } from "lucide-react";
import { Badge, Button, Card, CardHeader, EmptyState, Input, Select } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { prefersReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";
import {
  mailApi, OUTCOMES, rankLabel, SCENARIOS, scenarioOutcomes, validEmail,
  type MailServer, type Outcome, type Provider, type Scenario, type SimResult,
} from "@/lib/outgoingMail";
import { Field, fieldAria, ProviderTile, RankPill } from "./parts";

export function Simulator({ servers, providers, defaultTo, hasDraft, onRan }: {
  servers: MailServer[];
  providers: Provider[];
  defaultTo: string;
  hasDraft: boolean;
  onRan: () => void;
}) {
  const active = useMemo(() => servers.filter((s) => s.enabled), [servers]);
  const inactive = servers.filter((s) => !s.enabled);
  const ids = active.map((s) => s.id);
  const [to, setTo] = useState(defaultTo);
  const [touched, setTouched] = useState(false);
  const [scenario, setScenario] = useState<Scenario>("secondary");
  const [custom, setCustom] = useState<Record<number, Outcome>>({});
  const [result, setResult] = useState<SimResult | null>(null);
  const [shownCount, setShownCount] = useState(0);
  const [problem, setProblem] = useState<string | null>(null);
  const timer = useRef<number | null>(null);
  const outcomes = scenario === "custom" ? scenarioOutcomes("custom", ids, custom) : scenarioOutcomes(scenario, ids);
  const needs = SCENARIOS.find((s) => s.value === scenario)?.needs ?? 1;
  const toError = !to.trim() ? "Enter an address to send the test to." : !validEmail(to) ? "That does not look like an email address." : undefined;

  useEffect(() => () => { if (timer.current) clearInterval(timer.current); }, []);

  const run = useMutation({
    mutationFn: () => mailApi.simulate(to.trim(), outcomes),
    onSuccess: (r) => {
      setResult(r);
      onRan();
      if (prefersReducedMotion()) {
        setShownCount(r.attempts.length + 1);
        return;
      }
      setShownCount(0);
      let n = 0;
      timer.current = window.setInterval(() => {
        n += 1;
        setShownCount(n);
        if (n > r.attempts.length && timer.current) {
          clearInterval(timer.current);
          timer.current = null;
        }
      }, 550);
    },
    onError: (e) => setProblem(e instanceof ApiError && e.status && e.status < 500 ? e.message : "Couldn't reach the server. Check your connection and try again."),
  });
  const playing = run.isPending || (!!result && shownCount <= result.attempts.length);

  const start = () => {
    setTouched(true);
    if (toError || playing) return;
    if (timer.current) clearInterval(timer.current);
    setProblem(null);
    setResult(null);
    run.mutate();
  };

  const pickOutcome = (id: number, o: Outcome) => {
    setCustom({ ...outcomes, [id]: o });
    setScenario("custom");
  };

  return (
    <div className="grid gap-4 min-[1180px]:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
      <Card className="h-fit">
        <CardHeader title="Set up the test" description="Nothing is sent: each server's answer is made up, and the real rules decide" />
        <div className="space-y-4 px-5 pb-5 text-sm">
          {hasDraft && (
            <p className="flex items-start gap-2 rounded-lg bg-warning-soft px-3.5 py-2.5 text-[0.8125rem] leading-5">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />
              <span>You have unsaved changes to the sending order. The test uses the <b className="font-medium">saved</b> order.</span>
            </p>
          )}
          <Field id="smtp-sim-to" label="Send to" error={touched ? toError : undefined} help="Only written to the history; nothing is sent">
            <Input {...fieldAria("smtp-sim-to", touched ? toError : undefined, true)} type="email" value={to} spellCheck={false}
              autoCapitalize="none" onChange={(e) => setTo(e.target.value)} onBlur={() => setTouched(true)} />
          </Field>
          <Field id="smtp-sim-scenario" label="What should happen">
            <Select id="smtp-sim-scenario" value={scenario} options={SCENARIOS.map(({ value, label }) => ({ value, label }))}
              onChange={(v) => setScenario(v)} />
          </Field>
          {active.length > 0 && active.length < needs && (
            <p className="text-xs leading-4 text-faint">This scenario needs at least {needs} active servers. With {active.length}, it plays out as shown below.</p>
          )}
          {active.length > 0 && (
            <div className="space-y-3">
              {active.map((s, i) => (
                <div key={s.id}>
                  <p id={`sim-${s.id}-label`} className="mb-1.5 flex min-w-0 items-center gap-2 text-[0.8125rem]">
                    <span className="truncate font-medium" title={s.name}>{s.name}</span>
                    <span className="shrink-0 text-xs text-faint">{rankLabel(i + 1)}</span>
                  </p>
                  <Select aria-label={`Outcome for ${s.name}`} value={outcomes[s.id] ?? "OK"} options={OUTCOMES}
                    onChange={(v) => pickOutcome(s.id, v)} />
                </div>
              ))}
            </div>
          )}
          {inactive.length > 0 && (
            <ul className="space-y-1.5">
              {inactive.map((s) => (
                <li key={s.id} className="flex items-center gap-2 text-[0.8125rem] text-muted-foreground">
                  <span className="min-w-0 truncate" title={s.name}>{s.name}</span>
                  <Badge className="ml-auto">Skipped</Badge>
                </li>
              ))}
            </ul>
          )}
          <Button className="w-full" loading={run.isPending} disabled={playing} onClick={start}>
            <FlaskConical className="h-4 w-4" /> Run failover test
          </Button>
        </div>
      </Card>

      <Card className="min-w-0">
        <CardHeader title="Delivery timeline" action={<Badge tone="primary">Simulated</Badge>} />
        <div className="px-5 pb-5" aria-live="polite">
          {problem && <p role="alert" className="rounded-lg bg-destructive-soft px-3.5 py-2.5 text-[0.8125rem] text-destructive">{problem}</p>}
          {!result && !problem && (
            <EmptyState icon={<FlaskConical />} title="No test run yet"
              description="Choose what should happen and press Run failover test. Each attempt appears here in order." />
          )}
          {result && <Timeline result={result} shown={shownCount} providers={providers} />}
        </div>
      </Card>
    </div>
  );
}

function Timeline({ result, shown, providers }: { result: SimResult; shown: number; providers: Provider[] }) {
  const visible = result.attempts.slice(0, shown);
  const running = shown < result.attempts.length ? result.attempts[shown] : null;
  return (
    <div>
      <ol className="relative space-y-0">
        {visible.map((a, i) => {
          const ok = a.next === "DELIVERED", stop = a.next === "STOP";
          return (
            <li key={a.serverId} className="anim-fade relative flex gap-3 pb-5">
              {i < result.attempts.length - 1 && <span aria-hidden className="absolute left-[11px] top-7 h-[calc(100%-1.25rem)] w-px bg-border" />}
              <span className={cn("relative z-[1] mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full text-white",
                ok ? "bg-success" : stop ? "bg-warning" : "bg-destructive")}>
                {ok ? <Check className="h-3.5 w-3.5" strokeWidth={3} aria-hidden /> : stop ? <Square className="h-2.5 w-2.5 fill-current" aria-hidden /> : <X className="h-3.5 w-3.5" strokeWidth={3} aria-hidden />}
              </span>
              <div className="min-w-0 flex-1 text-[0.8125rem] leading-5">
                <div className="flex flex-wrap items-center gap-2">
                  <ProviderTile provider={a.provider} providers={providers} size={22} />
                  <span className="font-medium [overflow-wrap:anywhere]">Trying {a.name}</span>
                  <RankPill position={a.position} />
                </div>
                <p className="mt-1 font-mono text-xs text-faint [overflow-wrap:anywhere]">{a.host}:{a.port}</p>
                <p className="mt-1 [overflow-wrap:anywhere]">{ok ? "Delivered." : a.reason}</p>
                {a.next === "NEXT" && a.nextName && <p className="mt-0.5 text-muted-foreground">Moving on to {a.nextName} — {a.why}</p>}
                {a.next === "NEXT" && !a.nextName && <p className="mt-0.5 text-muted-foreground">No server left to try — {a.why?.split(",")[0]}</p>}
                {stop && <p className="mt-0.5 text-muted-foreground">Stopped — {a.why}</p>}
              </div>
            </li>
          );
        })}
        {running && (
          <li className="flex gap-3 pb-5 text-[0.8125rem] text-muted-foreground">
            <span className="grid h-6 w-6 place-items-center"><Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden /></span>
            Trying {running.name}…
          </li>
        )}
      </ol>
      {shown > result.attempts.length && <Verdict result={result} />}
    </div>
  );
}

function Verdict({ result }: { result: SimResult }) {
  const ok = result.result === "DELIVERED";
  const chain = result.attempts.map((a) => `${a.name} ${a.next === "DELIVERED" ? "✓" : "✕"}`).join(" → ");
  return (
    <div role="status" className={cn("anim-fade rounded-xl px-4 py-3 text-[0.8125rem] leading-5",
      ok ? "bg-success-soft shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--success)_22%,transparent)]"
        : "bg-destructive-soft shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--destructive)_25%,transparent)]")}>
      <p className={cn("font-medium", ok ? "text-success" : "text-destructive")}>{result.verdict.title}</p>
      <p className="mt-1">{result.verdict.body}</p>
      {chain && <p className="mt-2 font-mono text-xs text-muted-foreground [overflow-wrap:anywhere]">{chain}</p>}
    </div>
  );
}
