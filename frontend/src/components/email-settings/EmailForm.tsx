/* featureos:mail-summary@1.0.0 */
// My emails, and (scope "default") Default for everyone: All emails at once, the rows by group, Always sent right
// away, Use recommended settings and the dialogs they open. The page owns the form (useEmailForm) and the save bar.
import { useId, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Ban, BellOff, ChevronDown, ListChecks, Lock, Users } from "lucide-react";
import { Button, Card, Skeleton } from "@/components/ui";
import { cn } from "@/lib/utils";
import { DEFAULT_SCHEDULE, EMAIL_KEYS, emailSettingsApi, type Delivery, type EmailKind, type KindChoice } from "@/lib/emailSettings";
import { scheduleWords } from "@/lib/emailSchedule";
import {
  allChoice, applySchedule, countChoices, DELIVERIES, fillRecommended, groupKinds, importantLine, keptOnNow, summaryCount, offCount,
  recommendedText, setAll, setDelivery, sharedSchedule, summaryKeys, summaryLine, turnOffText, type FormState,
} from "@/lib/emailSettingsForm";
import { ScheduleDialog } from "./schedule/ScheduleDialog";
import { ChoiceGroup, ConfirmDialog, Note, ScheduleButton } from "./parts";
import type { EmailFormController } from "./useEmailForm";

/** The schedule dialog: for one kind (`key`) or for all summaries (`key` null). */
type ScheduleFor = { key: string | null } | null;

