/* featureos:multi-smtp@1.0.0 */
// The Servers tab: filter chips, search and one card per server (active ones in sending order, then inactive).
import { useMemo, useState } from "react";
import { CheckCircle2, Lock, Mail, Pencil, PlugZap, Plus, Search, Send, Trash2, XCircle } from "lucide-react";
import { Button, Card, EmptyState, Switch } from "@/components/ui";
import { SearchInput } from "@/components/ListControls";
import { useNow } from "@/lib/motion";
import { cn, formatDate, relativeTime } from "@/lib/utils";
import { ENCRYPTION_SHORT, maskUsername, type MailServer, type Provider } from "@/lib/outgoingMail";
import { Fact, ProviderTile, providerLabel, RankPill, StatusPill } from "./parts";

type Chip = "all" | "active" | "inactive" | "failing";

export interface CardActions {
  edit: (s: MailServer) => void;
  remove: (s: MailServer) => void;
  check: (s: MailServer) => void;
  test: (s: MailServer) => void;
  toggle: (s: MailServer, on: boolean) => void;
}

export function ServersTab({ servers, providers, busyId, flashId, actions, onAdd, canEdit }: {
  servers: MailServer[];
  providers: Provider[];
  busyId: number | null;
  flashId: number | null;
  actions: CardActions;
  onAdd: () => void;
  canEdit: boolean;
}) {
  const [chip, setChip] = useState<Chip>("all");
  const [q, setQ] = useState("");
  const counts = {
    all: servers.length,
    active: servers.filter((s) => s.enabled).length,
    inactive: servers.filter((s) => !s.enabled).length,
    failing: servers.filter((s) => s.status === "FAILING").length,
  };
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return servers.filter((s) => {
      if (chip === "active" && !s.enabled) return false;
      if (chip === "inactive" && s.enabled) return false;
      if (chip === "failing" && s.status !== "FAILING") return false;
      if (!needle) return true;
      return [s.name, s.host, providerLabel(s.provider, providers), s.fromEmail, s.fromName].some((v) => v.toLowerCase().includes(needle));
    });
  }, [servers, chip, q, providers]);

  if (!servers.length) {
    return (
      <Card>
        <EmptyState icon={<Mail />} title="No mail can be sent"
          description="There are no SMTP servers yet, so sign-in codes, export links and page performance alerts have nowhere to go. Add one to start sending."
          action={<Button onClick={onAdd} disabled={!canEdit}><Plus className="h-4 w-4" /> Add SMTP server</Button>} />
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="Show servers" className="flex flex-wrap gap-1.5">
          {(["all", "active", "inactive", "failing"] as Chip[]).map((c) => (
            <button key={c} type="button" aria-pressed={chip === c} onClick={() => setChip(c)}
              className={cn("inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[0.8125rem] transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                chip === c ? "bg-panel text-foreground shadow-raise" : "text-muted-foreground hover:bg-hover hover:text-foreground")}>
              {{ all: "All", active: "Active", inactive: "Inactive", failing: "Failing" }[c]}
              <span className="font-mono text-xs text-faint tabular-nums">{counts[c]}</span>
            </button>
          ))}
        </div>
        <SearchInput className="ml-auto w-full sm:w-64" value={q} onChange={setQ} delay={0} placeholder="Search servers" label="Search servers by name, host, provider or sender" />
      </div>
      {shown.length ? (
        <div className="grid gap-4 min-[900px]:grid-cols-2">
          {shown.map((s) => (
            <ServerCard key={s.id} server={s} providers={providers} busy={busyId === s.id} flash={flashId === s.id} actions={actions} canEdit={canEdit} />
          ))}
        </div>
      ) : (
        <Card>
          <EmptyState icon={<Search />} title="No servers match"
            action={<Button variant="outline" onClick={() => { setQ(""); setChip("all"); }}>Clear search and filter</Button>} />
        </Card>
      )}
    </div>
  );
}

function ServerCard({ server: s, providers, busy, flash, actions, canEdit }: {
  server: MailServer; providers: Provider[]; busy: boolean; flash: boolean; actions: CardActions; canEdit: boolean;
}) {
  useNow(60_000); // "12 min ago" stays true while the page is open
  // A failure that a later success replaced is history, not a problem (unless the stored password cannot be read).
  const recovered = !s.passwordUnreadable && !!s.lastSuccessAt && !!s.lastFailureAt && Date.parse(s.lastSuccessAt) > Date.parse(s.lastFailureAt);
  return (
    <Card className={cn("flex min-w-0 flex-col transition-[transform,box-shadow] duration-200 ease-out motion-safe:hover:-translate-y-0.5",
      !s.enabled && "bg-sunken shadow-[inset_0_0_0_1px_var(--border)]", flash && "smtp-flash")}>
      <div className="flex items-start gap-3 px-5 pb-3 pt-4">
        <ProviderTile provider={s.provider} providers={providers} />
        <div className="min-w-0 flex-1">
          <h3 className={cn("truncate text-sm font-medium leading-5", !s.enabled && "text-muted-foreground")} title={s.name}>{s.name}</h3>
          <p className="truncate text-xs text-faint">{providerLabel(s.provider, providers)}</p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <RankPill position={s.position} />
            <StatusPill status={s.status} />
          </div>
        </div>
        <div className="-mr-2 -mt-1 flex shrink-0">
          <Button variant="ghost" size="icon" className="text-faint hover:text-foreground" title="Edit" aria-label={`Edit ${s.name}`}
            disabled={!canEdit} onClick={() => actions.edit(s)}><Pencil /></Button>
          <Button variant="ghost" size="icon" className="text-faint hover:text-destructive" title="Delete" aria-label={`Delete ${s.name}`}
            disabled={!canEdit} onClick={() => actions.remove(s)}><Trash2 /></Button>
        </div>
      </div>

      <dl className={cn("grid grid-cols-1 gap-x-5 gap-y-3 px-5 pb-4 sm:grid-cols-2", !s.enabled && "opacity-80")}>
        <Fact label="Host" mono title={s.host}>{s.host}</Fact>
        <Fact label="Port · Encryption">{s.port} · {ENCRYPTION_SHORT[s.encryption] ?? s.encryption}</Fact>
        <Fact label="Username" mono title={s.username ? "Partly hidden" : undefined}>{maskUsername(s.username)}</Fact>
        <Fact label="Password">
          {s.hasPassword && !s.passwordUnreadable
            ? <span className="inline-flex items-center gap-1.5"><Lock className="h-3.5 w-3.5 text-faint" aria-hidden /> Stored, never shown</span>
            : s.username
              ? <span className="text-destructive">{s.passwordUnreadable ? "Unreadable — enter it again" : "Not set"}</span>
              : <span className="text-muted-foreground">Not needed</span>}
        </Fact>
        <Fact label="Sends as" title={`${s.fromName} <${s.fromEmail}>`}>{s.fromName} <span className="text-faint">&lt;{s.fromEmail}&gt;</span></Fact>
      </dl>

      <div className="mx-5 mb-4 space-y-1.5 rounded-lg bg-sunken px-3.5 py-2.5 text-[0.78125rem] leading-5 shadow-[inset_0_0_0_1px_var(--border)]" aria-live="polite">
        {s.lastSuccessAt ? (
          <p className="flex items-start gap-2"><CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" aria-hidden />
            <span>Last successful test or send: <time dateTime={s.lastSuccessAt} title={formatDate(s.lastSuccessAt, true)}>{relativeTime(s.lastSuccessAt)}</time></span></p>
        ) : !s.lastFailureAt && <p className="text-faint">Not tested yet</p>}
        {(s.lastFailureAt || s.passwordUnreadable) && s.lastError && (
          <p className={cn("flex items-start gap-2", recovered && "text-faint")}><XCircle className={cn("mt-0.5 h-3.5 w-3.5 shrink-0", recovered ? "text-faint" : "text-destructive")} aria-hidden />
            <span className="min-w-0 [overflow-wrap:anywhere]">
              {recovered ? "Earlier failure" : "Last failure"}{s.lastFailureAt && <> <time dateTime={s.lastFailureAt} title={formatDate(s.lastFailureAt, true)}>{relativeTime(s.lastFailureAt)}</time></>} — {s.lastError}
              {!recovered && s.consecutiveFailures >= 2 && <span className="text-faint"> ({s.consecutiveFailures} in a row)</span>}
            </span></p>
        )}
      </div>

      <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-border px-5 py-3 max-sm:[&>button]:flex-1">
        <Button size="sm" variant="outline" disabled={!canEdit} onClick={() => actions.check(s)} aria-label={`Test connection of ${s.name}`}>
          <PlugZap /> Test connection
        </Button>
        <Button size="sm" variant="outline" disabled={!canEdit} onClick={() => actions.test(s)} aria-label={`Send a test email through ${s.name}`}>
          <Send /> Send test email
        </Button>
        <div className="ml-auto flex items-center gap-2.5 max-sm:w-full max-sm:justify-between">
          <span className="text-[0.8125rem] text-muted-foreground">{s.enabled ? "Active" : "Inactive"}</span>
          <Switch checked={s.enabled} disabled={busy || !canEdit} onChange={(v) => actions.toggle(s, v)} label={`Use ${s.name} for sending`} />
        </div>
      </div>
    </Card>
  );
}
