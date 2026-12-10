/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:multi-smtp@1.0.0 */
import {
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type HTMLAttributes,
  type InputHTMLAttributes,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, Loader2, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { useActiveIndicator, useCountUp } from "@/lib/motion";

/* ---------------------------------------------------------------- Button */
type Variant = "primary" | "secondary" | "outline" | "ghost" | "destructive";
type Size = "sm" | "md" | "icon";

const variants: Record<Variant, string> = {
  primary:
    "bg-primary text-primary-foreground hover:bg-primary-hover shadow-[inset_0_1px_0_rgb(255_255_255/0.16),0_1px_2px_rgb(0_0_0/0.12)]",
  secondary: "bg-muted text-foreground hover:bg-accent",
  outline: "bg-panel text-foreground shadow-raise hover:bg-hover",
  ghost: "text-foreground hover:bg-hover",
  destructive: "bg-destructive text-white hover:opacity-90 shadow-[inset_0_1px_0_rgb(255_255_255/0.16)]",
};
const sizes: Record<Size, string> = { sm: "h-8 px-3 text-xs", md: "h-9 px-3.5 text-sm", icon: "h-8 w-8" };

export const Button = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: Size; loading?: boolean }
>(({ className, variant = "primary", size = "md", loading, disabled, children, type = "button", ...props }, ref) => (
  <button
    ref={ref}
    type={type}
    disabled={disabled || loading}
    className={cn(
      "inline-flex shrink-0 select-none items-center justify-center gap-2 whitespace-nowrap rounded-lg font-medium",
      "transition-[color,background-color,box-shadow,opacity,transform] duration-150 active:scale-[0.97]",
      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-panel",
      "disabled:pointer-events-none disabled:opacity-50 [&_svg]:h-4 [&_svg]:w-4 [&_svg]:shrink-0",
      variants[variant],
      sizes[size],
      className,
    )}
    {...props}
  >
    {loading && <Loader2 className="animate-spin" aria-hidden />}
    {children}
  </button>
));
Button.displayName = "Button";

