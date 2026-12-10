/* featureos:multi-smtp@1.0.0 */
// Settings → Outgoing email: several SMTP servers, tried in order, with automatic failover. Super admin only.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, CheckCircle2, Layers, Plus, Power, Server, Star, XCircle } from "lucide-react";
import { Button, Card, EmptyState, ErrorState, Skeleton, Tabs } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import {
  KEYS, mailApi, rankLabel, sameSet, whoMoved,
  type MailServer, type ServerForm,
} from "@/lib/outgoingMail";
import { Activity } from "./Activity";
import { CheckDialog, TestEmailDialog, type TestTarget } from "./CheckAndTest";
import { DeactivateOnlyDialog, DeactivatePrimaryDialog, DeleteDialog } from "./Lifecycle";
import { providerLabel } from "./parts";
import { SendingOrder } from "./SendingOrder";
import { ServerFormDialog } from "./ServerFormDialog";
import { ServersTab } from "./ServersTab";
import { Simulator } from "./Simulator";
import "./mail.css";

type View = "servers" | "order" | "simulator" | "activity";
const VIEWS: { value: View; label: string }[] = [
  { value: "servers", label: "Servers" },
  { value: "order", label: "Sending order" },
  { value: "simulator", label: "Failover simulator" },
  { value: "activity", label: "Activity" },
];

// Phones: two, the Primary across, two. Tablets: three, then two wider. Desktop: five in a row.
const TILE_SPAN = [
  "md:col-span-2 xl:col-span-1", "md:col-span-2 xl:col-span-1", "max-md:col-span-2 md:col-span-2 xl:col-span-1",
  "md:col-span-3 xl:col-span-1", "md:col-span-3 xl:col-span-1",
];

const message = (e: unknown) => (e instanceof Error ? e.message : "Request failed");

