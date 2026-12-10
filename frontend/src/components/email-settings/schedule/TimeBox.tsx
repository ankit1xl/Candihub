/* featureos:mail-summary@1.0.0 */
// The time box (Appendix C): the chosen time large, AM/PM on the right, a 6 × 2 grid of hours (12, 1 … 11) and four
// minute buttons. The time is kept as hour and minute numbers: choosing AM or PM keeps the hour, choosing an hour keeps
// AM or PM, 12 AM is 0 and 12 PM is 12.
import { useId } from "react";
import { MINUTES } from "@/lib/emailSettings";
import { clock, partsOf, timeOf } from "@/lib/emailSchedule";
import { useRadioGroup } from "./parts";

const HOURS_12 = [12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11] as const;
const HALVES = ["AM", "PM"] as const;

export function TimeBox({ value, onChange, labelId }: { value: string; onChange: (timeOfDay: string) => void; labelId: string }) {
  const id = useId();
  const { hour, minute } = partsOf(value);
  const pm = hour >= 12;
  const shown = hour % 12 || 12;

  const half = useRadioGroup(HALVES, pm ? "PM" : "AM", (h) => onChange(timeOf(h === "PM" ? (hour % 12) + 12 : hour % 12, minute)));
  const hours = useRadioGroup(HOURS_12, shown as (typeof HOURS_12)[number], (h) => onChange(timeOf((h % 12) + (pm ? 12 : 0), minute)), 6);
  const minutes = useRadioGroup(MINUTES, minute as (typeof MINUTES)[number], (m) => onChange(timeOf(hour, m)));

  return (
    <div className="sd-time" role="group" aria-labelledby={labelId}>
      <div className="sd-time-top">
        {/* Announced when it changes */}
        <output className="sd-time-big" aria-live="polite" aria-atomic="true">
          {clock(value)}
        </output>
        <div className="sd-seg" role="radiogroup" aria-label="AM or PM">
          {HALVES.map((h, i) => (
            <button key={h} className="sd-seg-btn sd-focus" {...half(h, i)}>{h}</button>
          ))}
        </div>
      </div>
      <div className="sd-time-row">
        <span id={`${id}-h`} className="sd-row-label">Hour</span>
        <div className="sd-cells" data-cols="6" role="radiogroup" aria-labelledby={`${id}-h`}>
          {HOURS_12.map((h, i) => (
            <button key={h} className="sd-cell sd-focus" aria-label={`${h} ${pm ? "PM" : "AM"}`} {...hours(h, i)}>{h}</button>
          ))}
        </div>
      </div>
      <div className="sd-time-row">
        <span id={`${id}-m`} className="sd-row-label">Minutes</span>
        <div className="sd-cells" data-cols="4" role="radiogroup" aria-labelledby={`${id}-m`}>
          {MINUTES.map((m, i) => (
            <button key={m} className="sd-cell sd-focus" aria-label={`${m} minutes`} {...minutes(m, i)}>{String(m).padStart(2, "0")}</button>
          ))}
        </div>
      </div>
    </div>
  );
}
