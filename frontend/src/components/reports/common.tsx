/* featureos:scheduled-reports-module@1.0.10 */
// Small pieces shared by the Scheduled reports screens.
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { AlertCircle, Ban, CheckCircle2, CircleDashed, Info, Loader2, MinusCircle, PauseCircle, XCircle } from "lucide-react";
import { Badge } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { cn } from "@/lib/utils";
import type { DeliveryStatus, ReportState, RunStatus } from "@/lib/reports";

/** A value that settles: it follows `value` once it has not changed for `ms`. */
export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** One sentence under the field it is about, at body size (parts 51, 59). */
export function FieldError({ id, text }: { id?: string; text: string | null | undefined }) {
  if (!text) return null;
  return (
    <p id={id} className="rp-err">
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
      <span className="min-w-0 [overflow-wrap:anywhere]">{text}</span>
    </p>
  );
}

/** A quiet note beside a control: why something is off, what changed by itself. */
export function Note({ children, tone, id, live }: { children: ReactNode; tone?: "warning"; id?: string; live?: boolean }) {
  return (
    <div id={id} className="rp-note" data-tone={tone} role={live ? "status" : undefined}>
      {tone === "warning" ? <AlertCircle aria-hidden /> : <Info aria-hidden />}
      <div className="min-w-0 [overflow-wrap:anywhere]">{children}</div>
    </div>
  );
}

/**
 * ⓘ: the technical source of a part, off the page (part 166). Opens on hover, on press and on keyboard focus, over
 * the content (it never moves the page), and stays inside a 390px screen.
 */
export function InfoTip({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false);
  const wrap = useRef<HTMLSpanElement>(null);
  const id = useId();
  useEscape(open, ESC_RANK.panel, () => {
    setOpen(false);
    setPinned(false);
  });
  useEffect(() => {
    if (!pinned) return;
    const onDown = (e: PointerEvent) => {
      if (!wrap.current?.contains(e.target as Node)) {
        setPinned(false);
        setOpen(false);
      }
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [pinned]);
  return (
    <span
      ref={wrap}
      className="rp-tip-wrap"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => !pinned && setOpen(false)}
    >
      <button
        type="button"
        className="rp-tip-btn"
        aria-label={label}
        aria-expanded={open}
        aria-describedby={open ? id : undefined}
        onFocus={() => setOpen(true)}
        onBlur={() => !pinned && setOpen(false)}
        onClick={() => {
          setPinned(!pinned);
          setOpen(!pinned);
        }}
      >
        <Info className="h-4 w-4" aria-hidden />
      </button>
      {open && <span id={id} role="tooltip" className="rp-tip">{children}</span>}
    </span>
  );
}

export interface SegOption<T extends string | number> {
  value: T;
  label: ReactNode;
  ariaLabel?: string;
}

/** A labelled radio group drawn as segments. Arrow keys move and choose, Home/End jump, like any radio group. */
export function RadioSeg<T extends string | number>({ value, options, onChange, labelledBy, label, className, id }: {
  value: T;
  options: SegOption<T>[];
  onChange: (v: T) => void;
  labelledBy?: string;
  label?: string;
  className?: string;
  id?: string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const at = options.findIndex((o) => o.value === value);
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = refs.current.findIndex((r) => r === document.activeElement);
    if (i < 0) return;
    const n = options.length;
    const to = e.key === "ArrowRight" || e.key === "ArrowDown" ? (i + 1) % n
      : e.key === "ArrowLeft" || e.key === "ArrowUp" ? (i - 1 + n) % n
        : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    if (to < 0) return;
    e.preventDefault();
    refs.current[to]?.focus();
    onChange(options[to]!.value);
  };
  return (
    <div id={id} role="radiogroup" aria-labelledby={labelledBy} aria-label={label} className={cn("rp-seg", className)} onKeyDown={onKeyDown}>
      {options.map((o, i) => (
        <button
          key={String(o.value)}
          ref={(el) => { refs.current[i] = el; }}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          aria-label={o.ariaLabel}
          tabIndex={i === (at < 0 ? 0 : at) ? 0 : -1}
          onClick={() => o.value !== value && onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- words and colours for states (never colour alone)
const RUN: Record<RunStatus, { word: string; tone: "neutral" | "primary" | "success" | "warning" | "danger"; Icon: typeof Info }> = {
  building: { word: "Being made", tone: "primary", Icon: Loader2 },
  sending: { word: "Sending", tone: "primary", Icon: Loader2 },
  sent: { word: "Sent", tone: "success", Icon: CheckCircle2 },
  partly_sent: { word: "Partly sent", tone: "warning", Icon: AlertCircle },
  failed: { word: "Failed", tone: "danger", Icon: XCircle },
  skipped: { word: "Skipped", tone: "neutral", Icon: MinusCircle },
};
export const runWord = (s: RunStatus) => RUN[s]?.word ?? s;

export function RunStatusBadge({ status }: { status: RunStatus }) {
  const r = RUN[status] ?? { word: status, tone: "neutral" as const, Icon: CircleDashed };
  return (
    <Badge tone={r.tone}>
      <r.Icon aria-hidden className={status === "building" || status === "sending" ? "animate-spin" : undefined} /> {r.word}
    </Badge>
  );
}

const DELIVERY: Record<DeliveryStatus, { word: string; tone: "neutral" | "primary" | "success" | "warning" | "danger"; Icon: typeof Info }> = {
  pending: { word: "Waiting", tone: "primary", Icon: CircleDashed },
  sent: { word: "Delivered to the mail server", tone: "success", Icon: CheckCircle2 },
  failed: { word: "Failed", tone: "danger", Icon: XCircle },
  skipped: { word: "Skipped", tone: "neutral", Icon: MinusCircle },
};

export function DeliveryBadge({ status, stopped }: { status: DeliveryStatus; stopped: boolean }) {
  if (stopped) return <Badge tone="neutral"><Ban aria-hidden /> Stopped by the recipient</Badge>;
  const d = DELIVERY[status] ?? DELIVERY.pending;
  return <Badge tone={d.tone}><d.Icon aria-hidden /> {d.word}</Badge>;
}

export function ReportStateBadge({ state }: { state: ReportState }) {
  if (state === "on") return <Badge tone="success"><CheckCircle2 aria-hidden /> On</Badge>;
  if (state === "stopped") return <Badge tone="warning"><PauseCircle aria-hidden /> Stopped</Badge>;
  return <Badge tone="neutral"><MinusCircle aria-hidden /> Off</Badge>;
}

// ---------------------------------------------------------------- could not (it broke) vs was not (a rule said no), part 61
/** A rule said no: the server answered with a reason. Anything else broke. */
export const isRefusal = (e: unknown) => e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 404 && e.status !== 408;

/** The server's sentence for a refusal; a failure gets a plain "could not" from the caller. */
export function refusalText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 429) return "too many tries in a short time. Wait a minute, then try again";
    return e.message.replace(/\.$/, "");
  }
  return "";
}