/* ---------------------------------------------------------------- Card */
export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("rounded-[14px] bg-card text-card-foreground shadow-card", className)} {...props} />;
}
export function CardHeader({ title, description, action, className }: { title: ReactNode; description?: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <div className={cn("card-h flex flex-wrap items-start justify-between gap-x-4 gap-y-3 px-5 pb-3 pt-4", className)}>
      {/* The text keeps a readable width; on a narrow card the action moves below it instead of squeezing it */}
      <div className="min-w-0 flex-[1_1_12rem]">
        <h3 className="text-sm font-medium leading-5">{title}</h3>
        {description && <p className="mt-0.5 text-[0.78125rem] leading-[1.125rem] text-faint">{description}</p>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}
export function CardBody({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("card-b p-5", className)} {...props} />;
}

/* ---------------------------------------------------------------- Badge */
type Tone = "neutral" | "primary" | "success" | "warning" | "danger";
const tones: Record<Tone, string> = {
  neutral: "bg-muted text-muted-foreground",
  primary: "bg-primary-soft text-primary",
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-destructive-soft text-destructive",
};
const toneDot: Record<Tone, string> = {
  neutral: "bg-faint",
  primary: "bg-primary",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-destructive",
};

/** A small status dot, for categories that need a color without a pill. */
export function Dot({ tone = "neutral", className }: { tone?: Tone; className?: string }) {
  return <span aria-hidden className={cn("inline-block h-1.5 w-1.5 shrink-0 rounded-full", toneDot[tone], className)} />;
}

export function Badge({ tone = "neutral", className, children, title }: { tone?: Tone; className?: string; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={cn("inline-flex h-5.5 items-center gap-1 whitespace-nowrap rounded-md px-1.5 text-xs font-medium leading-none [&_svg]:h-3 [&_svg]:w-3", tones[tone], className)}>
      {children}
    </span>
  );
}

/** Keyboard key, for shortcuts. */
export function Kbd({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <kbd className={cn("inline-grid h-4.5 min-w-4.5 place-items-center rounded px-1 font-sans text-[0.6875rem] leading-none text-faint shadow-[inset_0_-1px_0_var(--input),0_0_0_1px_var(--border)] bg-sunken", className)}>
      {children}
    </kbd>
  );
}

/* ---------------------------------------------------------------- Avatar */
const AVATAR_LIGHT = [["#e8f0ff", "#2a4fb8"], ["#fdeee6", "#a8471b"], ["#e9f6ef", "#1f7a46"], ["#f3ecfb", "#6b3fa0"], ["#fff5db", "#8a6100"], ["#e6f5f4", "#11726a"], ["#fbeaf0", "#a3305a"]];
const AVATAR_DARK = [["#1b2440", "#9db4ff"], ["#3a2116", "#ffb08a"], ["#15301f", "#7ee0a6"], ["#2a1f3a", "#c9a7f2"], ["#332a10", "#f2cd6b"], ["#123331", "#7ad9cf"], ["#3a1824", "#f5a3c0"]];

export function initialsOf(name: string | null | undefined): string {
  if (!name) return "?";
  // Words without a letter or digit ("...", "-") are skipped, so they never become an avatar.
  const parts = name.split(/\s+/).map((p) => p.match(/[\p{L}\p{N}]/u)?.[0]).filter(Boolean) as string[];
  return parts.slice(0, 2).map((p) => p.toUpperCase()).join("") || "?";
}

/** Initials on a soft tint picked from the name, so each candidate keeps one color everywhere. */
export function Avatar({ name, size = 32, className }: { name: string | null | undefined; size?: number; className?: string }) {
  const key = name || "?";
  const idx = [...key].reduce((a, c) => a + c.charCodeAt(0), 0) % AVATAR_LIGHT.length;
  const [lb, lf] = AVATAR_LIGHT[idx]!;
  const [db, df] = AVATAR_DARK[idx]!;
  return (
    <span
      aria-hidden
      className={cn("inline-grid shrink-0 place-items-center rounded-full bg-[var(--av-bg)] font-medium text-[var(--av-fg)] dark:bg-[var(--av-bg-d)] dark:text-[var(--av-fg-d)]", className)}
      style={{
        width: size, height: size, fontSize: Math.max(10, Math.round(size * 0.37)),
        ["--av-bg" as string]: lb, ["--av-fg" as string]: lf, ["--av-bg-d" as string]: db, ["--av-fg-d" as string]: df,
      }}
    >
      {initialsOf(name)}
    </span>
  );
}

/* ---------------------------------------------------------------- Numbers */
/** A number that counts up to its value, and tweens when the value changes. */
export function CountUp({ value, delay = 0, duration, format }: { value: number; delay?: number; duration?: number; format?: (n: number) => string }) {
  const v = useCountUp(value, { delay, duration });
  return <span className="tabular">{format ? format(v) : v.toLocaleString()}</span>;
}

/* ---------------------------------------------------------------- Form controls */
const field =
  "w-full rounded-lg border border-input bg-panel px-3 text-sm text-foreground placeholder:text-faint transition-[border-color,box-shadow] duration-150 hover:border-foreground/25 focus:border-primary focus:outline-none focus:ring-[3px] focus:ring-ring disabled:cursor-not-allowed disabled:opacity-60";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(({ className, ...p }, ref) => (
  <input ref={ref} className={cn(field, "h-9", className)} {...p} />
));
Input.displayName = "Input";

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(({ className, ...p }, ref) => (
  <textarea ref={ref} className={cn(field, "py-2 leading-relaxed", className)} {...p} />
));
Textarea.displayName = "Textarea";

/* ---------------------------------------------------------------- Select (app-styled dropdown) */
export interface SelectOption<V extends string = string> {
  value: V;
  label: string;
  /** A second, quieter line under the label. */
  description?: string;
  /** Quiet text on the right, e.g. a count. */
  meta?: ReactNode;
  disabled?: boolean;
}

interface SelectProps<V extends string> {
  value: V;
  onChange: (value: V) => void;
  options: readonly SelectOption<V>[];
  id?: string;
  className?: string;
  disabled?: boolean;
  placeholder?: string;
  size?: "sm" | "md";
  "aria-label"?: string;
  title?: string;
}

const MENU_GAP = 4;
const MENU_MAX_H = 320;
const EDGE = 8;

/**
 * The one dropdown used across the app. A button that opens a listbox drawn in the app's own style (not the
 * operating system's), in a portal so dialogs and tables never clip it. Works like a native select from the
 * keyboard: arrows, Home/End, Enter/Space, Escape, Tab, and typing a letter to jump to an option.
 */
export function Select<V extends string>({
  value, onChange, options, id, className, disabled, placeholder = "Select", size = "md", title, ...aria
}: SelectProps<V>) {
  const autoId = useId();
  const triggerId = id ?? `sel-${autoId}`;
  const listId = `${triggerId}-list`;
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [pos, setPos] = useState<{ top: number; left: number; minWidth: number; maxHeight: number; up: boolean } | null>(null);
  const typed = useRef({ text: "", at: 0 });

  const selectedIndex = options.findIndex((o) => o.value === value);
  const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;

  const enabledFrom = useCallback((start: number, step: 1 | -1) => {
    for (let i = start, n = 0; n < options.length; i += step, n++) {
      const idx = (i + options.length) % options.length;
      if (!options[idx]?.disabled) return idx;
    }
    return -1;
  }, [options]);

  const openMenu = useCallback((at?: number) => {
    if (disabled || !options.length) return;
    setActive(at ?? (selectedIndex >= 0 ? selectedIndex : enabledFrom(0, 1)));
    setOpen(true);
  }, [disabled, options.length, selectedIndex, enabledFrom]);

  const close = useCallback(() => {
    setOpen(false);
    setPos(null);
  }, []);

  const choose = (i: number) => {
    const o = options[i];
    if (!o || o.disabled) return;
    close();
    trigger.current?.focus({ preventScroll: true });
    if (o.value !== value) onChange(o.value);
  };

  // Place the menu under the field, or above it when there is more room there.
  const place = useCallback(() => {
    const t = trigger.current, m = menu.current;
    if (!t || !m) return;
    const r = t.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight;
    const natural = Math.min(m.scrollHeight, MENU_MAX_H);
    const below = vh - r.bottom - MENU_GAP - EDGE, above = r.top - MENU_GAP - EDGE;
    const up = below < natural && above > below;
    const maxHeight = Math.max(120, Math.min(MENU_MAX_H, up ? above : below));
    const height = Math.min(natural, maxHeight);
    const width = Math.max(r.width, m.offsetWidth);
    const left = Math.max(EDGE, Math.min(r.left, vw - EDGE - width));
    const top = up ? r.top - MENU_GAP - height : r.bottom + MENU_GAP;
    setPos((p) => (p && p.top === top && p.left === left && p.minWidth === r.width && p.maxHeight === maxHeight && p.up === up
      ? p : { top, left, minWidth: r.width, maxHeight, up }));
  }, []);

  useLayoutEffect(() => {
    if (open) place();
  }, [open, place, options.length]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!trigger.current?.contains(target) && !menu.current?.contains(target)) close();
    };
    let frame = 0;
    const onMove = (e: Event) => {
      if (e.type === "scroll" && menu.current?.contains(e.target as Node)) return; // scrolling the list itself
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(place);
    };
    // Escape closes the menu wherever focus is (Safari leaves it on the page when a button is clicked); from the
    // field itself the key handler below does it
    const onEscape = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || trigger.current?.contains(e.target as Node)) return;
      e.preventDefault();
      e.stopPropagation();
      close();
    };
    document.addEventListener("pointerdown", onDown, true);
    document.addEventListener("keydown", onEscape, true);
    window.addEventListener("scroll", onMove, true);
    window.addEventListener("resize", onMove);
    window.addEventListener("blur", close);
    return () => {
      document.removeEventListener("pointerdown", onDown, true);
      document.removeEventListener("keydown", onEscape, true);
      window.removeEventListener("scroll", onMove, true);
      window.removeEventListener("resize", onMove);
      window.removeEventListener("blur", close);
      cancelAnimationFrame(frame);
    };
  }, [open, place, close]);

  // Keep the highlighted option in view while moving through a long list.
  useEffect(() => {
    if (open && active >= 0) document.getElementById(`${listId}-${active}`)?.scrollIntoView({ block: "nearest" });
  }, [open, active, listId, pos]);

  // Options can change while the menu is open (e.g. counts refresh); keep the highlight on a real option.
  useEffect(() => {
    if (open && active >= options.length) setActive(enabledFrom(options.length - 1, -1));
  }, [open, active, options.length, enabledFrom]);

  const typeahead = (key: string) => {
    const now = Date.now();
    typed.current = { text: (now - typed.current.at > 600 ? "" : typed.current.text) + key.toLowerCase(), at: now };
    const text = typed.current.text;
    const from = open ? active : selectedIndex;
    // Repeating one letter cycles through the options that start with it.
    const cycling = text.length > 1 && [...text].every((c) => c === text[0]);
    const needle = cycling ? text[0]! : text;
    for (let n = 1; n <= options.length; n++) {
      const idx = ((cycling || text.length === 1 ? from + n : from + n - 1) + options.length) % options.length;
      const o = options[idx];
      if (o && !o.disabled && o.label.toLowerCase().startsWith(needle)) return idx;
    }
    return -1;
  };

  const onKeyDown = (e: ReactKeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    const { key } = e;
    if (!open) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(key)) {
        e.preventDefault();
        openMenu();
      } else if (key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const hit = typeahead(key);
        if (hit >= 0) openMenu(hit);
      }
      return;
    }
    switch (key) {
      case "ArrowDown": e.preventDefault(); setActive((a) => enabledFrom(a + 1, 1)); break;
      case "ArrowUp": e.preventDefault(); setActive((a) => enabledFrom(a - 1, -1)); break;
      case "Home": e.preventDefault(); setActive(enabledFrom(0, 1)); break;
      case "End": e.preventDefault(); setActive(enabledFrom(options.length - 1, -1)); break;
      case "Enter":
      case " ":
        e.preventDefault();
        if (key === " " && typed.current.text && Date.now() - typed.current.at < 600) {
          const hit = typeahead(" ");
          if (hit >= 0) setActive(hit);
          break;
        }
        if (active >= 0) choose(active);
        break;
      case "Escape":
        // Close only the menu, not a dialog around it.
        e.preventDefault();
        e.stopPropagation();
        close();
        break;
      case "Tab":
        close();
        break;
      default:
        if (key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
          const hit = typeahead(key);
          if (hit >= 0) setActive(hit);
        }
    }
  };

  return (
    <>
      <button
        ref={trigger}
        id={triggerId}
        type="button"
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined}
        aria-label={aria["aria-label"]}
        title={title}
        disabled={disabled}
        onClick={() => (open ? close() : openMenu())}
        onKeyDown={onKeyDown}
        className={cn(
          field,
          "relative flex cursor-pointer items-center gap-2 pr-8 text-left",
          size === "sm" ? "h-8 text-[0.8125rem]" : "h-9",
          open && "border-primary ring-[3px] ring-ring",
          className,
        )}
      >
        <span className={cn("min-w-0 flex-1 truncate", !selected && "text-faint")}>{selected?.label ?? placeholder}</span>
        <ChevronDown aria-hidden className={cn("pointer-events-none absolute right-2.5 h-4 w-4 text-faint transition-transform duration-200 ease-out", open && "rotate-180")} />
      </button>
      {open && createPortal(
        <div
          ref={menu}
          id={listId}
          role="listbox"
          aria-labelledby={aria["aria-label"] ? undefined : triggerId}
          aria-label={aria["aria-label"]}
          tabIndex={-1}
          className="anim-pop-in fixed z-[80] max-w-[min(420px,calc(100vw-16px))] overflow-y-auto overscroll-contain rounded-[10px] bg-panel p-1 shadow-pop outline-none"
          style={pos
            ? { top: pos.top, left: pos.left, minWidth: pos.minWidth, maxHeight: pos.maxHeight, transformOrigin: pos.up ? "50% 100%" : "50% 0" }
            : { top: 0, left: 0, maxHeight: MENU_MAX_H, visibility: "hidden" }}
          onMouseDown={(e) => e.preventDefault()}
        >
          {options.map((o, i) => {
            const isSelected = o.value === value;
            return (
              <div
                key={o.value}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={isSelected}
                aria-disabled={o.disabled || undefined}
                onMouseMove={() => !o.disabled && active !== i && setActive(i)}
                onClick={() => choose(i)}
                className={cn(
                  "flex min-h-8 cursor-pointer items-start gap-2 rounded-md py-1.5 pl-2 pr-2.5 text-[0.8125rem] leading-5 transition-colors duration-100",
                  i === active && !o.disabled && "bg-hover",
                  o.disabled && "cursor-not-allowed opacity-50",
                )}
              >
                <Check aria-hidden className={cn("mt-0.5 h-4 w-4 shrink-0 text-primary", !isSelected && "invisible")} />
                <span className="min-w-0 flex-1">
                  <span className={cn("block", isSelected ? "font-medium text-foreground" : "text-foreground")}>{o.label}</span>
                  {o.description && <span className="block text-xs leading-[1.125rem] text-faint">{o.description}</span>}
                </span>
                {o.meta !== undefined && <span className="tabular ml-3 shrink-0 text-xs leading-5 text-faint">{o.meta}</span>}
              </div>
            );
          })}
        </div>,
        document.body,
      )}
    </>
  );
}

