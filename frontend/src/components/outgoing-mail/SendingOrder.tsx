/* featureos:multi-smtp@1.0.0 */
// The Sending order tab: drag, arrows or Make primary change a draft; nothing is used until Save order.
import { useState, type DragEvent } from "react";
import { ArrowDown, ArrowUp, GripVertical, Star } from "lucide-react";
import { Button, Card, CardHeader, EmptyState } from "@/components/ui";
import { cn } from "@/lib/utils";
import { moveItem, rankLabel, sameIds, type MailServer, type Provider } from "@/lib/outgoingMail";
import { ProviderTile, providerLabel, RankPill, StatusPill } from "./parts";

const RULES = [
  <>The <b className="font-medium text-foreground">Primary</b> server is tried first for every email.</>,
  <>If it fails, the <b className="font-medium text-foreground">Secondary</b> is tried, then the 3rd, and so on. The first one that delivers ends it — the email is sent once.</>,
  <><b className="font-medium text-foreground">Inactive</b> servers are skipped. Deactivating is the only way to take a server out of the order.</>,
  <>A server marked <b className="font-medium text-foreground">Failing</b> is still tried in its turn — the thing that was down five minutes ago is often back.</>,
  <>If the recipient address itself is refused, no other server is tried — every server would refuse it too.</>,
  <>Drag a row, use the arrows, or press <b className="font-medium text-foreground">Make primary</b>. Changes apply when you press <b className="font-medium text-foreground">Save order</b>.</>,
];

