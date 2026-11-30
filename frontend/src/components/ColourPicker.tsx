/* featureos:global-header@1.0.0 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type RefObject } from "react";
import { createPortal } from "react-dom";
import { CircleCheck, TriangleAlert } from "lucide-react";
import { cn } from "@/lib/utils";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { hexToHsv, hsvToHex, loadRecentColours, normalizeHex, pickerRows, readabilityWarning, tickColour, type Hsv, type Theme } from "@/lib/display";
import { Button } from "./ui";

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

interface Props {
  /** The colour in use when the picker opened (the preset's value if a preset is active). */
  initial: string;
  theme: Theme;
  /** Every drag, swatch click and valid code typed: shown on the whole page at once, not saved. */
  onPreview: (hex: string) => void;
  onChoose: (hex: string) => void;
  onCancel: () => void;
  /** The Display panel (the picker sits to its left when there is room) and the custom swatch (otherwise below it). */
  panel: RefObject<HTMLElement | null>;
  swatch: RefObject<HTMLElement | null>;
  pickerRef: RefObject<HTMLDivElement | null>;
}

function usePlacement(panel: RefObject<HTMLElement | null>, swatch: RefObject<HTMLElement | null>) {
  const [style, setStyle] = useState<CSSProperties | null>(null);
  const [sheet, setSheet] = useState(false);
  const measure = useCallback(() => {
    const vw = document.documentElement.clientWidth;
    const vh = window.innerHeight;
    if (vw < 640) {
      setSheet(true);
      setStyle({});
      return;
    }
    setSheet(false);
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    const width = Math.min(30 * rem, vw - 16);
    const p = panel.current?.getBoundingClientRect();
    const s = swatch.current?.getBoundingClientRect();
    if (p && p.left - 12 - width >= 8) {
      setStyle({ width, left: p.left - 12 - width, top: clamp(p.top, 8, Math.max(8, vh - 8 - 200)), maxHeight: vh - 16 });
    } else {
      const top = (s?.bottom ?? p?.top ?? 64) + 8;
      setStyle({ width, left: clamp((s?.right ?? vw) - width, 8, vw - 8 - width), top, maxHeight: Math.max(240, vh - top - 8) });
    }
  }, [panel, swatch]);
  useLayoutEffect(() => {
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [measure]);
  return { style, sheet };
}

export function ColourPicker({ initial, theme, onPreview, onChoose, onCancel, panel, swatch, pickerRef }: Props) {
  const start = normalizeHex(initial) ?? "#0C8276";
  const [hsv, setHsv] = useState<Hsv>(() => hexToHsv(start));
  const [hex, setHex] = useState(start);
  const [code, setCode] = useState(start);
  const [more, setMore] = useState(false);
  const [recent] = useState(loadRecentColours);
  const sv = useRef<HTMLDivElement>(null);
  const hue = useRef<HTMLDivElement>(null);
  const { style, sheet } = usePlacement(panel, swatch);
  const preview = useRef(onPreview);
  preview.current = onPreview;

  const show = useCallback((next: string, nextHsv?: Hsv) => {
    const h = normalizeHex(next)!;
    setHex(h);
    setCode(h);
    setHsv((cur) => {
      if (nextHsv) return nextHsv;
      const n = hexToHsv(h);
      return n.s === 0 || n.v === 0 ? { ...n, h: cur.h } : n; // greys keep the hue the person was on
    });
    preview.current(h);
  }, []);

  // Focus starts on the square
  useEffect(() => {
    const t = window.setTimeout(() => sv.current?.focus({ preventScroll: true }), 30);
    return () => clearTimeout(t);
  }, []);

  // Cancel on a click outside the picker and the Display panel
  useEffect(() => {
    const onDown = (e: globalThis.PointerEvent) => {
      const t = e.target as Node;
      if (pickerRef.current?.contains(t) || panel.current?.contains(t)) return;
      onCancel();
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [onCancel, panel, pickerRef]);

  useEscape(true, ESC_RANK.picker, onCancel);

  const fromHsv = (next: Hsv) => show(hsvToHex(next), next);

  const dragSv = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const move = (x: number, y: number) =>
      fromHsv({ h: hsv.h, s: clamp(((x - box.left) / box.width) * 100, 0, 100), v: clamp(100 - ((y - box.top) / box.height) * 100, 0, 100) });
    move(e.clientX, e.clientY);
    e.currentTarget.setPointerCapture(e.pointerId);
    const el = e.currentTarget;
    const onMove = (ev: globalThis.PointerEvent) => move(ev.clientX, ev.clientY);
    const stop = () => {
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", stop);
      el.removeEventListener("pointercancel", stop);
    };
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", stop);
    el.addEventListener("pointercancel", stop);
  };

  const dragHue = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    let cur = hsv;
    const move = (y: number) => {
      cur = { ...cur, h: clamp(((y - box.top) / box.height) * 360, 0, 359.9) };
      fromHsv(cur);
    };
    move(e.clientY);
    e.currentTarget.setPointerCapture(e.pointerId);
    const el = e.currentTarget;
    const onMove = (ev: globalThis.PointerEvent) => move(ev.clientY);
    const stop = () => {
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", stop);
      el.removeEventListener("pointercancel", stop);
    };
    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", stop);
    el.addEventListener("pointercancel", stop);
  };

  const svKey = (e: KeyboardEvent) => {
    const step = e.shiftKey ? 10 : 2;
    const d = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }[e.key];
    if (!d) return;
    e.preventDefault();
    fromHsv({ h: hsv.h, s: clamp(hsv.s + d[0]!, 0, 100), v: clamp(hsv.v + d[1]!, 0, 100) });
  };
  const hueKey = (e: KeyboardEvent) => {
    const step = e.shiftKey ? 20 : 4;
    const d = e.key === "ArrowUp" || e.key === "ArrowLeft" ? -step : e.key === "ArrowDown" || e.key === "ArrowRight" ? step : 0;
    if (!d) return;
    e.preventDefault();
    fromHsv({ ...hsv, h: (hsv.h + d + 360) % 360 });
  };

  // Tab cycles inside the picker
  const trap = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Tab") return;
    const nodes = Array.from(pickerRef.current?.querySelectorAll<HTMLElement>('button, input, [tabindex="0"]') ?? []).filter((n) => !n.hasAttribute("disabled"));
    if (!nodes.length) return;
    const first = nodes[0]!;
    const last = nodes[nodes.length - 1]!;
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  const typed = (value: string) => {
    setCode(value);
    const h = normalizeHex(value);
    if (h) show(h);
  };
  const invalid = code.length >= 7 && !normalizeHex(code);
  const warning = readabilityWarning(hex, theme);
  const rows = pickerRows(more);
  const pure = hsvToHex({ h: hsv.h, s: 100, v: 100 });

  if (!style) return null;
  const body = (
    <div
      ref={pickerRef}
      role="dialog"
      aria-label="Choose your own colour"
      onKeyDown={trap}
      className={cn(
        "flex flex-col overflow-hidden bg-panel shadow-pop",
        sheet ? "gh-sheet fixed inset-x-0 bottom-0 z-[71] max-h-[85vh] rounded-t-2xl" : "gh-pop fixed z-[61] rounded-2xl",
      )}
      style={sheet ? undefined : style}
    >
      <p className="px-5 pb-1 pt-4 text-base font-medium">Choose your own colour</p>
      <div className="flex min-h-0 flex-1 flex-wrap gap-5 overflow-y-auto px-5 py-3">
        <div className="min-w-0">
          <div role="group" aria-label="Colour swatches" className="grid grid-cols-8 gap-1.5">
            {[...rows.flat(), ...recent].map((c, i) => {
              const isRecent = i >= rows.flat().length;
              const on = normalizeHex(c) === hex;
              return (
                <button
                  key={`${isRecent ? "r" : "s"}-${c}-${i}`}
                  type="button"
                  className="cp-cell"
                  aria-label={isRecent ? `Recent colour ${normalizeHex(c)}` : normalizeHex(c)!}
                  aria-pressed={on}
                  data-tick={tickColour(c)}
                  style={{ background: c }}
                  onClick={() => show(c)}
                >
                  {on ? "✓" : ""}
                </button>
              );
            })}
          </div>
          <div className="mt-2 flex items-center justify-between gap-3">
            <p className="text-xs text-faint">{recent.length ? "Last row: your recent colours" : "Colours you choose are kept in a last row"}</p>
            <button type="button" aria-expanded={more} onClick={() => setMore((m) => !m)} className="text-xs font-medium text-primary hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
              {more ? "Less" : "More"}
            </button>
          </div>
        </div>
        <div className="flex min-w-0 flex-col gap-3">
          <div className="flex gap-3">
            <div
              ref={sv}
              className="cp-sv"
              role="slider"
              tabIndex={0}
              aria-label="Colour strength and brightness. Arrow keys move it, Shift moves further"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(hsv.s)}
              aria-valuetext={hex}
              style={{ backgroundColor: pure }}
              onPointerDown={dragSv}
              onKeyDown={svKey}
            >
              <span className="cp-knob" style={{ left: `${hsv.s}%`, top: `${100 - hsv.v}%`, background: hex }} />
            </div>
            <div
              ref={hue}
              className="cp-hue"
              role="slider"
              tabIndex={0}
              aria-label="Hue. Up and Down keys change it"
              aria-orientation="vertical"
              aria-valuemin={0}
              aria-valuemax={360}
              aria-valuenow={Math.round(hsv.h)}
              aria-valuetext={`${Math.round(hsv.h)} degrees`}
              onPointerDown={dragHue}
              onKeyDown={hueKey}
            >
              <span className="cp-knob" style={{ top: `${(hsv.h / 360) * 100}%`, background: pure }} />
            </div>
          </div>
          <div className="flex items-center gap-2">
            <span aria-hidden className="h-8.5 w-8.5 shrink-0 rounded-[9px] shadow-[inset_0_0_0_1px_var(--border)]" style={{ background: hex }} />
            <label htmlFor="cp-hex" className="sr-only">Colour code</label>
            <input
              id="cp-hex"
              name="customColour"
              value={code}
              maxLength={7}
              spellCheck={false}
              autoComplete="off"
              aria-invalid={invalid}
              onChange={(e) => typed(e.target.value)}
              onBlur={() => setCode(hex)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  const h = normalizeHex(code);
                  if (h) onChoose(h);
                }
              }}
              className={cn(
                "h-8.5 w-28 rounded-[9px] border bg-panel px-2.5 font-mono text-[0.8125rem] uppercase outline-none transition-colors focus:ring-[3px] focus:ring-ring",
                invalid ? "border-destructive text-destructive" : "border-input",
              )}
            />
          </div>
          <p className={cn("flex items-start gap-1.5 text-xs leading-4", warning ? "text-destructive" : "text-success")}>
            {warning ? <TriangleAlert className="mt-px h-3.5 w-3.5 shrink-0" /> : <CircleCheck className="mt-px h-3.5 w-3.5 shrink-0" />}
            {warning ?? "Easy to read on this background"}
          </p>
          <div role="group" aria-label="How it will look" className="flex flex-wrap gap-1.5 text-xs font-medium">
            <span className="rounded-full bg-[var(--acc)] px-2.5 py-1 text-[var(--acc-fg)]">Button</span>
            <span className="rounded-full px-2.5 py-1 text-[var(--acc-ink)] shadow-[inset_0_0_0_1px_var(--border)]">Text</span>
            <span className="rounded-full bg-[var(--acc-soft)] px-2.5 py-1 text-[var(--acc-ink)]">Highlight</span>
          </div>
        </div>
      </div>
      <div className="flex justify-end gap-2 border-t border-border px-5 py-3">
        <Button variant="outline" size="sm" onClick={onCancel}>Cancel</Button>
        <Button size="sm" onClick={() => onChoose(hex)}>Choose</Button>
      </div>
    </div>
  );
  return createPortal(
    sheet ? (
      <>
        <div className="anim-fade fixed inset-0 z-[70] bg-[var(--scrim)] backdrop-blur-[2px]" aria-hidden />
        {body}
      </>
    ) : (
      body
    ),
    document.body,
  );
}
