/* featureos:scheduled-reports-module@1.0.10 */
// Step 3, When (part 11): daily / weekly / monthly, the days, the time, and the next three send times as real dates
// (from the server, in the report's zone). A changed cadence carries its word into the name and the subject (part 63).
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { CalendarDays, ChevronDown, Clock } from "lucide-react";
import { Button, Input, Select, Skeleton, type SelectOption } from "@/components/ui";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { CADENCE_WORD, CADENCES, type Cadence, type NextRun, type ReportDefinition, type ReportOptions } from "@/lib/reports";
import {
  cadenceHint, clock12, coversLabel, monthDayNote, ordinal, parseTypedTime, QUARTERS, QUICK_TIMES, timeParts, timeString, WEEKDAYS,
} from "@/lib/reportsSchedule";
import { FieldError, Note, RadioSeg } from "../common";

const DAYS_OF_MONTH: SelectOption[] = Array.from({ length: 31 }, (_, i) => ({ value: String(i + 1), label: `The ${ordinal(i + 1)}` }));

export function StepWhen({ def, update, onCadence, notice, options, nextRuns, nextLoading, errors }: {
  def: ReportDefinition;
  update: (fn: (d: ReportDefinition) => ReportDefinition) => void;
  onCadence: (c: Cadence) => void;
  notice: string | null;
  options: ReportOptions;
  nextRuns: NextRun[] | null;
  nextLoading: boolean;
  errors: Record<string, string>;
}) {
  const s = def.schedule;
  const setSchedule = (patch: Partial<ReportDefinition["schedule"]>) => update((d) => ({ ...d, schedule: { ...d.schedule, ...patch } }));
  const flipDay = (n: number) => setSchedule({ weekdays: s.weekdays.includes(n) ? s.weekdays.filter((d) => d !== n) : [...s.weekdays, n].sort((a, b) => a - b) });
  const dayNote = s.cadence === "monthly" ? monthDayNote(s.month_day) : null;

  return (
    <>
      <div>
        <p id="rp-cad-l" className="mb-2 text-[0.8125rem] font-medium">How often</p>
        <RadioSeg labelledBy="rp-cad-l" value={s.cadence} onChange={onCadence} options={CADENCES.map((c) => ({ value: c, label: CADENCE_WORD[c] }))} />
        <p className="mt-1.5 text-[0.8125rem] leading-5 text-muted-foreground">{cadenceHint(s.cadence)}</p>
        {notice && <Note live>{notice}</Note>}
      </div>

      {s.cadence !== "monthly" ? (
        <div id="rp-schedule-weekdays" tabIndex={-1}>
          <p id="rp-day-l" className="mb-2 text-[0.8125rem] font-medium">{s.cadence === "daily" ? "On these days" : "Which day"}</p>
          {s.cadence === "daily" ? (
            <div className="rp-days" role="group" aria-labelledby="rp-day-l">
              {WEEKDAYS.map((d) => (
                <button key={d.n} type="button" aria-pressed={s.weekdays.includes(d.n)} aria-label={d.long} onClick={() => flipDay(d.n)}>{d.short}</button>
              ))}
            </div>
          ) : (
            <WeekdayRadio value={s.weekdays[0] ?? 1} onChange={(n) => setSchedule({ weekdays: [n] })} />
          )}
          {s.cadence === "daily" && (
            <p className="mt-1.5 text-[0.8125rem] text-muted-foreground">
              <button type="button" className="rp-linkbtn" onClick={() => setSchedule({ weekdays: [1, 2, 3, 4, 5] })}>Weekdays</button>
              <span className="text-faint"> · </span>
              <button type="button" className="rp-linkbtn" onClick={() => setSchedule({ weekdays: [1, 2, 3, 4, 5, 6, 7] })}>Every day</button>
            </p>
          )}
          <FieldError text={errors["schedule.weekdays"]} />
        </div>
      ) : (
        <div>
          <label htmlFor="rp-schedule-month_day" className="mb-2 block text-[0.8125rem] font-medium">Day of the month</label>
          <Select id="rp-schedule-month_day" value={String(s.month_day)} options={DAYS_OF_MONTH} onChange={(v) => setSchedule({ month_day: Number(v) })} className="rp-target w-44" />
          {dayNote && <Note>{dayNote}</Note>}
          <FieldError text={errors["schedule.month_day"]} />
        </div>
      )}

      <div>
        <p id="rp-time-l" className="mb-2 text-[0.8125rem] font-medium">Time</p>
        <TimeField value={s.time} onChange={(time) => setSchedule({ time })} labelledBy="rp-time-l" />
        <p className="mt-1.5 text-[0.8125rem] leading-5 text-muted-foreground">
          In {options.zone_label}, the time zone of {options.role === "developer" ? "your workspace" : options.product}. Daylight saving is followed.
        </p>
        <FieldError text={errors["schedule.time"]} />
        <FieldError text={errors["schedule.zone"]} />
      </div>

      {/* Next 3 emails: always three rows, so the list shows the count it names (part 35) */}
      <div className="rp-next" aria-live="polite">
        <p className="flex items-center gap-2 text-[0.8125rem] font-medium"><CalendarDays className="h-4 w-4 text-primary" aria-hidden /> Next 3 emails</p>
        <ol aria-busy={nextLoading && !nextRuns}>
          {nextRuns && nextRuns.length
            ? nextRuns.slice(0, 3).map((r) => (
              <li key={r.at}>
                <b className="font-medium">{r.display}</b>
                <span className="text-muted-foreground">{coversLabel(s.cadence, r.at, s.zone) ?? ""}</span>
              </li>
            ))
            : nextLoading
              ? Array.from({ length: 3 }, (_, i) => <li key={i}><Skeleton className="h-5 w-full" /></li>)
              : <li className="text-muted-foreground">The dates show once the schedule is complete.</li>}
        </ol>
      </div>
    </>
  );
}

