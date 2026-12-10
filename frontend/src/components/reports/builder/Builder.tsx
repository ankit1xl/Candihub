/* featureos:scheduled-reports-module@1.0.10 */
// The builder at /reports/new(?start=…) and /reports/:id: four steps in order (What's in it · Who gets it · When ·
// Format & delivery), the live preview beside them, and the save bar. Nothing needs saving to be previewed or tested.
// Leaving with unsaved changes asks first, as Email settings does.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useBlocker, useNavigate, type BlockerFunction } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowLeft, ArrowRight, CalendarClock, LogOut } from "lucide-react";
import { Button, Card, Dialog, EmptyState, PageHeader, Skeleton, Switch } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { prefersReducedMotion } from "@/lib/motion";
import {
  emptyDefinition, reportKeys, reportsApi, reportsHref, stepOfField,
  type Cadence, type ExtraSheet, type Mode, type ReportDefinition, type ReportDetail, type ReportOptions,
} from "@/lib/reports";
import {
  canonical, changeCadence, EMPTY_STASH, errorsOfStep, fieldDomId, fieldsOf, firstStep, fitToOptions, isDirty, listWords,
  localErrors, MSG, reconcileFormats, statusLine, stepDone, STEPS, switchMode, toggleSheet, type FieldErrors, type Stash, type Step,
} from "@/lib/reportsForm";
import { Note, ReportStateBadge, useDebounced } from "../common";
import { Preview, type PreviewTab } from "./Preview";
import { SaveBar, type SaveProblem } from "./SaveBar";
import { StepFormat } from "./StepFormat";
import { StepWhat } from "./StepWhat";
import { StepWhen } from "./StepWhen";
import { StepWho } from "./StepWho";
import { TestDialog } from "./TestDialog";

export type BuilderView = { kind: "new"; start: string | null } | { kind: "edit"; id: number };

interface Held {
  base: ReportDefinition;
  form: ReportDefinition;
  stash: Stash;
  autoPdfOff: boolean;
  excelNote: string | null;
  modeMessage: string | null;
  cadenceNotice: string | null;
  dropped: string[];
}

function startingForm(view: BuilderView, options: ReportOptions, detail: ReportDetail | undefined): Held {
  let def: ReportDefinition;
  if (view.kind === "edit" && detail) def = detail.definition;
  else {
    const start = view.kind === "new" && view.start ? options.starts.find((s) => s.key === view.start) : undefined;
    def = start ? { ...emptyDefinition(options.zone), ...start.definition, start: start.key } : emptyDefinition(options.zone);
    def = { ...def, schedule: { ...def.schedule, zone: def.schedule.zone || options.zone } };
    if (def.mode === "companies" && options.role === "developer" && options.own_company) def = { ...def, companies: [{ id: options.own_company.id, people: "all" }] };
  }
  const fit = fitToOptions(def, options);
  const r = view.kind === "new" ? reconcileFormats(fit.def, false) : { def: fit.def, autoPdfOff: false };
  return {
    base: r.def, form: r.def, stash: EMPTY_STASH, autoPdfOff: r.autoPdfOff, excelNote: r.autoPdfOff ? MSG.excelOnly : null,
    modeMessage: null, cadenceNotice: null, dropped: fit.dropped,
  };
}

