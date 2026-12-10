/* featureos:mail-summary@1.0.0 */
// Small parts of the schedule dialog: radio groups with arrow keys, the switch rows.
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/** The current time, updated at the start of every minute (for "3:42 PM now" and the next runs). */
export function useNow(): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    let timer: number;
    const tick = () => {
      const d = new Date();
      setNow(d);
      timer = window.setTimeout(tick, 60_000 - (d.getTime() % 60_000) + 50);
    };
    timer = window.setTimeout(tick, 60_000 - (Date.now() % 60_000) + 50);
    return () => window.clearTimeout(timer);
  }, []);
  return now;
}

/**
 * A radio group with a roving tab stop: Tab reaches the chosen option, arrow keys move and choose (in a grid, up and
 * down move by a row), Home and End go to the ends. Focus follows the choice, so it is never lost.
 */
export function useRadioGroup<T>(options: readonly T[], value: T, onChange: (v: T) => void, columns = options.length) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const chosen = options.indexOf(value);
  const choose = (i: number) => {
    const n = options.length;
    const k = ((i % n) + n) % n;
    if (options[k] !== value) onChange(options[k]);
    refs.current[k]?.focus();
  };
  return (option: T, i: number) => ({
    ref: (el: HTMLButtonElement | null) => { refs.current[i] = el; },
    type: "button" as const,
    role: "radio",
    "aria-checked": option === value,
    tabIndex: i === (chosen < 0 ? 0 : chosen) ? 0 : -1,
    onClick: () => choose(i),
    onKeyDown: (e: KeyboardEvent<HTMLButtonElement>) => {
      const rowStep = columns < options.length ? columns : 1;
      const step: Record<string, number> = {
        ArrowRight: 1, ArrowLeft: -1, ArrowDown: rowStep, ArrowUp: -rowStep,
      };
      if (e.key in step) {
        e.preventDefault();
        let next = i + step[e.key];
        // In a grid, up and down stop at the edges instead of wrapping into another column.
        if (rowStep > 1 && (next < 0 || next >= options.length)) next = i;
        choose(next);
      } else if (e.key === "Home") {
        e.preventDefault();
        choose(0);
      } else if (e.key === "End") {
        e.preventDefault();
        choose(options.length - 1);
      }
    },
  });
}

/** A labelled section of the left column. */
export function Section({ label, labelId, children, aside }: { label: string; labelId: string; children: ReactNode; aside?: ReactNode }) {
  return (
    <section aria-labelledby={labelId}>
      {aside ? (
        <div className="sd-days-head">
          <h3 id={labelId} className="sd-label">{label}</h3>
          {aside}
        </div>
      ) : (
        <h3 id={labelId} className="sd-label">{label}</h3>
      )}
      {children}
    </section>
  );
}

/** A switch with a bold label and a muted line under it; the label and the line are clickable too. */
export function SwitchRow({ label, hint, checked, onChange }: { label: string; hint: ReactNode; checked: boolean; onChange: (v: boolean) => void }) {
  const id = useId();
  return (
    <div className="sd-switch-row">
      <label htmlFor={`${id}-sw`} className="sd-switch-text">
        <span id={`${id}-label`} className="sd-switch-label">{label}</span>
        <span id={`${id}-hint`} className="sd-switch-hint">{hint}</span>
      </label>
      <button
        id={`${id}-sw`}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={`${id}-label`}
        aria-describedby={`${id}-hint`}
        className={cn("sd-switch sd-focus")}
        onClick={() => onChange(!checked)}
      />
    </div>
  );
}
