/* "Fetch older CVs" on the Pipeline page: the dialog that starts a fetch and the strip that follows it.
 * A fetch checks a number of e-mails an inbox received before it started importing. E-mails already checked are
 * skipped on the server, so each fetch reaches further back. */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, History, X } from "lucide-react";
import { api } from "@/lib/api";
import type { FetchOlderInfo, Mailbox, MailFetch } from "@/lib/types";
import { mailboxName } from "@/lib/inbox";
import { cn, formatDate, relativeTime } from "@/lib/utils";
import {
  defaultMailbox, FETCH_DEFAULT, FETCH_MAX, FETCH_PRESETS, fetchBlocker, fetchCounts, fetchProgress, fetchRange, fetchTitle, isActive,
  parseCount, plural,
} from "@/lib/fetchOlder";
import { Button, Dialog, Input, Label, Progress, Select, Skeleton } from "./ui";

/* ---------------------------------------------------------------- the dialog */
export function FetchOlderDialog({ open, onClose, mailboxes, fetches, initialMailbox }: {
  open: boolean;
  onClose: () => void;
  mailboxes: Mailbox[];
  fetches: MailFetch[];
  /** Preselect this inbox (from Settings → Gmail). */
  initialMailbox?: number | null;
}) {
  const qc = useQueryClient();
  const [id, setId] = useState("");
  const [count, setCount] = useState(String(FETCH_DEFAULT));
  const [touched, setTouched] = useState(false);

  // A fresh form each time the dialog opens. Only the opening resets it; live updates of the lists do not.
  useEffect(() => {
    if (!open) return;
    const pick = defaultMailbox(mailboxes, fetches, initialMailbox);
    setId(pick != null ? String(pick) : "");
    setCount(String(FETCH_DEFAULT));
    setTouched(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialMailbox]);

  const selected = mailboxes.find((m) => String(m.id) === id) ?? null;
  const blocker = selected ? fetchBlocker(selected, fetches) : "Choose an inbox";
  const info = useQuery({
    queryKey: ["fetch-older", id],
    queryFn: () => api.get<FetchOlderInfo>(`/pipeline/gmail/mailboxes/${id}/fetch-older`),
    enabled: open && !!id,
    staleTime: 0,
  });
  const n = parseCount(count);
  const start = useMutation({
    mutationFn: (body: { id: string; count: number }) => api.post<MailFetch>(`/pipeline/gmail/mailboxes/${body.id}/fetch-older`, { count: body.count }),
    onSuccess: (f) => {
      toast.success(`Fetching ${plural(f.requested, "older e-mail")} from ${selected ? mailboxName(selected) : f.mailbox}`, {
        description: "Keep working: the CVs appear in the list as they are found",
      });
      qc.invalidateQueries({ queryKey: ["pipeline-summary"] });
      qc.invalidateQueries({ queryKey: ["fetch-older"] });
      onClose();
    },
    onError: (e) => {
      toast.error(e instanceof Error ? e.message : "Could not start the fetch");
      qc.invalidateQueries({ queryKey: ["pipeline-summary"] });
      qc.invalidateQueries({ queryKey: ["fetch-older"] });
    },
  });

  const options = mailboxes.map((m) => {
    const why = fetchBlocker(m, fetches);
    return { value: String(m.id), label: mailboxName(m), description: why ?? (m.label ? m.email ?? undefined : undefined), disabled: !!why };
  });
  const invalid = touched && n === null;
  const canStart = !!selected && !blocker && n !== null && !info.data?.unavailable && !info.data?.active;

  return (
    <Dialog open={open} onClose={onClose} title="Fetch older CVs"
      description="Check e-mails that arrived before an inbox started importing. E-mails already checked are skipped, so every fetch reaches further back"
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button loading={start.isPending} disabled={!canStart}
          onClick={() => { if (selected && n !== null) start.mutate({ id: String(selected.id), count: n }); }}>
          <History className="h-4 w-4" /> {n !== null ? `Check ${plural(n, "e-mail")}` : "Check e-mails"}
        </Button>
      </>}>
      <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); if (canStart && selected && n !== null) start.mutate({ id: String(selected.id), count: n }); }}>
        <div>
          <Label htmlFor="fetch-inbox">Inbox</Label>
          <Select id="fetch-inbox" value={id} onChange={setId} options={options} placeholder="Choose an inbox" className="w-full" />
        </div>

        {selected && <InboxFacts info={info.data} loading={info.isLoading} error={info.error} blocker={blocker} />}

        <div>
          <Label htmlFor="fetch-count" hint={`(1 to ${FETCH_MAX.toLocaleString("en-US")})`}>E-mails to check</Label>
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Common amounts">
            {FETCH_PRESETS.map((p) => {
              const on = n === p;
              return (
                <button key={p} type="button" aria-pressed={on} onClick={() => { setCount(String(p)); setTouched(true); }}
                  className={cn(
                    "tabular h-8 rounded-lg px-3 text-[0.8125rem] transition-colors duration-150",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    on ? "bg-primary-soft font-medium text-primary shadow-[inset_0_0_0_1px_var(--primary)]"
                      : "text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)] hover:bg-hover hover:text-foreground",
                  )}>
                  {p.toLocaleString("en-US")}
                </button>
              );
            })}
            <Input id="fetch-count" type="number" inputMode="numeric" min={1} max={FETCH_MAX} step={1} value={count}
              aria-label="Number of e-mails" aria-invalid={invalid || undefined} aria-describedby="fetch-count-help"
              className={cn("tabular h-8 w-24", invalid && "shadow-[inset_0_0_0_1px_var(--destructive)]")}
              onChange={(e) => setCount(e.target.value)} onBlur={() => setTouched(true)} />
          </div>
          <p id="fetch-count-help" className={cn("mt-2 text-xs", invalid ? "text-destructive" : "text-faint")}>
            {invalid ? `Enter a whole number from 1 to ${FETCH_MAX.toLocaleString("en-US")}`
              : "Newest first. Only e-mails with a PDF or Word attachment count. Each new CV is read by AI once; a CV already on file costs nothing"}
          </p>
        </div>
      </form>
    </Dialog>
  );
}