export function Builder({ view }: { view: BuilderView }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { user } = useAuth();
  const isNew = view.kind === "new";
  // Fetched afresh each time the builder opens: a mail server set up a moment ago must not read as missing.
  const options = useQuery({ queryKey: reportKeys.options(), queryFn: reportsApi.options, staleTime: 60_000, refetchOnMount: "always" });
  const detail = useQuery({
    queryKey: reportKeys.detail(view.kind === "edit" ? view.id : 0),
    queryFn: () => reportsApi.get((view as { id: number }).id),
    enabled: view.kind === "edit",
    refetchOnWindowFocus: false,
  });

  const [held, setHeld] = useState<Held | null>(null);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [enabled, setEnabled] = useState<{ on: boolean; state: ReportDetail["state"]; reason: string | null } | null>(null);
  if (!held && options.data && (isNew || detail.data)) {
    setHeld(startingForm(view, options.data, detail.data));
    if (detail.data) {
      setUpdatedAt(detail.data.updated_at);
      setEnabled({ on: detail.data.enabled, state: detail.data.state, reason: detail.data.stopped_reason });
    }
  }

  const [attempted, setAttempted] = useState(false);
  const [saveErrors, setSaveErrors] = useState<FieldErrors>({});
  const [problem, setProblem] = useState<SaveProblem | null>(null);
  const [tab, setTab] = useState<PreviewTab>("email");
  const [testOpen, setTestOpen] = useState(false);
  const leaving = useRef(false);

  const o = options.data ?? null;
  const form = held?.form ?? null;

  /** Every change to the form goes through here: the format rules follow (part 187), old save answers go. */
  const update = useCallback((fn: (d: ReportDefinition) => ReportDefinition) => {
    setProblem(null);
    setSaveErrors({});
    setHeld((h) => {
      if (!h) return h;
      const r = reconcileFormats(fn(h.form), h.autoPdfOff);
      const excelNote = r.autoPdfOff && !h.autoPdfOff ? MSG.excelOnly : !r.autoPdfOff && h.autoPdfOff ? null : h.excelNote;
      return { ...h, form: r.def, autoPdfOff: r.autoPdfOff, excelNote };
    });
  }, []);

  const onMode = (m: Mode) => {
    if (!o) return;
    setProblem(null);
    setHeld((h) => {
      if (!h) return h;
      const s = switchMode(h.form, m, h.stash, o);
      const r = reconcileFormats(s.def, h.autoPdfOff);
      return { ...h, form: r.def, stash: s.stash, modeMessage: s.message, autoPdfOff: r.autoPdfOff, excelNote: r.autoPdfOff && !h.autoPdfOff ? MSG.excelOnly : h.excelNote };
    });
  };
  const onCadence = (c: Cadence) => {
    setHeld((h) => {
      if (!h) return h;
      const r = changeCadence(h.form, c);
      return { ...h, form: r.def, cadenceNotice: r.notice ?? h.cadenceNotice };
    });
  };
  const onSheet = (k: ExtraSheet, on: boolean) => {
    if (!held) return;
    const r = toggleSheet(held.form, k, on);
    update(() => r.def);
    if (r.excelTurnedOn) setHeld((h) => h && { ...h, excelNote: h.autoPdfOff ? MSG.excelOnly : "Excel is now ticked in step 4, because extra sheets go in the Excel file." });
  };

  // ---------------------------------------------------------------- the preview: from the settled form, always
  const settled = useDebounced(form, 600);
  const settledKey = settled ? canonical(settled) : "";
  const preview = useQuery({
    queryKey: ["reports", "preview", settledKey],
    queryFn: () => reportsApi.preview(settled!),
    enabled: !!settled,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    refetchOnWindowFocus: false,
    retry: (n, e) => !(e instanceof ApiError && e.status < 500) && n < 1,
  });
  const limited = preview.error instanceof ApiError && preview.error.status === 429;
  useEffect(() => {
    if (!limited) return;
    const t = window.setTimeout(() => void preview.refetch(), 60_000);
    return () => clearTimeout(t);
  }, [limited, preview]);
  const fresh = !!form && !!preview.data && !preview.isPlaceholderData && settledKey === canonical(form);

  // ---------------------------------------------------------------- errors: one place each, beside the field (part 59)
  const local = useMemo(() => (form ? localErrors(form, o) : {}), [form, o]);
  const all: FieldErrors = { ...(fresh ? preview.data!.errors : {}), ...local, ...saveErrors };
  const shown: FieldErrors = attempted ? all : Object.fromEntries(Object.entries(all).filter(([k]) =>
    k === "formats" || k === "sheets" || k === "people" || k.startsWith("login.") || k in saveErrors));

  const dirty = !!held && isDirty(held.base, held.form);

  const goTo = useCallback((field: string | Step) => {
    const step = typeof field === "number" ? field : stepOfField(field);
    const el = (typeof field === "string" ? document.getElementById(fieldDomId(field)) : null) ?? document.getElementById(`rp-step-${step}-h`);
    if (!el) return;
    el.scrollIntoView({ block: "start", behavior: prefersReducedMotion() ? "auto" : "smooth" });
    el.focus({ preventScroll: true });
  }, []);
  const goToFirst = (errs: FieldErrors) => {
    const step = firstStep(errs);
    if (!step) return;
    const key = Object.keys(errs).filter((k) => stepOfField(k) === step).sort()[0]!;
    goTo(key);
  };
  const fixProblem = (errs: FieldErrors, refused: boolean): SaveProblem => {
    const n = Object.keys(errs).length;
    const step = firstStep(errs) ?? 1;
    return {
      text: `${refused ? "Not saved, because" : "Not saved yet:"} ${n} ${n === 1 ? "thing needs" : "things need"} fixing, first in step ${step}.`,
      action: { label: `Go to step ${step}`, onClick: () => goToFirst(errs) },
    };
  };

  // ---------------------------------------------------------------- saving
  const save = useMutation({
    mutationFn: (def: ReportDefinition) => (view.kind === "edit" ? reportsApi.update(view.id, def, updatedAt ?? "") : reportsApi.create(def, true)),
    onSuccess: (d) => {
      leaving.current = true;
      setHeld((h) => h && { ...h, base: h.form });
      qc.setQueryData(reportKeys.detail(d.id), d);
      void qc.invalidateQueries({ queryKey: ["reports", "list"] });
      const next = d.next_runs[0]?.display;
      toast.success(isNew
        ? `“${d.definition.name}” is saved and on.${next ? ` First email: ${next}.` : ""}`
        : `Saved “${d.definition.name}”.${d.enabled && next ? ` Next email: ${next}.` : d.enabled ? "" : " It is off, so nothing is sent until it is turned on."}`);
      navigate(reportsHref.list());
    },
    onError: (e) => {
      if (!(e instanceof ApiError) || e.status >= 500 || e.status === 0) {
        setProblem({ text: "Could not save. Your changes are still here.", action: { label: "Try again", onClick: () => held && save.mutate(held.form) } });
        return;
      }
      const f = fieldsOf(e.data);
      if (e.code === "NAME_TAKEN" && !f.name) f.name = e.message;
      if (Object.keys(f).length) {
        setSaveErrors(f);
        setAttempted(true);
        setProblem(fixProblem(f, true));
        window.setTimeout(() => goToFirst(f), 0);
      } else if (e.code === "STALE") {
        setProblem({
          text: "Not saved, because this report was changed by someone else after you opened it.",
          action: { label: "Load the saved version (your changes are dropped)", onClick: () => void reload() },
        });
      } else if (e.status === 429) {
        setProblem({ text: "Not saved, because there were many saves in a short while. Wait a minute, then save again." });
      } else if (e.status === 404) {
        setProblem({ text: "Not saved, because this report no longer exists. It may have been deleted.", action: { label: "Back to the reports", onClick: () => { leaving.current = true; navigate(reportsHref.list()); } } });
      } else {
        setProblem({ text: `Not saved, because ${e.message.replace(/\.$/, "").replace(/^\w/, (c) => c.toLowerCase())}.` });
      }
    },
  });

  /** After a STALE refusal: the saved version replaces the form (the person asked for it). */
  const reload = async () => {
    const r = await detail.refetch();
    if (!r.data || !options.data) return;
    setProblem(null);
    setSaveErrors({});
    setAttempted(false);
    setHeld(startingForm(view, options.data, r.data));
    setUpdatedAt(r.data.updated_at);
    setEnabled({ on: r.data.enabled, state: r.data.state, reason: r.data.stopped_reason });
  };

  const onSave = () => {
    if (!held || !o) return;
    const errs = localErrors(held.form, o);
    if (Object.keys(errs).length) {
      setAttempted(true);
      setProblem(fixProblem(errs, false));
      goToFirst(errs);
      return;
    }
    save.mutate(held.form);
  };

  // ---------------------------------------------------------------- turning it on or off here (edit)
  const toggle = useMutation({
    mutationFn: (on: boolean) => reportsApi.setEnabled((view as { id: number }).id, on),
    onSuccess: (row) => {
      setEnabled({ on: row.enabled, state: row.state, reason: row.stopped_reason });
      setUpdatedAt(row.updated_at);
      void qc.invalidateQueries({ queryKey: ["reports", "list"] });
      toast.success(row.enabled ? `“${row.name}” is on.${row.next_run_display ? ` Next email: ${row.next_run_display}.` : ""}` : `“${row.name}” is off.`);
    },
    onError: (e, on) => toast.error(e instanceof ApiError && e.status < 500
      ? `It was not turned ${on ? "on" : "off"}, because ${e.message.replace(/\.$/, "").replace(/^\w/, (c) => c.toLowerCase())}.`
      : `Could not turn it ${on ? "on" : "off"}. Try again.`),
  });

  // ---------------------------------------------------------------- leaving with unsaved changes asks (as Email settings)
  const shouldBlock = useCallback<BlockerFunction>(
    ({ currentLocation, nextLocation }) => dirty && !leaving.current && (currentLocation.pathname !== nextLocation.pathname || currentLocation.search !== nextLocation.search),
    [dirty],
  );
  const blocker = useBlocker(shouldBlock);
  useEffect(() => {
    if (!dirty) return;
    const onUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onUnload);
    return () => window.removeEventListener("beforeunload", onUnload);
  }, [dirty]);

  // ---------------------------------------------------------------- loading, not found, failed
  const title = isNew ? "New report" : held?.base.name || detail.data?.definition.name || "Report";
  const header = (
    <PageHeader
      eyebrow={<Link to={reportsHref.list()} className="inline-flex items-center gap-1.5 rounded-sm hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"><ArrowLeft className="h-3.5 w-3.5" aria-hidden /> Scheduled reports</Link>}
      title={title}
      description={isNew ? "Choose what goes in it, who gets it, and when it is sent. The preview shows what people will get." : detail.data ? `Set up by ${detail.data.owner_name}. The preview shows what people will get.` : undefined}
      actions={!isNew && enabled ? (
        <span className="flex items-center gap-2.5 text-[0.8125rem]">
          <ReportStateBadge state={enabled.state} />
          <Switch checked={enabled.on} onChange={(v) => toggle.mutate(v)} disabled={toggle.isPending} label={enabled.on ? "Turn this report off" : "Turn this report on"} />
          <span className="text-muted-foreground">{toggle.isPending ? "Saving…" : enabled.on ? "Sending" : "Not sending"}</span>
        </span>
      ) : undefined}
    />
  );

  if (view.kind === "edit" && detail.error instanceof ApiError && detail.error.status === 404) {
    return (
      <>
        {header}
        <Card><EmptyState icon={<CalendarClock />} title="This report does not exist." description="It may have been deleted. What it sent stays in Sent history."
          action={<Button onClick={() => navigate(reportsHref.list())}>Back to the reports</Button>} /></Card>
      </>
    );
  }
  if ((options.isError && !o) || (detail.isError && !detail.data)) {
    const retry = () => { if (options.isError) void options.refetch(); if (detail.isError) void detail.refetch(); };
    return (
      <>
        {header}
        <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
          <p className="font-medium">{options.isError ? "Could not load what a report can hold." : "Could not load this report."}</p>
          <Button variant="outline" size="sm" className="rp-target mt-3" onClick={retry}>Try again</Button>
        </div>
      </>
    );
  }
  if (!held || !form || !o) {
    return (
      <>
        {header}
        <div className="rp-builder" aria-busy="true" aria-label="Loading the report">
          <div className="rp-editor">
            <div className="rp-form">{Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-40" />)}</div>
            <Skeleton className="h-[28rem]" />
          </div>
        </div>
      </>
    );
  }

  const stepState = (n: Step): "done" | "bad" | "todo" => (attempted && errorsOfStep(shown, n).length ? "bad" : stepDone(form, n, o) ? "done" : "todo");
  const STATE_WORD = { done: "Done", bad: "Needs attention", todo: "To do" } as const;
  const mail = !o.mail.configured
    ? ` No mail server is set up yet, so nothing can be sent until one is.`
    : !o.mail.tested ? " The mail server has not been tested yet: Send a test… checks it." : "";

  return (
    <>
      {header}
      {held.dropped.length > 0 && (
        <div className="mb-4"><Note>{`A part this report had no longer exists, so it was left out: ${listWords(held.dropped)}. Save to keep it that way.`}</Note></div>
      )}
      {!isNew && enabled?.state === "stopped" && (
        <div className="mb-4">
          <Note tone="warning">
            {enabled.reason ?? "This report stopped."} Turning it on again makes you its owner.{" "}
            <button type="button" className="rp-linkbtn" onClick={() => toggle.mutate(true)}>Turn it on</button>
          </Note>
        </div>
      )}

      <div className="rp-builder">
        <div className="rp-editor">
          <div className="rp-form">
            <nav className="rp-progress" aria-label="Steps">
              {STEPS.map((s) => {
                const st = stepState(s.n);
                return (
                  <button key={s.n} type="button" data-state={st} onClick={() => goTo(s.n)}>
                    <span className="rp-dot" aria-hidden>{st === "done" ? "✓" : st === "bad" ? "!" : s.n}</span>
                    <span className="rp-lbl">{s.title}</span>
                    <span className="sr-only">{`Step ${s.n}: ${s.title}, ${STATE_WORD[st].toLowerCase()}`}</span>
                  </button>
                );
              })}
            </nav>

            <StepCard n={1} zoneLabel={o.zone_label} state={STATE_WORD[stepState(1)]} onNext={() => goTo(2)}>
              <StepWhat def={form} update={update} options={o} errors={shown} onMode={onMode} modeMessage={held.modeMessage}
                excelNote={held.excelNote} onSheet={onSheet} nextSendAt={preview.data?.next_runs[0]?.at ?? null} />
            </StepCard>
            <StepCard n={2} zoneLabel={o.zone_label} state={STATE_WORD[stepState(2)]} onNext={() => goTo(3)}>
              <StepWho def={form} update={update} options={o} errors={shown} />
            </StepCard>
            <StepCard n={3} zoneLabel={o.zone_label} state={STATE_WORD[stepState(3)]} onNext={() => goTo(4)}>
              <StepWhen def={form} update={update} onCadence={onCadence} notice={held.cadenceNotice} options={o}
                nextRuns={preview.data?.next_runs ?? null} nextLoading={preview.isFetching || !preview.data} errors={shown} />
            </StepCard>
            <StepCard n={4} zoneLabel={o.zone_label} state={STATE_WORD[stepState(4)]}>
              <StepFormat def={form} update={update} errors={shown} preview={preview.data ?? null} excelNote={held.excelNote} />
            </StepCard>
          </div>

          <Preview
            state={{ data: preview.data ?? null, def: settled ?? form, fetching: preview.isFetching, error: preview.error, retry: () => void preview.refetch() }}
            tab={tab}
            onTab={setTab}
            onGoFormats={() => goTo("formats")}
          />
        </div>

        <SaveBar
          isNew={isNew}
          dirty={dirty}
          saving={save.isPending}
          status={`${statusLine(isNew, dirty)}${mail}`}
          problem={problem}
          onCancel={() => navigate(reportsHref.list())}
          onTest={() => setTestOpen(true)}
          onSave={onSave}
        />
      </div>

      <TestDialog
        open={testOpen}
        onClose={() => setTestOpen(false)}
        def={form}
        options={o}
        email={user?.email ?? "your address"}
        onFieldErrors={(f) => {
          setSaveErrors(f);
          setAttempted(true);
        }}
        onGoTo={(k) => window.setTimeout(() => goTo(k), 0)}
      />

      <Dialog
        open={blocker.state === "blocked"}
        onClose={() => blocker.reset?.()}
        title="Leave without saving?"
        description={isNew ? "This report has not been saved, so nothing will be sent." : "Your changes to this report will be lost."}
        footer={
          <>
            <Button variant="outline" className="rp-target" onClick={() => blocker.reset?.()}>Stay</Button>
            <Button variant="destructive" className="rp-target" onClick={() => blocker.proceed?.()}><LogOut aria-hidden /> Leave</Button>
          </>
        }
      >
        <p className="text-[0.8125rem] leading-5 text-muted-foreground">To keep it, stay and press {isNew ? "Save and turn on" : "Save changes"}.</p>
      </Dialog>
    </>
  );
}

