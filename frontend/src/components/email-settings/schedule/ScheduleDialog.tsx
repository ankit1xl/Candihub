/* featureos:mail-summary@1.0.0 */
// The summary schedule dialog (§6.3, Appendix C): how often, the pickers, the time zone, the next three summaries and
// the switches. The time zone view and the test view replace its content; Escape and the back arrow go back first,
// Escape on the schedule itself cancels. Set schedule puts the result in the form; storing happens with Save changes.
import { useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { CalendarDays, ChevronRight, Clock, Globe, RefreshCw, Send, Sun } from "lucide-react";
import { Button } from "@/components/ui";
import { cn } from "@/lib/utils";
import { EVERY_HOURS, type Frequency, type ScheduleValue, type TestRequest } from "@/lib/emailSettings";
import { canonicalZone, clock, knownZone, nextRuns, runLabel, timeOf, zoneInfo } from "@/lib/emailSchedule";
import { Shell, Header } from "./Shell";
import { Section, SwitchRow, useNow, useRadioGroup } from "./parts";
import { TimeBox } from "./TimeBox";
import { ZoneView } from "./ZoneView";
import { TestView } from "./TestView";

export interface ScheduleDialogProps {
  open: boolean;
  /** null = "Schedule for all summaries". */
  kind: { key: string; name: string } | null;
  value: ScheduleValue;
  zone: string;
  /** Other kinds on Summary; 0 hides "Use for my other summaries too". */
  otherSummaries: number;
  /** The kind "Send me a test" uses; null hides the test button. */
  testKey: string | null;
  /** "Send to {email}" */
  email: string;
  onApply: (value: ScheduleValue, opts: { zone: string; applyToOthers: boolean }) => void;
  onClose: () => void;
}

const FREQUENCIES: { value: Frequency; name: string; line: string; icon: ReactNode }[] = [
  { value: "HOURLY", name: "Every hour", line: "On the hour", icon: <Clock /> },
  { value: "EVERY_N_HOURS", name: "Every few hours", line: "A few times a day", icon: <RefreshCw /> },
  { value: "DAILY", name: "Daily", line: "Once a day", icon: <Sun /> },
  { value: "WEEKLY", name: "Weekly", line: "On the days you pick", icon: <CalendarDays /> },
];
// A disabled button still says what it is: muted, not faded (4.5:1 in both themes).
const READABLE_DISABLED = "disabled:opacity-100 disabled:bg-muted disabled:text-muted-foreground disabled:shadow-none";
const FREQUENCY_VALUES = FREQUENCIES.map((f) => f.value);
const DAYS = [
  { n: 1, short: "Mon", name: "Monday" }, { n: 2, short: "Tue", name: "Tuesday" }, { n: 3, short: "Wed", name: "Wednesday" },
  { n: 4, short: "Thu", name: "Thursday" }, { n: 5, short: "Fri", name: "Friday" }, { n: 6, short: "Sat", name: "Saturday" },
  { n: 7, short: "Sun", name: "Sunday" },
] as const;

export function ScheduleDialog(props: ScheduleDialogProps) {
  if (!props.open) return null;
  // Mounted only while open: every opening starts from the values passed in.
  return <ScheduleDialogBody {...props} />;
}

type View = "main" | "zone" | "test";

function ScheduleDialogBody({ kind, value, zone: zoneIn, otherSummaries, testKey, email, onApply, onClose }: ScheduleDialogProps) {
  const id = useId();
  const titleId = `${id}-title`, subtitleId = `${id}-sub`;
  const [draft, setDraft] = useState<ScheduleValue>(() => ({ ...value, weekdays: [...new Set(value.weekdays)].sort((a, b) => a - b) }));
  const [zone, setZone] = useState(() => (knownZone(zoneIn) ? canonicalZone(zoneIn) : "UTC"));
  const [applyToOthers, setApplyToOthers] = useState(false);
  const [view, setView] = useState<View>("main");
  const now = useNow();

  // Coming back to the schedule: the same scroll position, and the focus on the control that left it.
  const body = useRef<HTMLDivElement>(null);
  const zoneButton = useRef<HTMLButtonElement>(null);
  const testButton = useRef<HTMLButtonElement>(null);
  const saved = useRef<{ scroll: number; focus: "zone" | "test" | null }>({ scroll: 0, focus: null });
  useLayoutEffect(() => {
    if (view !== "main" || !saved.current.focus) return;
    if (body.current) body.current.scrollTop = saved.current.scroll;
    (saved.current.focus === "zone" ? zoneButton : testButton).current?.focus({ preventScroll: true });
    saved.current.focus = null;
  }, [view]);
  const leave = (to: "zone" | "test") => {
    saved.current = { scroll: body.current?.scrollTop ?? 0, focus: to };
    setView(to);
  };
  const back = () => setView("main");

  const noDay = draft.frequency === "WEEKLY" && draft.weekdays.length === 0;
  const set = (patch: Partial<ScheduleValue>) => setDraft((d) => ({ ...d, ...patch }));
  const toggleDay = (n: number) =>
    setDraft((d) => ({ ...d, weekdays: d.weekdays.includes(n) ? d.weekdays.filter((x) => x !== n) : [...d.weekdays, n].sort((a, b) => a - b) }));

  const minute = Math.floor(now.getTime() / 60_000);
  const runs = useMemo(() => {
    const at = new Date(minute * 60_000);
    return nextRuns(draft, zone, at, 3).map((d) => runLabel(d, zone, at));
  }, [draft, zone, minute]);
  const info = useMemo(() => zoneInfo(zone, new Date(minute * 60_000)), [zone, minute]);

  const cancel = () => onClose();
  const apply = () => {
    if (noDay) return;
    onApply({ ...draft, weekdays: [...draft.weekdays] }, { zone, applyToOthers: !!kind && otherSummaries > 0 && applyToOthers });
    onClose();
  };
  const testBody: TestRequest = useMemo(() => ({ ...draft, timeZone: zone }), [draft, zone]);

  const freq = useRadioGroup(FREQUENCY_VALUES, draft.frequency, (f) => set({ frequency: f }), 2);
  const every = useRadioGroup(EVERY_HOURS, draft.everyHours as (typeof EVERY_HOURS)[number], (n) => set({ everyHours: n }));

  return (
    <Shell
      labelledBy={titleId}
      describedBy={view === "main" ? subtitleId : undefined}
      onEscape={view === "main" ? cancel : back}
      onDismiss={cancel}
      view={view}
    >
      {view === "zone" ? (
        <div className="sd-view" key="zone">
          <ZoneView
            value={zone}
            titleId={titleId}
            onBack={back}
            onClose={cancel}
            onPick={(z) => {
              setZone(z);
              back();
            }}
          />
        </div>
      ) : view === "test" && testKey ? (
        <div className="sd-view" key="test">
          <TestView kindKey={testKey} body={testBody} email={email} titleId={titleId} onBack={back} onClose={cancel} />
        </div>
      ) : (
        <div className="sd-view" key="main" data-still>
          <Header
            icon={<Clock />}
            title={kind ? "Summary schedule" : "Schedule for all summaries"}
            subtitle={kind ? kind.name : "Every email you set to Summary"}
            titleId={titleId}
            subtitleId={subtitleId}
            onClose={cancel}
          />
          <div ref={body} className="sd-body">
            <div className="sd-grid">
              <div className="sd-left">
                <Section label="How often" labelId={`${id}-freq`}>
                  <div className="sd-cards" role="radiogroup" aria-labelledby={`${id}-freq`}>
                    {FREQUENCIES.map((f, i) => (
                      <button key={f.value} className="sd-card sd-focus" {...freq(f.value, i)}>
                        <span className="sd-card-icon" aria-hidden>{f.icon}</span>
                        <span className="min-w-0">
                          <span className="sd-card-name">{f.name}</span>
                          <span className="sd-card-line">{f.line}</span>
                        </span>
                      </button>
                    ))}
                  </div>
                  {draft.frequency === "HOURLY" && (
                    <p className="sd-note mt-3">
                      One summary at the start of every hour.{!draft.sendWhenEmpty && " If nothing happened in that hour, no email is sent."}
                    </p>
                  )}
                </Section>

                {draft.frequency === "EVERY_N_HOURS" && (
                  <Section label="How many hours apart" labelId={`${id}-every`}>
                    <div className="sd-chips" role="radiogroup" aria-labelledby={`${id}-every`}>
                      {EVERY_HOURS.map((n, i) => (
                        <button key={n} className="sd-chip sd-focus" aria-label={`${n} hours`} {...every(n, i)}>{n}</button>
                      ))}
                    </div>
                    <p id={`${id}-at`} className="sd-label mb-0 mt-4">Sent at</p>
                    <ul className="sd-badges" aria-labelledby={`${id}-at`}>
                      {Array.from({ length: 24 }, (_, h) => h).filter((h) => h % draft.everyHours === 0).map((h) => (
                        <li key={h} className="sd-badge">{clock(timeOf(h, 0))}</li>
                      ))}
                    </ul>
                  </Section>
                )}

                {draft.frequency === "WEEKLY" && (
                  <Section
                    label="Days"
                    labelId={`${id}-days`}
                    aside={
                      <div className="sd-links">
                        <button type="button" className="sd-link sd-focus" onClick={() => set({ weekdays: [1, 2, 3, 4, 5] })}>Weekdays</button>
                        <span aria-hidden className="text-faint">·</span>
                        <button type="button" className="sd-link sd-focus" onClick={() => set({ weekdays: [1, 2, 3, 4, 5, 6, 7] })}>Every day</button>
                      </div>
                    }
                  >
                    <div className="sd-days" role="group" aria-labelledby={`${id}-days`} aria-describedby={noDay ? `${id}-days-err` : undefined}>
                      {DAYS.map((d) => (
                        <button
                          key={d.n}
                          type="button"
                          className="sd-day sd-focus"
                          aria-pressed={draft.weekdays.includes(d.n)}
                          aria-label={d.name}
                          onClick={() => toggleDay(d.n)}
                        >
                          {d.short}
                        </button>
                      ))}
                    </div>
                    {noDay && <p id={`${id}-days-err`} className="sd-error" role="alert">Choose at least one day.</p>}
                  </Section>
                )}

                {(draft.frequency === "DAILY" || draft.frequency === "WEEKLY") && (
                  <Section label="Time" labelId={`${id}-time`}>
                    <TimeBox value={draft.timeOfDay} onChange={(t) => set({ timeOfDay: t })} labelId={`${id}-time`} />
                  </Section>
                )}
              </div>

              <div className="sd-right">
                <section aria-labelledby={`${id}-zone`}>
                  <h3 id={`${id}-zone`} className="sd-label">Time zone</h3>
                  <button
                    ref={zoneButton}
                    type="button"
                    className="sd-zone-btn sd-focus"
                    aria-label={`Time zone: ${info.city}, ${info.offset}, ${info.time} now. Change the time zone`}
                    onClick={() => leave("zone")}
                  >
                    <Globe aria-hidden />
                    <span className="min-w-0 flex-1">
                      <span className="sd-zone-city">{info.city}</span>
                      <span className="sd-zone-meta">{info.offset} · {info.time} now</span>
                    </span>
                    <ChevronRight aria-hidden />
                  </button>
                </section>

                <section aria-labelledby={`${id}-next`}>
                  <h3 id={`${id}-next`} className="sd-label">Next summaries</h3>
                  {noDay ? (
                    <p className="sd-note">Choose a day to see the dates.</p>
                  ) : (
                    <ol className="sd-runs">
                      {runs.map((r, i) => (
                        <li key={i} className="sd-run"><span className="sd-dot" aria-hidden />{r}</li>
                      ))}
                    </ol>
                  )}
                </section>

                <div className="sd-divider" />
                <SwitchRow
                  label="Send even when nothing happened"
                  hint="You get an email that says 0."
                  checked={draft.sendWhenEmpty}
                  onChange={(v) => set({ sendWhenEmpty: v })}
                />
                {kind && otherSummaries > 0 && (
                  <SwitchRow
                    label="Use for my other summaries too"
                    hint={otherSummaries === 1 ? "1 other email" : `${otherSummaries} other emails`}
                    checked={applyToOthers}
                    onChange={setApplyToOthers}
                  />
                )}
              </div>
            </div>
          </div>
          <div className="sd-foot">
            {testKey && (
              <Button ref={testButton} variant="ghost" className={cn("sd-btn -ml-2 text-[var(--acc-ink)]", READABLE_DISABLED)} disabled={noDay} onClick={() => leave("test")}>
                <Send aria-hidden />
                Send me a test
              </Button>
            )}
            <div className="sd-foot-main">
              <Button variant="outline" className="sd-btn" onClick={cancel}>Cancel</Button>
              <Button className={cn("sd-btn", READABLE_DISABLED)} disabled={noDay} onClick={apply}>Set schedule</Button>
            </div>
          </div>
        </div>
      )}
    </Shell>
  );
}