export function EmailForm({ ctl }: { ctl: EmailFormController }) {
  const { form, metas, scope } = ctl;
  const qc = useQueryClient();
  const [scheduleFor, setScheduleFor] = useState<ScheduleFor>(null);
  const [askOff, setAskOff] = useState(false);
  const [rec, setRec] = useState<{ kinds: KindChoice[]; kept: string[]; summaries: number } | null>(null);
  const [recLoading, setRecLoading] = useState(false);

  if (ctl.error) {
    return (
      <LoadError
        text={scope === "me" ? "Could not load your email settings." : "Could not load the default for everyone."}
        onRetry={ctl.retry}
      />
    );
  }
  if (!form) return <FormSkeleton />;

  const choose = (key: string, d: Delivery) => ctl.update((f) => setDelivery(f, metas, key, d));
  const chooseAll = (d: Delivery) => {
    if (d === "DISABLED") setAskOff(true);
    else ctl.update((f) => setAll(f, metas, d));
  };

  const askRecommended = async () => {
    setRecLoading(true);
    try {
      const r = await qc.fetchQuery({ queryKey: EMAIL_KEYS.recommended(scope), queryFn: () => emailSettingsApi.recommended(scope) });
      setRec({ kinds: r.kinds, kept: keptOnNow(metas, r.kinds), summaries: summaryCount(metas, r.kinds) });
    } catch {
      toast.error("Could not load the recommended settings. Try again.");
    } finally {
      setRecLoading(false);
    }
  };

  // What the open schedule dialog edits
  const onSummary = summaryKeys(form, metas);
  const dialogKind = scheduleFor?.key ? metas.find((m) => m.key === scheduleFor.key) ?? null : null;
  const dialogValue = (() => {
    if (!scheduleFor) return DEFAULT_SCHEDULE;
    const k = form.kinds.find((x) => x.key === (scheduleFor.key ?? onSummary[0]));
    return k ? { frequency: k.frequency, everyHours: k.everyHours, timeOfDay: k.timeOfDay, weekdays: k.weekdays, sendWhenEmpty: k.sendWhenEmpty } : DEFAULT_SCHEDULE;
  })();
  const testKey = scope === "default" ? null : scheduleFor?.key ?? onSummary[0] ?? null;

  return (
    <div className="es-form space-y-4">
      {scope === "default" && (
        <p className="flex items-start gap-2.5 text-[0.8125rem] leading-5 text-muted-foreground">
          <Users className="mt-0.5 h-4 w-4 shrink-0 text-faint" aria-hidden />
          <span>
            Used for anyone who has not changed their own emails.{" "}
            <b className="font-medium text-foreground">{ctl.peopleOnDefault.toLocaleString("en-US")} {ctl.peopleOnDefault === 1 ? "person" : "people"}</b>{" "}
            {ctl.peopleOnDefault === 1 ? "uses" : "use"} this now. People can always change their own.
          </span>
        </p>
      )}

      <AllAtOnce form={form} metas={metas} onChoose={chooseAll} onSchedule={() => setScheduleFor({ key: null })} />

      <Card className="overflow-hidden">
        <section aria-label="Emails" className="es-groups">
          {groupKinds(metas).map((g) => (
            <div key={g.group}>
              <h2 className="es-group">{g.group}</h2>
              {g.kinds.map((m) => {
                const k = form.kinds.find((x) => x.key === m.key);
                return k ? <Row key={m.key} meta={m} choice={k} onChoose={(d) => choose(m.key, d)} onSchedule={() => setScheduleFor({ key: m.key })} /> : null;
              })}
            </div>
          ))}
          {metas.length === 0 && <p className="px-5 py-8 text-center text-[0.8125rem] text-muted-foreground">There are no emails to set here.</p>}
        </section>
      </Card>

      {scope === "me" && ctl.important.length > 0 && <AlwaysSent names={ctl.important.map((i) => i.name)} />}

      <div>
        <Button variant="ghost" size="sm" className="es-target -ml-2 text-primary hover:bg-[var(--acc-soft)]" loading={recLoading} onClick={askRecommended}>
          Use recommended settings
        </Button>
      </div>

      <ScheduleDialog
        open={!!scheduleFor}
        kind={dialogKind ? { key: dialogKind.key, name: dialogKind.name } : null}
        value={dialogValue}
        zone={form.zone}
        otherSummaries={scheduleFor?.key ? onSummary.filter((k) => k !== scheduleFor.key).length : 0}
        testKey={testKey}
        email={ctl.email}
        onApply={(value, opts) => {
          const key = scheduleFor?.key ?? null;
          ctl.update((f) => applySchedule(f, metas, key, value, opts));
          setScheduleFor(null);
        }}
        onClose={() => setScheduleFor(null)}
      />

      <ConfirmDialog
        open={askOff}
        icon={<BellOff />}
        tone="danger"
        title="Turn off all these emails?"
        text={turnOffText(offCount(form, metas), scope)}
        actionLabel="Turn off"
        danger
        onCancel={() => setAskOff(false)}
        onAction={() => {
          ctl.update((f) => setAll(f, metas, "DISABLED"));
          setAskOff(false);
        }}
      />

      <ConfirmDialog
        open={!!rec}
        icon={<ListChecks />}
        title="Use recommended settings?"
        text={recommendedText(rec?.kept ?? [], rec?.summaries ?? 0)}
        actionLabel="Use recommended"
        onCancel={() => setRec(null)}
        onAction={() => {
          const kinds = rec?.kinds ?? [];
          ctl.update((f) => fillRecommended(f, metas, kinds));
          setRec(null);
        }}
      />
    </div>
  );
}

/* ---------------------------------------------------------------- All emails at once */
function AllAtOnce({ form, metas, onChoose, onSchedule }: {
  form: FormState; metas: EmailKind[]; onChoose: (d: Delivery) => void; onSchedule: () => void;
}) {
  const lineId = useId();
  const editable = metas.filter((m) => !m.offForEveryone);
  if (!editable.length) return null;
  const allowed = DELIVERIES.filter((d) => editable.some((m) => m.allowed.includes(d)));
  const shared = sharedSchedule(form, metas);
  return (
    <Card className="es-all overflow-hidden">
      <section aria-label="All emails at once" className="es-row">
        <div>
          <h2 className="text-[0.9375rem] font-medium leading-6">All emails at once</h2>
          <p id={lineId} className="text-[0.8125rem] leading-5 text-muted-foreground" aria-live="polite">{summaryLine(countChoices(form, metas))}</p>
        </div>
        <ChoiceGroup label="All emails at once" value={allChoice(form, metas)} allowed={allowed} onChoose={onChoose} mode="all" describedBy={lineId} />
        <div>
          {shared.state === "none" ? (
            <Note>Then change any one below</Note>
          ) : shared.state === "same" ? (
            <ScheduleButton words={scheduleWords(shared.value)} label={`Change the schedule for all summaries: ${scheduleWords(shared.value)}`} onClick={onSchedule} />
          ) : (
            <ScheduleButton words="Use one schedule for all" label="Use one schedule for all summaries" onClick={onSchedule} />
          )}
        </div>
      </section>
    </Card>
  );
}

