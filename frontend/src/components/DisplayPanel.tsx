/* featureos:global-header@1.0.0 */
import { useRef, useState, type KeyboardEvent, type RefObject } from "react";
import { toast } from "sonner";
import { Moon, Plus, Sun } from "lucide-react";
import { cn } from "@/lib/utils";
import { useDisplay } from "@/lib/displayContext";
import {
  ACCENTS, accentFor, accentLabel, DENSITY_LABEL, pushRecentColour, readabilityWarning, SIZE_LABEL, type Density, type Size, type Theme,
} from "@/lib/display";
import { ColourPicker } from "./ColourPicker";

function Group({ label, value, children }: { label: string; value: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="mb-2 flex items-baseline justify-between gap-3">
        <b className="text-[0.8125rem] font-medium">{label}</b>
        <span className="font-mono text-[0.6875rem] text-faint">{value}</span>
      </p>
      {children}
    </div>
  );
}

const option = "rounded-[10px] border transition-[border-color,box-shadow,background-color] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary";
const pressed = (on: boolean) => (on ? "border-[var(--acc)] shadow-[0_0_0_3px_var(--acc-soft)]" : "border-border hover:border-input");

/** Display settings: every choice applies at once and is saved on this device. */
export function DisplayPanel({ pickerRef }: { pickerRef: RefObject<HTMLDivElement | null> }) {
  const { display, update, reset, preview } = useDisplay();
  const [picking, setPicking] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const customSwatch = useRef<HTMLButtonElement>(null);
  const radios = useRef<(HTMLButtonElement | null)[]>([]);
  const theme = display.theme;
  const current = accentFor(display, theme);
  const customSet = !!display.custom;
  const warning = display.accent === "custom" && display.custom ? readabilityWarning(display.custom, theme) : null;

  const closePicker = (restore: boolean) => {
    if (restore) preview(null);
    setPicking(false);
    window.setTimeout(() => customSwatch.current?.focus({ preventScroll: true }), 0);
  };

  // Arrow keys move between swatches and select as they go, except the custom swatch, which they only focus.
  const onRadioKey = (e: KeyboardEvent, i: number) => {
    const dir = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!dir) return;
    e.preventDefault();
    const count = ACCENTS.length + 1;
    const next = (i + dir + count) % count;
    radios.current[next]?.focus();
    if (next < ACCENTS.length) update({ accent: ACCENTS[next]!.name });
  };
  const checkedIndex = display.accent === "custom" ? ACCENTS.length : ACCENTS.findIndex((a) => a.name === display.accent);

  return (
    <div ref={panel} className="flex min-h-0 flex-1 flex-col">
      <div className="px-4 pb-3 pt-4">
        <h2 className="text-base font-medium leading-6">Display</h2>
        <p className="text-xs text-faint">Saved on this device</p>
      </div>
      <div className="gh-pop-body gh-stagger flex flex-col gap-5 px-4 pb-4">
        <div style={{ ["--i" as string]: 0 }}>
          <Group label="Theme" value={theme}>
            <div role="group" aria-label="Theme" className="grid grid-cols-2 gap-2">
              {(["light", "dark"] as Theme[]).map((t) => (
                <button key={t} type="button" aria-pressed={theme === t} onClick={() => update({ theme: t })} className={cn(option, pressed(theme === t), "p-1.5 text-left")}>
                  <span className={cn("gh-mini", t === "light" ? "gh-mini-light" : "gh-mini-dark")} style={{ ["--sw" as string]: accentFor(display, t) }}>
                    <i className="mini-acc" />
                    <i />
                    <i style={{ width: "70%" }} />
                  </span>
                  <span className="mt-1.5 flex items-center gap-1.5 px-0.5 text-[0.8125rem]">
                    {t === "light" ? <Sun className="h-3.5 w-3.5 text-faint" /> : <Moon className="h-3.5 w-3.5 text-faint" />}
                    {t === "light" ? "Light" : "Dark"}
                  </span>
                </button>
              ))}
            </div>
          </Group>
        </div>

        <div style={{ ["--i" as string]: 1 }}>
          <Group label="Accent colour" value={`${ACCENTS.length + 1} options`}>
            <div role="radiogroup" aria-label="Accent colour" className="flex flex-wrap gap-2.5 px-0.5 py-1">
              {ACCENTS.map((a, i) => (
                <button
                  key={a.name}
                  ref={(el) => { radios.current[i] = el; }}
                  type="button"
                  role="radio"
                  aria-checked={display.accent === a.name}
                  aria-label={a.label}
                  title={a.label}
                  tabIndex={checkedIndex === i || (checkedIndex < 0 && i === 0) ? 0 : -1}
                  className="gh-sw focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-primary"
                  style={{ ["--sw" as string]: a[theme] }}
                  onClick={() => update({ accent: a.name })}
                  onKeyDown={(e) => onRadioKey(e, i)}
                />
              ))}
              <button
                ref={(el) => { radios.current[ACCENTS.length] = el; customSwatch.current = el; }}
                type="button"
                role="radio"
                aria-checked={display.accent === "custom"}
                aria-label="Custom colour"
                aria-haspopup="dialog"
                aria-expanded={picking}
                title="Custom colour"
                tabIndex={checkedIndex === ACCENTS.length ? 0 : -1}
                data-set={customSet}
                className="gh-sw custom focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-primary"
                style={customSet ? { ["--sw" as string]: display.custom! } : undefined}
                onClick={() => setPicking(true)}
                onKeyDown={(e) => onRadioKey(e, ACCENTS.length)}
              >
                {!customSet && <Plus />}
              </button>
            </div>
            <p className="mt-2 flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
              <span>Selected: <b className="font-medium text-foreground">{accentLabel(display)}</b></span>
              {display.accent === "custom" && (
                <button type="button" onClick={() => setPicking(true)} className="font-medium text-primary hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
                  Change
                </button>
              )}
            </p>
            {warning && <p className="mt-1 text-xs text-destructive">{warning}</p>}
          </Group>
        </div>

        <div style={{ ["--i" as string]: 2 }}>
          <Group label="Text size" value={SIZE_LABEL[display.size]}>
            <div role="group" aria-label="Text size" className="grid grid-cols-3 gap-1 rounded-[11px] bg-sunken p-1">
              {(["s", "m", "l"] as Size[]).map((s) => (
                <button
                  key={s}
                  type="button"
                  aria-pressed={display.size === s}
                  aria-label={SIZE_LABEL[s]}
                  title={SIZE_LABEL[s]}
                  onClick={() => update({ size: s })}
                  className={cn(
                    "flex h-12 flex-col items-center justify-center rounded-lg transition-[background-color,box-shadow,color] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
                    display.size === s ? "bg-panel text-foreground shadow-raise" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <span className={cn("font-medium leading-none", s === "s" ? "text-[0.8125rem]" : s === "m" ? "text-[0.9375rem]" : "text-[1.125rem]")}>Aa</span>
                  <span className="mt-1 font-mono text-[0.625rem] text-faint">{s.toUpperCase()}</span>
                </button>
              ))}
            </div>
          </Group>
        </div>

        <div style={{ ["--i" as string]: 3 }}>
          <Group label="Spacing" value={DENSITY_LABEL[display.density]}>
            <div role="group" aria-label="Spacing" className="grid grid-cols-3 gap-2">
              {(["compact", "default", "roomy"] as Density[]).map((d) => (
                <button key={d} type="button" aria-pressed={display.density === d} onClick={() => update({ density: d })} className={cn(option, pressed(display.density === d), "flex flex-col items-center gap-1.5 px-2 pb-2 pt-2.5 text-xs")}>
                  <span className="gh-dens w-full px-1.5 text-faint" style={{ gap: d === "compact" ? 2 : d === "default" ? 4 : 7 }}>
                    <i /><i /><i />
                  </span>
                  {DENSITY_LABEL[d]}
                </button>
              ))}
            </div>
          </Group>
        </div>
      </div>
      <div className="flex items-center justify-between gap-3 border-t border-border px-4 py-2.5 text-xs text-faint">
        <span>Only you see these choices</span>
        <button
          type="button"
          onClick={() => {
            if (picking) closePicker(false);
            reset();
          }}
          className="font-medium text-primary hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        >
          Reset to default
        </button>
      </div>
      {picking && (
        <ColourPicker
          initial={current}
          theme={theme}
          panel={panel}
          swatch={customSwatch}
          pickerRef={pickerRef}
          onPreview={(hex) => preview(hex)}
          onCancel={() => closePicker(true)}
          onChoose={(hex) => {
            pushRecentColour(hex);
            update({ accent: "custom", custom: hex });
            closePicker(false);
            toast.success("Custom colour saved");
          }}
        />
      )}
    </div>
  );
}