function InboxFacts({ info, loading, error, blocker }: { info?: FetchOlderInfo; loading: boolean; error: unknown; blocker: string | null }) {
  if (loading) return <Skeleton className="h-[4.5rem]" />;
  if (error || !info) {
    return <p role="alert" className="text-[0.8125rem] text-destructive">{error instanceof Error ? error.message : "Could not load this inbox"}</p>;
  }
  const problem = info.unavailable ?? (info.active ? null : blocker !== "Fetching now" ? blocker : null);
  const noneLeft = !info.active && info.last?.status === "completed" && info.last.exhausted;
  return (
    <div className="space-y-1.5 rounded-lg bg-sunken px-3.5 py-3 text-[0.8125rem] leading-5 text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
      <p>
        Reads e-mails received before <b className="font-medium text-foreground">{formatDate(info.received_before)}</b>, when this
        inbox started importing. Newer e-mails are checked automatically
      </p>
      <p>
        {info.already_checked > 0
          ? <><b className="tabular font-medium text-foreground">{info.already_checked.toLocaleString("en-US")}</b> older e-mail{info.already_checked === 1 ? " was" : "s were"} checked
              before{info.oldest_checked ? `, back to ${formatDate(info.oldest_checked)}` : ""}. They are skipped</>
          : "No older e-mails checked yet"}
      </p>
      {info.active && (
        <p className="text-foreground">
          Fetching now: {fetchCounts(info.active)}{info.active.requested_by ? ` (started by ${info.active.requested_by})` : ""}
        </p>
      )}
      {noneLeft && info.last && (
        <p className="text-warning">The last fetch, {relativeTime(info.last.finished_at)}, found no older e-mails left in this inbox</p>
      )}
      {problem && <p className="flex items-start gap-1.5 text-destructive"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{problem}</p>}
    </div>
  );
}

/* ---------------------------------------------------------------- the strip on the Pipeline page */
// Finished fetches someone closed in this tab. Kept in memory only (no browser storage): the server stops listing
// them 30 minutes after they finish anyway.
const dismissed = new Set<number>();

export function FetchStrip({ fetches, mailboxes, canManage }: { fetches: MailFetch[]; mailboxes: Mailbox[]; canManage: boolean }) {
  const qc = useQueryClient();
  const [, rerender] = useState(0);
  const cancel = useMutation({
    mutationFn: (id: number) => api.post<MailFetch>(`/pipeline/gmail/fetches/${id}/cancel`),
    onSuccess: (f) => {
      toast.success(`Stopped. ${plural(f.checked, "e-mail")} checked, ${plural(f.imported, "new CV")} kept`);
      qc.invalidateQueries({ queryKey: ["pipeline-summary"] });
    },
    onError: (e) => {
      toast.error(e instanceof Error ? e.message : "Could not stop the fetch");
      qc.invalidateQueries({ queryKey: ["pipeline-summary"] });
    },
  });
  const shown = fetches.filter((f) => isActive(f) || !dismissed.has(f.id));
  if (!shown.length) return null;
  const names = new Map(mailboxes.map((m) => [m.id, mailboxName(m)]));

  return (
    <ul className="-mt-3 mb-5 space-y-2" aria-label="Older e-mails being fetched">
      {shown.map((f) => {
        const name = (f.mailbox_id != null ? names.get(f.mailbox_id) : null) ?? f.mailbox;
        const active = isActive(f);
        const failed = f.status === "failed";
        const range = fetchRange(f);
        return (
          <li key={f.id} role={failed ? "alert" : "status"}
            className={cn("rounded-lg px-3.5 py-2.5 text-[0.8125rem]",
              failed ? "bg-destructive-soft text-destructive" : "bg-sunken text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]")}>
            <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
              {failed ? <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                : <History className={cn("mt-0.5 h-4 w-4 shrink-0", active ? "text-primary" : "text-faint")} />}
              <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                <p className={cn("font-medium", failed ? "text-destructive" : "text-foreground")}>{fetchTitle(f, name)}</p>
                <p className="tabular mt-0.5">{failed ? f.error ?? "Unknown error" : fetchCounts(f)}</p>
                {active && f.error && <p className="mt-0.5 text-warning">{f.error}</p>}
                {failed && f.checked > 0 && <p className="tabular mt-0.5">{fetchCounts(f)}</p>}
                {range && <p className="mt-0.5">{range}{active ? " so far" : ""}</p>}
              </div>
              {active && canManage && (
                <Button variant="ghost" size="sm" loading={cancel.isPending && cancel.variables === f.id}
                  onClick={() => cancel.mutate(f.id)}>Stop</Button>
              )}
              {!active && (
                <Button variant="ghost" size="icon" aria-label="Dismiss" title="Dismiss" className="-my-1 -mr-1.5 h-7 w-7 text-faint hover:text-foreground"
                  onClick={() => { dismissed.add(f.id); rerender((x) => x + 1); }}>
                  <X className="h-3.5 w-3.5" />
                </Button>
              )}
            </div>
            {active && <Progress value={fetchProgress(f)} className="mt-2.5" />}
          </li>
        );
      })}
    </ul>
  );
}