function WeekdayRadio({ value, onChange }: { value: number; onChange: (n: number) => void }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = value - 1;
    const to = e.key === "ArrowRight" || e.key === "ArrowDown" ? (i + 1) % 7 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? (i + 6) % 7
      : e.key === "Home" ? 0 : e.key === "End" ? 6 : -1;
    if (to < 0) return;
    e.preventDefault();
    onChange(to + 1);
    refs.current[to]?.focus();
  };
  return (
    <div className="rp-days" role="radiogroup" aria-labelledby="rp-day-l" onKeyDown={onKeyDown}>
      {WEEKDAYS.map((d, i) => (
        <button key={d.n} ref={(el) => { refs.current[i] = el; }} type="button" role="radio" aria-checked={value === d.n} aria-label={d.long}
          tabIndex={value === d.n ? 0 : -1} onClick={() => onChange(d.n)}>{d.short}</button>
      ))}
    </div>
  );
}

/**
 * The time box: a field to type a time ("9:30 AM" or "21:30"), AM / PM, an hour grid, the four quarters, three quick
 * picks and Done with "Sends at …" beside it. It opens over the content, so the page does not move.
 */
function TimeField({ value, onChange, labelledBy }: { value: string; onChange: (t: string) => void; labelledBy: string }) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState(clock12(value));
  const [typedMsg, setTypedMsg] = useState<{ error?: string; note?: string } | null>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const id = useId();
  const { hour, minute } = timeParts(value);
  const pm = hour >= 12;

  useEffect(() => setTyped(clock12(value)), [value]);
  const close = (focus = true) => {
    setOpen(false);
    setTypedMsg(null);
    if (focus) btn.current?.focus({ preventScroll: true });
  };
  useEscape(open, ESC_RANK.panel, () => close());
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!pop.current?.contains(t) && !btn.current?.contains(t)) close(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [open]);

  const applyTyped = () => {
    const r = parseTypedTime(typed);
    if (!r.ok) {
      setTypedMsg({ error: r.error });
      return false;
    }
    setTypedMsg(r.note ? { note: r.note } : null);
    onChange(r.time);
    return true;
  };

  return (
    <div className="rp-time">
      <button ref={btn} id="rp-schedule-time" type="button" className="rp-time-btn" aria-haspopup="dialog" aria-expanded={open}
        aria-labelledby={`${labelledBy} ${id}-val`} onClick={() => (open ? close() : setOpen(true))}>
        <Clock className="h-4 w-4 text-faint" aria-hidden />
        <span id={`${id}-val`} className="tabular flex-1 font-medium">{clock12(value)}</span>
        <ChevronDown className="h-4 w-4 text-faint" aria-hidden />
      </button>
      {open && (
        <div ref={pop} className="rp-time-pop" role="dialog" aria-label="Choose the time">
          <label htmlFor={`${id}-typed`} className="mb-1.5 block text-[0.78125rem] font-medium text-muted-foreground">Type a time</label>
          <div className="flex gap-2">
            <Input id={`${id}-typed`} autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} className="rp-target"
              aria-invalid={!!typedMsg?.error} aria-describedby={`${id}-msg`}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); if (applyTyped()) close(); } }}
              onBlur={() => typed !== clock12(value) && applyTyped()} />
          </div>
          <div id={`${id}-msg`} aria-live="polite">
            {typedMsg?.error && <FieldError text={typedMsg.error} />}
            {typedMsg?.note && <p className="mt-1.5 text-[0.8125rem] text-muted-foreground">{typedMsg.note}</p>}
          </div>

          <div className="mt-3 flex items-center justify-between gap-2">
            <span className="text-[0.78125rem] font-medium text-muted-foreground">Hour</span>
            <RadioSeg label="AM or PM" value={pm ? "PM" : "AM"} onChange={(h) => onChange(timeString((hour % 12) + (h === "PM" ? 12 : 0), minute))}
              options={[{ value: "AM", label: "AM" }, { value: "PM", label: "PM" }]} />
          </div>
          <Cells label="Hour" cols="rp-hours" items={[12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]} value={hour % 12 || 12}
            text={(h) => String(h)} aria={(h) => `${h} ${pm ? "PM" : "AM"}`}
            onPick={(h) => onChange(timeString((h % 12) + (pm ? 12 : 0), minute))} />
          <p className="mb-1.5 mt-3 text-[0.78125rem] font-medium text-muted-foreground">Minutes</p>
          <Cells label="Minutes" cols="rp-quarters" items={[...QUARTERS]} value={minute} text={(m) => `:${String(m).padStart(2, "0")}`}
            aria={(m) => `${m} minutes past`} onPick={(m) => onChange(timeString(hour, m))} />

          <p className="mb-1.5 mt-3 text-[0.78125rem] font-medium text-muted-foreground">Quick picks</p>
          <div className="flex flex-wrap gap-1.5">
            {QUICK_TIMES.map((t) => (
              <button key={t} type="button" className="rp-cell px-2.5" aria-pressed={value === t} onClick={() => onChange(t)}>{clock12(t)}</button>
            ))}
          </div>
          <div className="mt-4 flex items-center justify-between gap-2 border-t border-border pt-3">
            <span className="text-[0.8125rem] text-muted-foreground">Sends at <b className="tabular font-medium text-foreground">{clock12(value)}</b></span>
            <Button size="sm" className="rp-target" onClick={() => close()}>Done</Button>
          </div>
        </div>
      )}
    </div>
  );
}

function Cells({ label, cols, items, value, text, aria, onPick }: {
  label: string;
  cols: string;
  items: number[];
  value: number;
  text: (n: number) => string;
  aria: (n: number) => string;
  onPick: (n: number) => void;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const at = Math.max(0, items.indexOf(value));
  const perRow = cols === "rp-hours" ? 6 : 4;
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const n = items.length;
    const to = e.key === "ArrowRight" ? (at + 1) % n : e.key === "ArrowLeft" ? (at - 1 + n) % n
      : e.key === "ArrowDown" ? (at + perRow) % n : e.key === "ArrowUp" ? (at - perRow + n) % n
        : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    if (to < 0) return;
    e.preventDefault();
    onPick(items[to]!);
    refs.current[to]?.focus();
  };
  return (
    <div className={cols} role="radiogroup" aria-label={label} onKeyDown={onKeyDown}>
      {items.map((n, i) => (
        <button key={n} ref={(el) => { refs.current[i] = el; }} type="button" role="radio" className="rp-cell"
          aria-checked={n === value} aria-label={aria(n)} tabIndex={i === at ? 0 : -1} onClick={() => onPick(n)}>
          {text(n)}
        </button>
      ))}
    </div>
  );
}