export function Label({ children, htmlFor, hint }: { children: ReactNode; htmlFor?: string; hint?: ReactNode }) {
  return (
    <label htmlFor={htmlFor} className="mb-2 block text-[0.8125rem] font-medium text-foreground">
      {children}
      {hint && <span className="ml-1.5 font-normal text-faint">{hint}</span>}
    </label>
  );
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label?: string; disabled?: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-panel disabled:opacity-50",
        checked ? "bg-primary" : "bg-input",
      )}
    >
      <span
        className={cn(
          "inline-block h-4 w-4 rounded-full bg-white shadow-[0_1px_3px_rgb(0_0_0/0.25)] transition-transform duration-300 ease-drawer",
          checked ? "translate-x-[18px]" : "translate-x-0.5",
        )}
      />
    </button>
  );
}

/* ---------------------------------------------------------------- Feedback */
export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("h-4 w-4 animate-spin text-faint", className)} aria-label="Loading" />;
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("skeleton rounded-lg", className)} />;
}

export function EmptyState({ icon, title, description, action }: { icon?: ReactNode; title: string; description?: ReactNode; action?: ReactNode }) {
  return (
    <div className="anim-fade flex flex-col items-center justify-center px-6 py-14 text-center">
      {icon && (
        <div className="mb-4 grid h-11 w-11 place-items-center rounded-xl bg-panel text-muted-foreground shadow-raise [&_svg]:h-5 [&_svg]:w-5">
          {icon}
        </div>
      )}
      <p className="text-sm font-medium">{title}</p>
      {description && <p className="mt-1 max-w-md text-[0.8125rem] leading-5 text-faint">{description}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <div className="anim-fade rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--destructive)_25%,transparent)]">
      <p className="font-medium">Something went wrong</p>
      <p className="mt-0.5 opacity-90">{error instanceof Error ? error.message : String(error)}</p>
      {onRetry && (
        <Button variant="outline" size="sm" className="mt-3" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function Progress({ value, className, tone = "primary" }: { value: number; className?: string; tone?: "primary" | "success" | "warning" | "danger" }) {
  const color = { primary: "bg-primary", success: "bg-success", warning: "bg-warning", danger: "bg-destructive" }[tone];
  const v = Math.max(0, Math.min(100, value));
  return (
    <div className={cn("h-1.5 w-full overflow-hidden rounded-full bg-muted", className)} role="progressbar" aria-valuenow={v} aria-valuemin={0} aria-valuemax={100}>
      <div className={cn("h-full w-full origin-left rounded-full transition-transform duration-500 ease-out", color)} style={{ transform: `scaleX(${v / 100})` }} />
    </div>
  );
}

/* ---------------------------------------------------------------- Dialog */
// Dialogs open over one another (a confirmation over a form): only the topmost answers Escape and keeps the focus.
const dialogStack: symbol[] = [];
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

export function Dialog({ open, onClose, title, description, children, footer, wide, medium }: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
  /** Between the default and `wide`: room for a two-column form. */
  medium?: boolean;
}) {
  const panel = useRef<HTMLDivElement>(null);
  // The latest onClose, so a parent passing a new function on each render doesn't re-run the effect below (which
  // would move focus back to the panel while someone types).
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; });
  // What had focus as the dialog opened (the button that opened it), noted before a field inside can take focus.
  const opener = useRef<HTMLElement | null>(null);
  const wasOpen = useRef(false);
  if (open && !wasOpen.current) opener.current = document.activeElement as HTMLElement | null;
  wasOpen.current = open;
  const titleId = useId();
  useEffect(() => {
    if (!open) return;
    const me = Symbol("dialog");
    dialogStack.push(me);
    const onKey = (e: KeyboardEvent) => {
      if (dialogStack[dialogStack.length - 1] !== me) return;
      if (e.key === "Escape") {
        e.preventDefault();
        close.current();
        return;
      }
      // Tab and Shift+Tab stay inside the dialog.
      if (e.key !== "Tab" || !panel.current) return;
      const items = Array.from(panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.offsetParent !== null);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      const at = document.activeElement;
      if (e.shiftKey && (at === first || at === panel.current)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (at === last || !panel.current.contains(at))) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    // A field marked autoFocus already has focus; otherwise the panel takes it.
    if (!panel.current?.contains(document.activeElement)) panel.current?.focus({ preventScroll: true });
    const back = opener.current;
    return () => {
      const i = dialogStack.indexOf(me);
      if (i >= 0) dialogStack.splice(i, 1);
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
      back?.focus?.({ preventScroll: true });
    };
  }, [open]);
  if (!open) return null;
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="anim-fade absolute inset-0 bg-black/35" onClick={onClose} />
      <div
        ref={panel}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className={cn("anim-enter relative flex max-h-[90vh] w-full flex-col rounded-2xl bg-panel shadow-pop outline-none", wide ? "max-w-5xl" : medium ? "max-w-2xl" : "max-w-lg")}
      >
        <div className="flex items-start justify-between gap-4 px-4 pb-2 pt-5 sm:px-6">
          <div className="min-w-0">
            <h2 id={titleId} className="text-[1.0625rem] font-medium leading-6">{title}</h2>
            {description && <p className="mt-1 text-[0.8125rem] leading-5 text-muted-foreground">{description}</p>}
          </div>
          <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close" className="-mr-2 -mt-1 text-faint hover:text-foreground">
            <X />
          </Button>
        </div>
        <div className="overflow-y-auto px-4 py-4 sm:px-6">{children}</div>
        {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-border px-4 py-3 sm:px-6 sm:py-4">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

/* ---------------------------------------------------------------- Tabs (segmented, with a sliding thumb) */
export function Tabs<T extends string>({ value, onChange, items, className }: { value: T; onChange: (v: T) => void; items: { value: T; label: ReactNode }[]; className?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const box = useActiveIndicator(ref, `${value}|${items.length}`);
  return (
    <div ref={ref} role="tablist" onKeyDown={(e) => {
      // Left/Right move between tabs, Home/End jump to the ends; focus follows the selection.
      const i = items.findIndex((it) => it.value === value);
      const to = e.key === "ArrowRight" ? (i + 1) % items.length : e.key === "ArrowLeft" ? (i - 1 + items.length) % items.length
        : e.key === "Home" ? 0 : e.key === "End" ? items.length - 1 : -1;
      if (to < 0 || i < 0) return;
      e.preventDefault();
      onChange(items[to].value);
      requestAnimationFrame(() => ref.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[to]?.focus());
    }} className={cn("relative inline-flex max-w-full items-center overflow-x-auto rounded-[10px] bg-sunken p-0.75 shadow-[inset_0_0_0_1px_var(--border)]", className)}>
      <span
        aria-hidden
        className={cn("absolute left-0 top-0 rounded-[7px] bg-panel shadow-raise transition-[transform,width,opacity] duration-300 ease-drawer dark:bg-muted", !box.ready && "opacity-0")}
        style={{ width: box.w, height: box.h, transform: `translate(${box.x}px, ${box.y}px)` }}
      />
      {items.map((it) => (
        <button
          key={it.value}
          type="button"
          role="tab"
          data-active={value === it.value}
          aria-selected={value === it.value}
          tabIndex={value === it.value ? 0 : -1}
          onClick={() => onChange(it.value)}
          className={cn(
            "relative z-[1] h-7 shrink-0 whitespace-nowrap rounded-[7px] px-2 text-[0.8125rem] min-[400px]:px-2.5 sm:px-3 transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            value === it.value ? "text-foreground" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {it.label}
        </button>
      ))}
    </div>
  );
}

/* ---------------------------------------------------------------- Layout helpers */
export function PageHeader({ title, description, actions, eyebrow }: { title: ReactNode; description?: ReactNode; actions?: ReactNode; eyebrow?: ReactNode }) {
  return (
    <div className="rise mb-7 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow && <div className="mb-2 text-[0.8125rem] text-faint">{eyebrow}</div>}
        <h1 className="text-[1.75rem] font-medium leading-9 tracking-[-0.02em]">{title}</h1>
        {description && <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex min-w-0 max-w-full flex-wrap items-center gap-2 max-sm:w-full">{actions}</div>}
    </div>
  );
}

/** A KPI card: label, a number that counts up, and a note. `lead` gives the one figure that matters the accent. */
export function StatCard({ label, value, hint, lead, index = 0 }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode; lead?: boolean; index?: number }) {
  return (
    <div
      className={cn(
        "rise relative flex min-h-31 min-w-0 flex-col overflow-hidden rounded-[14px] px-4.5 py-4",
        lead ? "bg-primary text-primary-foreground" : "bg-card shadow-card",
      )}
      style={{ ["--i" as string]: index }}
    >
      {lead && <span aria-hidden className="pointer-events-none absolute inset-0 bg-[radial-gradient(120%_80%_at_100%_0%,rgb(255_255_255/0.2),transparent_60%)]" />}
      <p className={cn("relative text-[0.8125rem] leading-[1.125rem]", lead ? "text-primary-foreground/80" : "text-muted-foreground")}>{label}</p>
      <p className="relative mt-auto pt-3 text-[2rem] font-medium leading-9 tracking-[-0.02em]">
        {typeof value === "number" ? <CountUp value={value} delay={index * 60} /> : value}
      </p>
      <p className={cn("relative mt-1.5 min-h-4.5 text-[0.78125rem] leading-[1.125rem]", lead ? "text-primary-foreground/80" : "text-faint")}>{hint}</p>
    </div>
  );
}

/** A row of KPI cards. */
export function StatGroup({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("grid gap-3", className)}>{children}</div>;
}

export function Table({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("relative overflow-x-auto overflow-y-hidden", className)}>
      <table className="tbl w-full border-separate border-spacing-0 text-sm">{children}</table>
    </div>
  );
}
export function Th({ children, className }: { children?: ReactNode; className?: string }) {
  return (
    <th className={cn("h-9 whitespace-nowrap border-b border-border px-4 text-left text-[0.78125rem] font-normal text-faint first:pl-5 last:pr-5", className)}>
      {children}
    </th>
  );
}
export function Td({ children, className, colSpan }: { children?: ReactNode; className?: string; colSpan?: number }) {
  return (
    <td colSpan={colSpan} className={cn("border-b border-border px-4 py-3 align-middle first:pl-5 last:pr-5", className)}>
      {children}
    </td>
  );
}