/* ---------------------------------------------------------------- one kind */
function Row({ meta, choice, onChoose, onSchedule }: { meta: EmailKind; choice: KindChoice; onChoose: (d: Delivery) => void; onSchedule: () => void }) {
  const descId = useId();
  if (meta.offForEveryone) {
    return (
      <div className="es-row">
        <Name meta={meta} descId={descId} />
        <p className="flex items-center gap-2 text-[0.8125rem] leading-5 text-muted-foreground">
          <Ban className="h-4 w-4 shrink-0 text-faint" aria-hidden /> Turned off for everyone
        </p>
        <div aria-hidden />
      </div>
    );
  }
  const words = choice.delivery === "CONSOLIDATED" ? scheduleWords(choice) : "";
  return (
    <div className="es-row">
      <Name meta={meta} descId={descId} />
      <ChoiceGroup label={meta.name} value={choice.delivery} allowed={meta.allowed} onChoose={onChoose} mode="row" describedBy={meta.description ? descId : undefined} />
      <div>
        {choice.delivery === "CONSOLIDATED" ? (
          <ScheduleButton words={words} label={`Change the schedule for ${meta.name}: ${words}`} onClick={onSchedule} />
        ) : (
          <Note>{choice.delivery === "IMMEDIATE" ? "One email each time" : "No emails"}</Note>
        )}
      </div>
    </div>
  );
}

function Name({ meta, descId }: { meta: EmailKind; descId: string }) {
  return (
    <div className="es-name">
      <p className="text-sm font-medium leading-5">{meta.name}</p>
      {meta.description && <p id={descId} className="mt-0.5 text-[0.8125rem] leading-5 text-muted-foreground">{meta.description}</p>}
    </div>
  );
}

/* ---------------------------------------------------------------- Always sent right away */
function AlwaysSent({ names }: { names: string[] }) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  return (
    <Card className="overflow-hidden">
      <section aria-label="Always sent right away">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => setOpen((o) => !o)}
          className="flex w-full items-center gap-3 px-5 py-3.5 text-left transition-colors duration-150 ease-out hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
        >
          <span className="grid h-8.5 w-8.5 shrink-0 place-items-center rounded-[10px] bg-warning-soft text-warning" aria-hidden>
            <Lock className="h-4 w-4" />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-medium leading-5">Always sent right away</span>
            <span className="block text-[0.8125rem] leading-5 text-muted-foreground">{importantLine(names.length)}</span>
          </span>
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg text-muted-foreground" aria-hidden>
            <ChevronDown className={cn("h-4 w-4 transition-transform duration-150 ease-out", open && "rotate-180")} />
          </span>
          <span className="sr-only">{open ? "Hide the list" : "Show the list"}</span>
        </button>
        <ul id={listId} hidden={!open} className="es-always-list text-[0.8125rem] leading-5 text-muted-foreground">
          {names.map((n) => <li key={n} className="[overflow-wrap:anywhere]">{n}</li>)}
        </ul>
      </section>
    </Card>
  );
}

/* ---------------------------------------------------------------- states */
export function FormSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true" aria-label="Loading your email settings">
      <Skeleton className="h-[4.5rem] rounded-[14px]" />
      <Card className="space-y-2 p-4">
        {Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-12" />)}
      </Card>
    </div>
  );
}

export function LoadError({ text, onRetry }: { text: string; onRetry: () => void }) {
  return (
    <div role="alert" className="anim-fade rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--destructive)_25%,transparent)]">
      <p className="font-medium">{text}</p>
      <Button variant="outline" size="sm" className="es-target mt-3" onClick={onRetry}>Try again</Button>
    </div>
  );
}