export function OutgoingEmail() {
  const qc = useQueryClient();
  const { user } = useAuth();
  const servers = useQuery({ queryKey: KEYS.servers, queryFn: mailApi.servers });
  const providers = useQuery({ queryKey: KEYS.providers, queryFn: mailApi.providers, staleTime: Infinity });
  const caps = useQuery({ queryKey: KEYS.capabilities, queryFn: mailApi.capabilities, staleTime: Infinity });
  const eventCount = useQuery({ queryKey: [...KEYS.events, "count"], queryFn: mailApi.eventCount });
  const [view, setView] = useState<View>("servers");
  const [draft, setDraft] = useState<number[] | null>(null);
  const [form, setForm] = useState<{ editing: MailServer | null } | null>(null);
  const [checking, setChecking] = useState<MailServer | null>(null);
  const [testing, setTesting] = useState<TestTarget | null>(null);
  const [removing, setRemoving] = useState<MailServer | null>(null);
  const [newPrimaryFor, setNewPrimaryFor] = useState<MailServer | null>(null);
  const [onlyOne, setOnlyOne] = useState<MailServer | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [flashId, setFlashId] = useState<number | null>(null);
  const flashTimer = useRef<number | null>(null);

  const list = useMemo(() => servers.data ?? [], [servers.data]);
  const active = useMemo(() => list.filter((s) => s.enabled), [list]);
  const providerList = providers.data ?? [];
  const development = !!caps.data?.development;
  const canEdit = caps.data?.encryptionAvailable !== false;

  // A change to the list (a server added, switched on or off, deleted) drops an unsaved order: it would be stale.
  const activeKey = active.map((s) => s.id).join(",");
  useEffect(() => {
    if (draft && !sameSet(draft, active.map((s) => s.id))) {
      setDraft(null);
      toast.info("The server list changed, so the unsaved sending order was discarded.");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey]);
  useEffect(() => () => { if (flashTimer.current) clearTimeout(flashTimer.current); }, []);

  const refresh = (updated?: MailServer[]) => {
    if (updated) qc.setQueryData(KEYS.servers, updated);
    qc.invalidateQueries({ queryKey: KEYS.servers });
    qc.invalidateQueries({ queryKey: KEYS.events });
    qc.invalidateQueries({ queryKey: ["login-code-available"] });
  };
  const flash = (id: number) => {
    setFlashId(id);
    if (flashTimer.current) clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => setFlashId(null), 1300);
  };
  const othersThan = (s: MailServer | null) => (s ? active.filter((x) => x.id !== s.id) : []);
  const staleOrder = (e: unknown) => {
    if (e instanceof ApiError && e.code === "ORDER_STALE") {
      toast.error("The server list changed. It has been reloaded — try again.");
      setDraft(null);
      refresh();
      return true;
    }
    return false;
  };

  const toggle = useMutation({
    mutationFn: ({ s, on }: { s: MailServer; on: boolean }) => mailApi.update(s.id, { enabled: on }),
    onMutate: ({ s }) => setBusyId(s.id),
    onSettled: () => setBusyId(null),
    onSuccess: (srv, { s, on }) => {
      const after = on ? [...active, srv] : active.filter((x) => x.id !== s.id);
      toast.success(on
        ? `${srv.name} is active and was added at the end of the sending order (${rankLabel(srv.position)}).`
        : `${srv.name} is inactive and will not be used to send. ${whoMoved(active, after)}`.trim());
      flash(srv.id);
      refresh();
    },
    onError: (e) => toast.error(message(e)),
  });

  const saveOrder = useMutation({
    mutationFn: ({ ids, disableId }: { ids: number[]; disableId?: number }) => mailApi.order(ids, disableId),
    onSuccess: (srvs, { disableId }) => {
      const before = active;
      const after = srvs.filter((s) => s.enabled);
      const off = disableId ? before.find((s) => s.id === disableId) : null;
      const moved = whoMoved(before, after);
      toast.success(off ? `${off.name} is inactive. ${moved}`.trim() : moved || "Sending order saved.");
      setDraft(null);
      setNewPrimaryFor(null);
      refresh(srvs);
    },
    onError: (e) => { if (!staleOrder(e)) toast.error(message(e)); },
  });

  const remove = useMutation({
    mutationFn: async ({ s, newPrimary }: { s: MailServer; newPrimary: number | null }) => {
      await mailApi.remove(s.id);
      const rest = othersThan(s);
      if (newPrimary && rest[0] && rest[0].id !== newPrimary) {
        try {
          await mailApi.order([newPrimary, ...rest.map((x) => x.id).filter((id) => id !== newPrimary)]);
        } catch {
          return { s, orderFailed: rest[0].name };
        }
      }
      return { s, orderFailed: null as string | null, newPrimary };
    },
    onSuccess: ({ s, orderFailed, newPrimary }) => {
      setRemoving(null);
      if (orderFailed) {
        toast.warning(`${s.name} was deleted, but the new order could not be saved, so ${orderFailed} is now Primary.`);
      } else {
        const rest = othersThan(s);
        const chosen = newPrimary ? rest.find((x) => x.id === newPrimary) : null;
        const after = chosen ? [chosen, ...rest.filter((x) => x.id !== chosen.id)] : rest;
        toast.success(`${s.name} was deleted. ${s.enabled ? whoMoved(active, after) : ""}`.trim());
      }
      refresh();
    },
    onError: (e) => toast.error(message(e)),
  });

  const actions = {
    edit: (s: MailServer) => setForm({ editing: s }),
    remove: (s: MailServer) => setRemoving(s),
    check: (s: MailServer) => setChecking(s),
    test: (s: MailServer) => setTesting({ kind: "server", server: s }),
    toggle: (s: MailServer, on: boolean) => {
      if (on) return toggle.mutate({ s, on });
      if (s.position === 1 && active.length > 1) return setNewPrimaryFor(s);
      if (active.length === 1) return setOnlyOne(s);
      toggle.mutate({ s, on });
    },
  };

  const header = (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0 max-w-2xl">
        <h2 className="text-base font-medium">Outgoing email</h2>
        <p className="mt-0.5 text-[0.8125rem] leading-5 text-muted-foreground">
          Sign-in codes, export links and page performance alerts go out through these servers. Each email tries them in
          order and the first that works sends it, once.
        </p>
      </div>
      <Button onClick={() => setForm({ editing: null })} disabled={!canEdit || !providers.data}><Plus className="h-4 w-4" /> Add SMTP server</Button>
    </div>
  );

  if (servers.isError || providers.isError) {
    const err = servers.error ?? providers.error;
    if (err instanceof ApiError && err.status === 403) {
      return <Card><EmptyState icon={<Server />} title="Only the super admin manages outgoing email" /></Card>;
    }
    return <>{header}<ErrorState error={err} onRetry={() => { servers.refetch(); providers.refetch(); }} /></>;
  }
  if (!servers.data || !providers.data) {
    return (
      <>
        {header}
        <div className="grid grid-cols-2 gap-3 md:grid-cols-6 xl:grid-cols-5">
          {Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className={cn("h-27", TILE_SPAN[i])} />)}
        </div>
        <Skeleton className="mt-6 h-8 w-96 max-w-full" />
        <div className="mt-4 grid gap-4 min-[900px]:grid-cols-2"><Skeleton className="h-80" /><Skeleton className="h-80" /></div>
      </>
    );
  }

  const primary = active[0] ?? null;
  const healthy = list.filter((s) => s.status === "WORKING").length;
  const failing = list.filter((s) => s.status === "FAILING").length;

  return (
    <>
      {header}
      {!canEdit && (
        <p role="alert" className="mb-4 flex items-start gap-2 rounded-lg bg-warning-soft px-3.5 py-2.5 text-[0.8125rem] leading-5">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />
          Passwords cannot be stored because no encryption key is available. Set CREDENTIALS_KEY (or JWT_SECRET) in the backend .env and restart.
        </p>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6 xl:grid-cols-5">
        <Tile className={TILE_SPAN[0]} icon={<Server />} label="SMTP servers" value={list.length} hint={`${list.length - active.length} inactive`} />
        <Tile className={TILE_SPAN[1]} icon={<Layers />} label="Active" value={active.length} hint="used for sending" />
        <Tile className={TILE_SPAN[2]} icon={<Star />} label="Primary server"
          value={primary ? <span className="block truncate text-[1.25rem] leading-8" title={primary.name}>{primary.name}</span> : "None"}
          hint={primary ? providerLabel(primary.provider, providerList) : <span className="text-destructive">No active server — no mail can be sent</span>} />
        <Tile className={TILE_SPAN[3]} icon={<CheckCircle2 />} label="Healthy" value={healthy} hint="last attempt worked" />
        <Tile className={TILE_SPAN[4]} icon={failing ? <XCircle /> : <Power />} label="Failing" value={failing}
          hint={failing ? <span className="text-destructive">needs a look</span> : "nothing failing"} />
      </div>

      <div className="mb-4 mt-6">
        <Tabs value={view} onChange={setView} className="max-sm:[scrollbar-width:none] max-sm:[&::-webkit-scrollbar]:hidden" items={VIEWS.map((v) => ({
          value: v.value,
          // On phones two names are shortened so the four tabs and their counts fit a 360px screen.
          label: v.value === "order"
            ? <span className="inline-flex items-center gap-1.5"><Short phone="Order" full={v.label} />
                {draft && <span aria-label="unsaved changes" className="h-1.5 w-1.5 rounded-full bg-warning" />}</span>
            : v.value === "simulator" ? <Short phone="Simulator" full={v.label} />
              : v.value === "servers" ? <Counted label={v.label} n={list.length} />
              : v.value === "activity" ? <Counted label={v.label} n={eventCount.data} />
              : v.label,
        }))} />
      </div>

      <div role="tabpanel" aria-label={VIEWS.find((v) => v.value === view)?.label}>
        {view === "servers" && (
          <ServersTab servers={list} providers={providerList} busyId={busyId} flashId={flashId} actions={actions}
            canEdit={canEdit} onAdd={() => setForm({ editing: null })} />
        )}
        {view === "order" && (
          <SendingOrder servers={list} providers={providerList} draft={draft} setDraft={setDraft} saving={saveOrder.isPending}
            onSave={(ids) => saveOrder.mutate({ ids })} onActivate={(s) => toggle.mutate({ s, on: true })} busyId={busyId} canEdit={canEdit} />
        )}
        {view === "simulator" && (
          <Simulator servers={list} providers={providerList} defaultTo={user?.email ?? ""} hasDraft={!!draft}
            onRan={() => qc.invalidateQueries({ queryKey: KEYS.events })} />
        )}
        {view === "activity" && <Activity />}
      </div>

      <ServerFormDialog open={!!form} editing={form?.editing ?? null} providers={providerList} development={development}
        onClose={() => setForm(null)}
        onSaved={(s, created) => {
          setForm(null);
          flash(s.id);
          toast.success(created
            ? `${s.name} was added${s.position ? ` as ${rankLabel(s.position)}` : " (inactive)"}. The connection was checked first.`
            : `Changes to ${s.name} were saved.`);
          refresh();
        }}
        onTest={(f: ServerForm) => setTesting({ kind: "config", form: f })} />
      <CheckDialog server={checking} onClose={(changed) => { const s = checking; setChecking(null); if (changed && s) { flash(s.id); refresh(); } }} />
      <TestEmailDialog target={testing} defaultTo={user?.email ?? ""}
        onClose={(changed) => { const t = testing; setTesting(null); if (changed && t?.kind === "server") { flash(t.server.id); refresh(); } else if (changed) refresh(); }} />
      <DeactivatePrimaryDialog server={newPrimaryFor} others={othersThan(newPrimaryFor)} providers={providerList} busy={saveOrder.isPending}
        onCancel={() => setNewPrimaryFor(null)}
        onConfirm={(id) => newPrimaryFor && saveOrder.mutate({
          ids: [id, ...othersThan(newPrimaryFor).map((x) => x.id).filter((x) => x !== id)], disableId: newPrimaryFor.id,
        })} />
      <DeactivateOnlyDialog server={onlyOne} busy={toggle.isPending}
        onCancel={() => setOnlyOne(null)}
        onConfirm={() => { if (onlyOne) toggle.mutate({ s: onlyOne, on: false }, { onSettled: () => setOnlyOne(null) }); }} />
      <DeleteDialog server={removing} others={othersThan(removing)} providers={providerList} busy={remove.isPending}
        onCancel={() => setRemoving(null)}
        onConfirm={(newPrimary) => removing && remove.mutate({ s: removing, newPrimary })} />
    </>
  );
}

function Short({ phone, full }: { phone: string; full: string }) {
  return <><span className="sm:hidden">{phone}</span><span className="max-sm:hidden">{full}</span></>;
}

/** A tab name with its count, quiet and tabular, like the filter chips. */
function Counted({ label, n }: { label: string; n: number | undefined }) {
  return <span className="inline-flex items-baseline gap-1.5">{label}{n !== undefined && <span className="font-mono text-[0.6875rem] text-faint tabular-nums">{n > 999 ? "999+" : n}</span>}</span>;
}

function Tile({ icon, label, value, hint, className }: { icon: ReactNode; label: string; value: ReactNode; hint: ReactNode; className?: string }) {
  return (
    <div className={cn("rise flex min-w-0 flex-col rounded-[14px] bg-card px-4.5 py-4 shadow-card", className)}>
      <p className="flex items-center gap-1.5 text-[0.8125rem] leading-[1.125rem] text-muted-foreground [&_svg]:h-3.5 [&_svg]:w-3.5 [&_svg]:shrink-0">
        {icon}{label}
      </p>
      <div className="mt-auto pt-3 text-[1.75rem] font-medium leading-8 tracking-[-0.02em] tabular-nums">{value}</div>
      <p className="mt-1 min-h-4.5 truncate text-[0.78125rem] leading-[1.125rem] text-faint">{hint}</p>
    </div>
  );
}