function StepCard({ n, zoneLabel, state, onNext, children }: { n: Step; zoneLabel: string; state: string; onNext?: () => void; children: ReactNode }) {
  const s = STEPS[n - 1]!;
  const next = STEPS[n];
  return (
    <section id={`rp-step-${n}`} className="rp-step" aria-labelledby={`rp-step-${n}-h`}>
      <Card>
        <div className="rp-step-h">
          <span className="rp-step-n" aria-hidden>{n}</span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
              <h2 id={`rp-step-${n}-h`} tabIndex={-1} className="text-[1.0625rem] font-medium leading-6 outline-none">{s.title}</h2>
              <span className="text-[0.78125rem] text-muted-foreground">Step {n} of 4 · {state}</span>
            </div>
            <p className="mt-0.5 text-[0.8125rem] leading-5 text-muted-foreground">{s.hint(zoneLabel)}</p>
          </div>
        </div>
        <div className="rp-step-b">
          {children}
          {/* The last step has no Next (part 52): it is finished from the save bar. */}
          {onNext && next && (
            <div className="flex justify-end">
              <Button variant="outline" className="rp-target" onClick={onNext}>Next: {next.title} <ArrowRight aria-hidden /></Button>
            </div>
          )}
        </div>
      </Card>
    </section>
  );
}
