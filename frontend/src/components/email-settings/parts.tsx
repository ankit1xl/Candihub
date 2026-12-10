/* featureos:mail-summary@1.0.0 */
// Small pieces shared by the Email settings screens.
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { CheckCircle2, Clock, Hourglass, MinusCircle, PenLine, RotateCw, XCircle } from "lucide-react";
import { Badge, Button } from "@/components/ui";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { cn } from "@/lib/utils";
import type { Delivery, DeliveryStatus, DeliveryType, SentEmail } from "@/lib/emailSettings";
import { DELIVERIES, DELIVERY_LABEL, statusLabel, statusTone, TYPE_LABEL } from "@/lib/emailSettingsForm";

/**
 * Now · Summary · Off as a radio group named after the kind.
 * `mode="row"`: arrow keys move and choose, like any radio group.
 * `mode="all"` ("All emails at once"): arrow keys only move; Enter or Space chooses, so nothing changes by accident.
 * A value the kind does not allow is disabled and skipped.
 */
export function ChoiceGroup({ label, value, allowed, onChoose, mode, describedBy }: {
  label: string;
  value: Delivery | null;
  allowed: readonly Delivery[];
  onChoose: (d: Delivery) => void;
  mode: "row" | "all";
  describedBy?: string;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const [focused, setFocused] = useState<number | null>(null);
  const enabled = DELIVERIES.map((d) => allowed.includes(d));
  const checked = value ? DELIVERIES.indexOf(value) : -1;
  const first = enabled.indexOf(true);
  // The one option Tab stops at: the chosen one, else (All emails at once) the last one moved to, else the first.
  const tabStop = checked >= 0 && enabled[checked] ? checked : mode === "all" && focused !== null && enabled[focused] ? focused : first;

  const move = (from: number, step: 1 | -1) => {
    for (let n = 1; n <= DELIVERIES.length; n++) {
      const i = (from + step * n + DELIVERIES.length) % DELIVERIES.length;
      if (enabled[i]) return i;
    }
    return from;
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const at = refs.current.findIndex((r) => r === document.activeElement);
    if (at < 0) return;
    let to = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") to = move(at, 1);
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") to = move(at, -1);
    else if (e.key === "Home") to = first;
    else if (e.key === "End") to = enabled.lastIndexOf(true);
    if (to < 0) return;
    e.preventDefault();
    refs.current[to]?.focus();
    setFocused(to);
    if (mode === "row" && to !== checked) onChoose(DELIVERIES[to]!);
  };

  return (
    <div role="radiogroup" aria-label={label} aria-describedby={describedBy} className="es-seg" onKeyDown={onKeyDown}>
      {DELIVERIES.map((d, i) => (
        <button
          key={d}
          ref={(el) => { refs.current[i] = el; }}
          type="button"
          role="radio"
          aria-checked={checked === i}
          disabled={!enabled[i]}
          tabIndex={i === tabStop ? 0 : -1}
          title={enabled[i] ? undefined : `${DELIVERY_LABEL[d]} is not available for this email`}
          onFocus={() => setFocused(i)}
          onClick={() => { if (checked !== i) onChoose(d); }}
          className="es-seg-opt"
        >
          {DELIVERY_LABEL[d]}
        </button>
      ))}
    </div>
  );
}

/** The schedule in words, opening the schedule dialog: clock, words, pen. */
export function ScheduleButton({ words, label, onClick }: { words: string; label: string; onClick: () => void }) {
  return (
    <button type="button" className="es-when" aria-label={label} aria-haspopup="dialog" onClick={onClick}>
      <Clock className="h-4 w-4 shrink-0 text-primary" aria-hidden />
      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{words}</span>
      <PenLine className="h-3.5 w-3.5 shrink-0 text-faint" aria-hidden />
    </button>
  );
}

/** A muted note in place of the schedule button. */
export function Note({ children }: { children: ReactNode }) {
  return <p className="text-[0.8125rem] leading-5 text-muted-foreground">{children}</p>;
}

export function TypeBadge({ type }: { type: DeliveryType }) {
  return <Badge tone={type === "CONSOLIDATED" ? "primary" : "neutral"}>{TYPE_LABEL[type]}</Badge>;
}

const STATUS_ICON: Record<DeliveryStatus, typeof Clock> = {
  PENDING: Hourglass, SENT: CheckCircle2, RETRYING: RotateCw, FAILED: XCircle, SKIPPED: MinusCircle,
};

/** The status in words, backed by a colour and an icon. */
export function StatusBadge({ s }: { s: Pick<SentEmail, "status" | "attempts" | "maxAttempts"> }) {
  const Icon = STATUS_ICON[s.status] ?? Clock;
  return <Badge tone={statusTone(s.status)}><Icon aria-hidden /> {statusLabel(s)}</Badge>;
}

/**
 * A short question before something happens: about 460px, icon tile, title, one or two sentences, Cancel and the
 * action. Escape and the backdrop cancel; Tab stays inside; focus starts on Cancel and returns where it was.
 */
export function ConfirmDialog({ open, icon, tone = "primary", title, text, cancelLabel = "Cancel", actionLabel, danger, onCancel, onAction }: {
  open: boolean;
  icon: ReactNode;
  tone?: "primary" | "danger" | "warning";
  title: string;
  text: ReactNode;
  cancelLabel?: string;
  actionLabel: string;
  danger?: boolean;
  onCancel: () => void;
  onAction: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const back = useRef<HTMLElement | null>(null);
  const titleId = useId();
  const textId = useId();
  useEscape(open, ESC_RANK.dialog, onCancel);

  useEffect(() => {
    if (!open) return;
    back.current = document.activeElement as HTMLElement | null;
    const t = window.setTimeout(() => cancel.current?.focus({ preventScroll: true }), 10);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      clearTimeout(t);
      document.body.style.overflow = prev;
      const el = back.current;
      // Back to what opened it, unless the page moved focus on purpose meanwhile.
      window.setTimeout(() => {
        if (el?.isConnected && (document.activeElement === document.body || !document.activeElement)) el.focus({ preventScroll: true });
      }, 0);
    };
  }, [open]);

  if (!open) return null;

  const trap = (e: KeyboardEvent) => {
    if (e.key !== "Tab") return;
    const nodes = Array.from(box.current?.querySelectorAll<HTMLButtonElement>("button:not([disabled])") ?? []);
    if (nodes.length < 2) return;
    const [a, z] = [nodes[0]!, nodes[nodes.length - 1]!];
    if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); }
    else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); }
  };

  const tile = tone === "danger" ? "bg-destructive-soft text-destructive" : tone === "warning" ? "bg-warning-soft text-warning" : "bg-primary-soft text-primary";
  return createPortal(
    <div className="fixed inset-0 z-[80] flex items-center justify-center p-4">
      <div className="anim-fade absolute inset-0 bg-[var(--scrim)]" onClick={onCancel} aria-hidden />
      <div
        ref={box}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={textId}
        onKeyDown={trap}
        className="es-confirm anim-enter relative rounded-2xl bg-panel p-6 shadow-pop"
      >
        <span className={cn("mb-4 grid h-10 w-10 place-items-center rounded-xl [&_svg]:h-[1.125rem] [&_svg]:w-[1.125rem]", tile)} aria-hidden>{icon}</span>
        <h2 id={titleId} className="text-[1.0625rem] font-medium leading-6">{title}</h2>
        <p id={textId} className="mt-1 text-[0.8125rem] leading-5 text-muted-foreground">{text}</p>
        <div className="mt-6 flex flex-wrap justify-end gap-2">
          <Button ref={cancel} variant="outline" className="es-target" onClick={onCancel}>{cancelLabel}</Button>
          <Button variant={danger ? "destructive" : "primary"} className="es-target" onClick={onAction}>{actionLabel}</Button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
