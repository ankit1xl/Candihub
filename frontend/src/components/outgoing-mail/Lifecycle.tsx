/* featureos:multi-smtp@1.0.0 */
// Taking a server out of the sending order: deactivating the Primary (choose who sends first instead), deactivating
// the only active server, and deleting.
import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { Button, Dialog } from "@/components/ui";
import { cn } from "@/lib/utils";
import { rankLabel, type MailServer, type Provider } from "@/lib/outgoingMail";
import { ProviderTile, providerLabel, StatusPill } from "./parts";

/** Radio cards: who sends first instead. The next server is chosen to start with. */
export function ChoosePrimary({ candidates, providers, value, onChange }: {
  candidates: MailServer[]; providers: Provider[]; value: number | null; onChange: (id: number) => void;
}) {
  // The rank each server ends up with once the chosen one goes first and the rest keep their order.
  const after = value === null ? candidates : [...candidates.filter((s) => s.id === value), ...candidates.filter((s) => s.id !== value)];
  return (
    <div role="radiogroup" aria-label="New primary server" className="space-y-2">
      {candidates.map((s) => {
        const on = value === s.id;
        const rank = after.findIndex((x) => x.id === s.id) + 1;
        return (
          <label key={s.id} className={cn("flex cursor-pointer items-center gap-3 rounded-xl px-3.5 py-3 transition-[background-color,box-shadow] duration-150",
            on ? "bg-primary-soft shadow-[inset_0_0_0_1.5px_var(--primary)]" : "bg-panel shadow-[inset_0_0_0_1px_var(--border)] hover:bg-hover")}>
            <input type="radio" name="new-primary" className="sr-only" checked={on} onChange={() => onChange(s.id)} />
            <span aria-hidden className={cn("grid h-4 w-4 shrink-0 place-items-center rounded-full", on ? "bg-primary" : "shadow-[inset_0_0_0_1.5px_var(--border)]")}>
              {on && <span className="h-1.5 w-1.5 rounded-full bg-white" />}
            </span>
            <ProviderTile provider={s.provider} providers={providers} size={30} />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-medium" title={s.name}>{s.name}</span>
              <span className="block truncate text-xs text-faint">{providerLabel(s.provider, providers)} · will be {rankLabel(rank)}</span>
            </span>
            <StatusPill status={s.status} />
          </label>
        );
      })}
    </div>
  );
}

export function DeactivatePrimaryDialog({ server, others, providers, busy, onCancel, onConfirm }: {
  server: MailServer | null; others: MailServer[]; providers: Provider[]; busy: boolean;
  onCancel: () => void; onConfirm: (newPrimary: number) => void;
}) {
  const [choice, setChoice] = useState<number | null>(null);
  const ids = others.map((o) => o.id).join(",");
  // The next server is chosen to start with; picked again only when the dialog opens for another server or list.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setChoice(others[0]?.id ?? null), [server?.id, ids]);
  if (!server) return null;
  return (
    <Dialog open onClose={() => !busy && onCancel()} title="Choose a new primary server"
      description={`${server.name} is the primary server. Choose which server sends first instead; the rest keep their order.`}
      footer={<>
        <Button variant="outline" disabled={busy} onClick={onCancel}>Cancel</Button>
        <Button loading={busy} disabled={choice == null} onClick={() => choice != null && onConfirm(choice)}>Deactivate and save order</Button>
      </>}>
      <ChoosePrimary candidates={others} providers={providers} value={choice} onChange={setChoice} />
    </Dialog>
  );
}

export function DeactivateOnlyDialog({ server, busy, onCancel, onConfirm }: {
  server: MailServer | null; busy: boolean; onCancel: () => void; onConfirm: () => void;
}) {
  if (!server) return null;
  return (
    <Dialog open onClose={() => !busy && onCancel()} title="Deactivate the only active server?"
      footer={<>
        <Button variant="outline" disabled={busy} onClick={onCancel}>Cancel</Button>
        <Button variant="destructive" loading={busy} onClick={onConfirm}>Deactivate</Button>
      </>}>
      <p className="text-sm leading-6 text-muted-foreground">
        After this, <b className="font-medium text-foreground">no email can be sent</b> — sign-in codes, export links and page
        performance alerts will all fail until another server is active.
      </p>
    </Dialog>
  );
}

export function DeleteDialog({ server, others, providers, busy, onCancel, onConfirm }: {
  server: MailServer | null; others: MailServer[]; providers: Provider[]; busy: boolean;
  onCancel: () => void; onConfirm: (newPrimary: number | null) => void;
}) {
  const [choice, setChoice] = useState<number | null>(null);
  const ids = others.map((o) => o.id).join(",");
  // The next server is chosen to start with; picked again only when the dialog opens for another server or list.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => setChoice(others[0]?.id ?? null), [server?.id, ids]);
  if (!server) return null;
  const primary = server.position === 1;
  const only = server.enabled && others.length === 0;
  return (
    <Dialog open onClose={() => !busy && onCancel()} title="Delete SMTP server"
      footer={<>
        <Button variant="outline" disabled={busy} onClick={onCancel}>Cancel</Button>
        <Button variant="destructive" loading={busy} onClick={() => onConfirm(primary && others.length ? choice : null)}>Delete server</Button>
      </>}>
      <div className="space-y-4 text-sm leading-6">
        <p className="text-muted-foreground">
          Delete <b className="font-medium text-foreground [overflow-wrap:anywhere]">{server.name}</b>? Its settings and stored password are
          removed. This cannot be undone. Its history stays.
        </p>
        {only && (
          <p role="alert" className="flex items-start gap-2 rounded-lg bg-destructive-soft px-3.5 py-2.5 text-[0.8125rem] leading-5 text-destructive">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden /> This is the only active server. No email can be sent after this.
          </p>
        )}
        {primary && others.length > 0 && (
          <>
            <p className="text-muted-foreground">It is the primary server. Choose which server sends first instead:</p>
            <ChoosePrimary candidates={others} providers={providers} value={choice} onChange={setChoice} />
          </>
        )}
      </div>
    </Dialog>
  );
}