export function SendingOrder({ servers, providers, draft, setDraft, saving, onSave, onActivate, busyId, canEdit }: {
  servers: MailServer[];
  providers: Provider[];
  /** The unsaved order (server ids), or null when it matches the saved one. */
  draft: number[] | null;
  setDraft: (ids: number[] | null) => void;
  saving: boolean;
  onSave: (ids: number[]) => void;
  onActivate: (s: MailServer) => void;
  busyId: number | null;
  canEdit: boolean;
}) {
  const active = servers.filter((s) => s.enabled);
  const inactive = servers.filter((s) => !s.enabled);
  const saved = active.map((s) => s.id);
  const ids = draft ?? saved;
  const byId = new Map(active.map((s) => [s.id, s]));
  const rows = ids.map((id) => byId.get(id)).filter(Boolean) as MailServer[];
  const [drag, setDrag] = useState<number | null>(null);
  const [drop, setDrop] = useState<{ index: number; after: boolean } | null>(null);
  const [said, setSaid] = useState("");

  const change = (next: number[], message: string) => {
    setDraft(sameIds(next, saved) ? null : next);
    setSaid(message);
  };
  const move = (from: number, to: number) => {
    if (to < 0 || to >= rows.length) return;
    const next = moveItem(ids, from, to);
    change(next, `${rows[from].name} moved to ${rankLabel(to + 1)}.`);
  };

  const onDragOver = (e: DragEvent, index: number) => {
    if (drag === null) return;
    e.preventDefault();
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setDrop({ index, after: e.clientY > r.top + r.height / 2 });
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    if (drag !== null && drop) {
      let to = drop.index + (drop.after ? 1 : 0);
      if (drag < to) to -= 1;
      move(drag, Math.max(0, Math.min(rows.length - 1, to)));
    }
    setDrag(null);
    setDrop(null);
  };

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="min-w-0 space-y-4">
        <Card>
          <CardHeader title="Sending order" description="Every email tries these servers in this order, once each" />
          <p className="sr-only" aria-live="polite">{said}</p>
          {rows.length ? (
            <ol className="space-y-2 px-3 pb-3" onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrop(null); }}>
              {rows.map((s, i) => (
                <li key={s.id} draggable={canEdit && !saving} onDragStart={(e) => { setDrag(i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(s.id)); }}
                  onDragEnd={() => { setDrag(null); setDrop(null); }} onDragOver={(e) => onDragOver(e, i)} onDrop={onDrop}
                  className={cn("relative flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl px-2.5 py-2.5 transition-[background-color,opacity] duration-150",
                    i === 0 ? "bg-primary-soft" : "bg-panel shadow-[inset_0_0_0_1px_var(--border)]", drag === i && "opacity-50")}>
                  {drop?.index === i && drag !== null && (
                    <span aria-hidden className={cn("pointer-events-none absolute inset-x-2 h-[3px] rounded-full bg-primary", drop.after ? "-bottom-[5px]" : "-top-[5px]")} />
                  )}
                  <span aria-hidden className={cn("grid h-8 w-5 place-items-center text-faint", canEdit && "cursor-grab active:cursor-grabbing")}><GripVertical className="h-4 w-4" /></span>
                  <ProviderTile provider={s.provider} providers={providers} size={30} />
                  <div className="min-w-0 flex-[1_1_9rem]">
                    <p className="truncate text-sm font-medium" title={s.name}>{s.name}</p>
                    <p className="truncate text-xs text-faint">{providerLabel(s.provider, providers)}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <RankPill position={i + 1} />
                    <StatusPill status={s.status} />
                    {!draft && <span className="font-mono text-[0.6875rem] text-faint tabular-nums">priority {s.priority}</span>}
                  </div>
                  <div className="ml-auto flex items-center gap-1">
                    {i > 0 && (
                      <Button size="sm" variant="ghost" disabled={!canEdit || saving} onClick={() => {
                        const next = [s.id, ...ids.filter((x) => x !== s.id)];
                        change(next, `${s.name} moved to Primary.`);
                      }}><Star /> Make primary</Button>
                    )}
                    <Button size="icon" variant="ghost" disabled={!canEdit || saving || i === 0} aria-label={`Move ${s.name} up`} onClick={() => move(i, i - 1)}><ArrowUp /></Button>
                    <Button size="icon" variant="ghost" disabled={!canEdit || saving || i === rows.length - 1} aria-label={`Move ${s.name} down`} onClick={() => move(i, i + 1)}><ArrowDown /></Button>
                  </div>
                </li>
              ))}
            </ol>
          ) : (
            <EmptyState title="No active servers" description="Nothing can be sent. Activate a server below, or add one on the Servers tab." />
          )}
        </Card>

        {draft && (
          <div className="anim-fade sticky bottom-4 z-10 flex flex-wrap items-center gap-3 rounded-xl bg-foreground px-4 py-3 text-background shadow-pop" role="region" aria-label="Unsaved order">
            <p className="min-w-0 flex-1 text-[0.8125rem]"><b className="font-medium">Order changed.</b> Nothing is used until you save.</p>
            <Button size="sm" variant="ghost" className="text-background hover:bg-background/10" disabled={saving} onClick={() => { setDraft(null); setSaid("Order changes discarded."); }}>Discard</Button>
            <Button size="sm" className="bg-background text-foreground hover:bg-background/90" loading={saving} onClick={() => onSave(draft)}>Save order</Button>
          </div>
        )}

        {inactive.length > 0 && (
          <Card>
            <CardHeader title={`Not in rotation (${inactive.length})`} description="Inactive servers are never used to send" />
            <ul className="space-y-2 px-3 pb-3">
              {inactive.map((s) => (
                <li key={s.id} className="flex flex-wrap items-center gap-3 rounded-xl bg-sunken px-2.5 py-2.5 shadow-[inset_0_0_0_1px_var(--border)]">
                  <ProviderTile provider={s.provider} providers={providers} size={30} />
                  <div className="min-w-0 flex-[1_1_9rem]">
                    <p className="truncate text-sm font-medium text-muted-foreground" title={s.name}>{s.name}</p>
                    <p className="truncate text-xs text-faint">{providerLabel(s.provider, providers)}</p>
                  </div>
                  <RankPill position={null} />
                  <Button size="sm" variant="outline" className="ml-auto" loading={busyId === s.id} disabled={!canEdit || saving}
                    aria-label={`Activate ${s.name}`} onClick={() => onActivate(s)}>Activate</Button>
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>

      <Card className="h-fit">
        <CardHeader title="How the order works" />
        <ol className="space-y-3 px-5 pb-5 text-[0.8125rem] leading-5 text-muted-foreground">
          {RULES.map((r, i) => (
            <li key={i} className="flex gap-2.5">
              <span className="mt-0.5 grid h-4.5 w-4.5 shrink-0 place-items-center rounded-full bg-sunken font-mono text-[0.6875rem] text-faint shadow-[inset_0_0_0_1px_var(--border)]">{i + 1}</span>
              <span>{r}</span>
            </li>
          ))}
        </ol>
      </Card>
    </div>
  );
}
