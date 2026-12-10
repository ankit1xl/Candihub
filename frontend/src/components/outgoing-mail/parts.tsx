/* featureos:multi-smtp@1.0.0 */
// Small pieces shared by the Outgoing email screens.
import type { ReactNode } from "react";
import { AlertTriangle, Check, CheckCircle2, Circle, Loader2, Minus, Star, X, XCircle } from "lucide-react";
import { Badge, Label } from "@/components/ui";
import { cn, formatDate } from "@/lib/utils";
import { rankLabel, statusLabel, statusTone, type Provider } from "@/lib/outgoingMail";

/** The provider's coloured square with its initials (a tile colour, not a brand logo). */
export function ProviderTile({ provider, providers, size = 36 }: { provider: string; providers: Provider[]; size?: number }) {
  const p = providers.find((x) => x.id === provider) ?? providers.find((x) => x.id === "CUSTOM");
  const tile = p?.tile ?? { color: "#5b6470", initials: "—" };
  return (
    <span aria-hidden className="grid shrink-0 place-items-center rounded-[10px] font-medium text-white shadow-[inset_0_0_0_1px_rgb(0_0_0/0.08)]"
      style={{ width: size, height: size, background: tile.color, fontSize: tile.initials.length > 2 ? size * 0.28 : size * 0.36 }}>
      {tile.initials}
    </span>
  );
}

export const providerLabel = (id: string, providers: Provider[]) => providers.find((p) => p.id === id)?.label ?? id;

/** ★ Primary in the brand colour; Secondary, 3rd in line… quiet; Not in rotation dashed. */
export function RankPill({ position }: { position: number | null }) {
  if (position === 1) {
    return <Badge tone="primary"><Star className="fill-current" aria-hidden /> Primary</Badge>;
  }
  if (!position) {
    return (
      <span className="inline-flex h-5.5 items-center whitespace-nowrap rounded-md border border-dashed border-foreground/25 px-1.5 text-xs font-medium leading-none text-muted-foreground">
        Not in rotation
      </span>
    );
  }
  return <Badge>{rankLabel(position)}</Badge>;
}

/** Health is always a word; the colour only backs it up. */
export function StatusPill({ status }: { status: string }) {
  const tone = statusTone(status);
  const Icon = status === "WORKING" ? CheckCircle2 : status === "FAILING" ? XCircle : status === "INACTIVE" ? Minus : Circle;
  return <Badge tone={tone === "warning" ? "warning" : tone}><Icon aria-hidden /> {statusLabel(status)}</Badge>;
}

/** A labelled field with its error underneath, linked for screen readers. */
export function Field({ id, label, hint, error, help, children, className }: {
  id: string; label: string; hint?: ReactNode; error?: string; help?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <div className={className}>
      <Label htmlFor={id} hint={hint}>{label}</Label>
      {children}
      {error ? (
        <p id={`${id}-error`} className="mt-1.5 flex items-start gap-1.5 text-xs leading-4 text-destructive">
          <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden /> <span>{error}</span>
        </p>
      ) : help ? <p id={`${id}-help`} className="mt-1.5 text-xs leading-4 text-faint">{help}</p> : null}
    </div>
  );
}

/** aria props for an input inside <Field>. */
export const fieldAria = (id: string, error?: string, help?: boolean) => ({
  id,
  "aria-invalid": error ? true : undefined,
  "aria-describedby": error ? `${id}-error` : help ? `${id}-help` : undefined,
});

export type StepState = "waiting" | "running" | "done" | "failed" | "skipped";
export interface Step { label: string; state: StepState; note?: string }

export function StepList({ steps }: { steps: Step[] }) {
  return (
    <ol className="space-y-2.5" aria-live="polite">
      {steps.map((s, i) => (
        <li key={i} className={cn("flex items-start gap-2.5 text-[0.8125rem] leading-5 transition-opacity duration-200",
          (s.state === "waiting" || s.state === "skipped") && "opacity-50")}>
          <span className={cn("mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded-full",
            s.state === "done" && "bg-success text-white", s.state === "failed" && "bg-destructive text-white",
            (s.state === "waiting" || s.state === "skipped") && "shadow-[inset_0_0_0_1.5px_var(--border)]")}>
            {s.state === "done" ? <Check className="h-2.5 w-2.5" strokeWidth={3} aria-hidden />
              : s.state === "failed" ? <X className="h-2.5 w-2.5" strokeWidth={3} aria-hidden />
              : s.state === "running" ? <Loader2 className="h-4 w-4 animate-spin text-primary" aria-hidden /> : null}
          </span>
          <span className="min-w-0 [overflow-wrap:anywhere]">
            {s.label}
            <span className="sr-only">: {s.state}</span>
            {s.note && <span className="block text-xs text-faint">{s.note}</span>}
          </span>
        </li>
      ))}
    </ol>
  );
}

/** The outcome of a check or a test, tinted by how it went. */
export function ResultBox({ ok, title, children, at }: { ok: boolean; title: string; children?: ReactNode; at?: string }) {
  return (
    <div role={ok ? "status" : "alert"} className={cn("anim-fade rounded-xl px-4 py-3 text-[0.8125rem] leading-5",
      ok ? "bg-success-soft text-foreground shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--success)_22%,transparent)]"
        : "bg-destructive-soft text-foreground shadow-[inset_0_0_0_1px_color-mix(in_oklab,var(--destructive)_25%,transparent)]")}>
      <p className={cn("flex items-center gap-2 font-medium", ok ? "text-success" : "text-destructive")}>
        {ok ? <CheckCircle2 className="h-4 w-4" aria-hidden /> : <XCircle className="h-4 w-4" aria-hidden />} {title}
      </p>
      {children && <div className="mt-1.5 space-y-1 [overflow-wrap:anywhere]">{children}</div>}
      {at && <p className="mt-1.5 text-xs text-faint">{formatDate(at, true)}</p>}
    </div>
  );
}

/** A two-column fact on a card or in a summary box. */
export function Fact({ label, children, mono, title }: { label: string; children: ReactNode; mono?: boolean; title?: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-faint">{label}</dt>
      <dd title={title} className={cn("mt-0.5 truncate text-[0.8125rem] leading-5", mono && "font-mono text-[0.78125rem]")}>{children}</dd>
    </div>
  );
}
