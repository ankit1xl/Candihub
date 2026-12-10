/* featureos:scheduled-reports-module@1.0.10 */
// The reports list (part 6): search, filter by state, turn on and off, a row menu, and a count of what is on. An
// action on a row that fails or is refused leaves every row on screen and answers beside that row (parts 58-61).
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CalendarClock, Copy, History, Loader2, Pencil, Search, Send, Trash2, X } from "lucide-react";
import { Button, Card, Dialog, EmptyState, Input, Select, Skeleton, Switch, type SelectOption } from "@/components/ui";
import { reportKeys, reportsApi, reportsHref, type ReportList, type ReportRow, type ReportState } from "@/lib/reports";
import { whenLabel } from "@/lib/reportsSchedule";
import { cn } from "@/lib/utils";
import { isRefusal, refusalText, ReportStateBadge, RunStatusBadge, useDebounced } from "./common";
import { RowMenu } from "./RowMenu";

type StateFilter = "all" | ReportState;
const STATES: StateFilter[] = ["all", "on", "off", "stopped"];

/** One answer per row, in one place: beside the row (part 59). A failure offers to try the same action again. */
interface RowAnswer {
  text: string;
  retry?: () => void;
}

// What a Send now covers: the last full period (backend send.start_run, kind send_now), never the one still running.
const SEND_NOW_COVERS: Record<ReportRow["cadence"], string> = {
  daily: "yesterday",
  weekly: "last week, Monday to Sunday",
  monthly: "last month",
};

export function ReportsList({ zone, onNew }: { zone: string; onNew: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { search, pathname } = useLocation();
  const params = useMemo(() => new URLSearchParams(search), [search]);
  const state = (STATES.includes(params.get("state") as StateFilter) ? params.get("state") : "all") as StateFilter;
  const [text, setText] = useState(params.get("q") ?? "");
  const q = useDebounced(text.trim(), 300);

  // The search and the filter live in the address (replaced, not pushed), so a deep link or Back keeps them.
  useEffect(() => {
    const next = new URLSearchParams(search);
    if (q) next.set("q", q);
    else next.delete("q");
    const s = next.toString();
    if (s !== params.toString()) navigate(`${pathname}${s ? `?${s}` : ""}`, { replace: true });
    // Only the settled search moves the address; the filter moves it itself.
  }, [q]);

  const setState = (v: StateFilter) => {
    const next = new URLSearchParams(search);
    if (v === "all") next.delete("state");
    else next.set("state", v);
    const s = next.toString();
    navigate(`${pathname}${s ? `?${s}` : ""}`, { replace: true });
  };

  const list = useQuery({
    queryKey: reportKeys.list(q, state),
    queryFn: () => reportsApi.list(q, state),
    placeholderData: keepPreviousData,
  });
  const data = list.data;

  const [answers, setAnswers] = useState<Record<number, RowAnswer>>({});
  const say = (id: number, a: RowAnswer | null) => setAnswers((m) => {
    const next = { ...m };
    if (a) next[id] = a;
    else delete next[id];
    return next;
  });
  const [busy, setBusy] = useState<Record<number, string>>({});
  const setRowBusy = (id: number, what: string | null) => setBusy((m) => {
    const next = { ...m };
    if (what) next[id] = what;
    else delete next[id];
    return next;
  });

  /** Put the answer of a row action into every cached list, without reloading anything. */
  const patchRow = (row: ReportRow) => {
    qc.setQueriesData<ReportList>({ queryKey: ["reports", "list"] }, (old) => old && { ...old, items: old.items.map((r) => (r.id === row.id ? row : r)) });
    void qc.invalidateQueries({ queryKey: ["reports", "list"], refetchType: "none" });
  };

  const toggle = useMutation({
    mutationFn: ({ row, on }: { row: ReportRow; on: boolean }) => reportsApi.setEnabled(row.id, on),
    onMutate: ({ row }) => {
      say(row.id, null);
      setRowBusy(row.id, "toggle");
    },
    onSuccess: (row, { on }) => {
      patchRow(row);
      if (on && row.next_run_display) toast.success(`“${row.name}” is on. Next email: ${row.next_run_display}.`);
      else toast.success(on ? `“${row.name}” is on.` : `“${row.name}” is off. Nothing more is sent until it is turned on.`);
      void qc.invalidateQueries({ queryKey: ["reports", "list"] });
    },
    onError: (e, { row, on }) => {
      // The switch shows what the report really is (nothing was changed on the screen beforehand).
      say(row.id, isRefusal(e)
        ? { text: `“${row.name}” was not turned ${on ? "on" : "off"}, because ${lowerFirst(refusalText(e))}.` }
        : { text: `Could not turn “${row.name}” ${on ? "on" : "off"}.`, retry: () => toggle.mutate({ row, on }) });
    },
    onSettled: (_d, _e, { row }) => setRowBusy(row.id, null),
  });

  const duplicate = useMutation({
    mutationFn: (row: ReportRow) => reportsApi.duplicate(row.id),
    onMutate: (row) => {
      say(row.id, null);
      setRowBusy(row.id, "duplicate");
    },
    onSuccess: (copy, row) => {
      void qc.invalidateQueries({ queryKey: ["reports", "list"] });
      toast.success(`Copied “${row.name}” as “${copy.definition.name}”. The copy is off until you turn it on.`, {
        action: { label: "Open the copy", onClick: () => navigate(reportsHref.edit(copy.id)) },
      });
    },
    onError: (e, row) => say(row.id, isRefusal(e)
      ? { text: `“${row.name}” was not copied, because ${lowerFirst(refusalText(e))}.` }
      : { text: `Could not copy “${row.name}”.`, retry: () => duplicate.mutate(row) }),
    onSettled: (_d, _e, row) => setRowBusy(row.id, null),
  });

  const [askSend, setAskSend] = useState<ReportRow | null>(null);
  // Send now answers at once (202) and the email is built and sent in the background: follow that run, and when it
  // ends reload the list (its "Last email" column) and Sent history, so the row does not keep saying "Not sent yet".
  const [watchRun, setWatchRun] = useState<number | null>(null);
  const watched = useQuery({
    queryKey: reportKeys.run(watchRun ?? 0),
    queryFn: () => reportsApi.run(watchRun as number),
    enabled: watchRun !== null,
    refetchInterval: (query) => {
      const s = query.state.data?.status;
      return s === undefined || s === "building" || s === "sending" ? 2000 : false;
    },
  });
  const watchedStatus = watched.data?.status;
  useEffect(() => {
    if (watchRun === null) return;
    if (watched.isError || (watchedStatus && watchedStatus !== "building" && watchedStatus !== "sending")) {
      setWatchRun(null);
      void qc.invalidateQueries({ queryKey: ["reports", "list"] });
      void qc.invalidateQueries({ queryKey: ["reports", "runs"] });
    }
  }, [watchRun, watchedStatus, watched.isError, qc]);
  const sendNow = useMutation({
    mutationFn: (row: ReportRow) => reportsApi.sendNow(row.id),
    onMutate: (row) => {
      say(row.id, null);
      setRowBusy(row.id, "send");
    },
    onSuccess: (r, row) => {
      setAskSend(null);
      toast.success(`Sending “${row.name}” now to ${row.recipients} ${row.recipients === 1 ? "address" : "addresses"}.`, {
        action: { label: "Open Sent history", onClick: () => navigate(reportsHref.sentRun(r.run_id)) },
      });
      void qc.invalidateQueries({ queryKey: ["reports", "runs"] });
      setWatchRun(r.run_id);
    },
    onError: (e, row) => {
      setAskSend(null);
      say(row.id, isRefusal(e)
        ? { text: `“${row.name}” was not sent, because ${lowerFirst(refusalText(e))}.` }
        : { text: `Could not send “${row.name}”.`, retry: () => sendNow.mutate(row) });
    },
    onSettled: (_d, _e, row) => setRowBusy(row.id, null),
  });

  const [askDelete, setAskDelete] = useState<ReportRow | null>(null);
  const remove = useMutation({
    mutationFn: (row: ReportRow) => reportsApi.remove(row.id),
    onMutate: (row) => {
      say(row.id, null);
      setRowBusy(row.id, "delete");
    },
    onSuccess: (_v, row) => {
      setAskDelete(null);
      qc.setQueriesData<ReportList>({ queryKey: ["reports", "list"] }, (old) => old && { ...old, items: old.items.filter((r) => r.id !== row.id) });
      void qc.invalidateQueries({ queryKey: ["reports", "list"] });
      qc.removeQueries({ queryKey: reportKeys.detail(row.id) });
      toast.success(`Deleted “${row.name}”. What it already sent stays in Sent history.`);
    },
    onError: (e, row) => {
      setAskDelete(null);
      say(row.id, isRefusal(e)
        ? { text: `“${row.name}” was not deleted, because ${lowerFirst(refusalText(e))}.` }
        : { text: `Could not delete “${row.name}”.`, retry: () => remove.mutate(row) });
    },
    onSettled: (_d, _e, row) => setRowBusy(row.id, null),
  });

  const counts = data?.counts;
  const stateOptions: SelectOption<StateFilter>[] = [
    { value: "all", label: "All reports", meta: counts ? counts.all : undefined },
    { value: "on", label: "On", meta: counts ? counts.on : undefined },
    { value: "off", label: "Off", meta: counts ? counts.off : undefined },
    { value: "stopped", label: "Stopped", meta: counts ? counts.stopped : undefined },
  ];
  const filtered = !!q || state !== "all";

  return (
    <div className="space-y-4">
      <div role="search" aria-label="Find reports" className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-0 flex-[1_1_16rem] sm:max-w-80">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden />
          <Input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="Search by name" aria-label="Search reports by name" maxLength={120} className="rp-target pl-9" />
        </div>
        <Select aria-label="Which reports" value={state} options={stateOptions} onChange={setState} className="rp-target w-44" />
        {counts && (
          <p className="text-[0.8125rem] text-muted-foreground sm:ml-auto" aria-live="polite">
            <span className="tabular font-medium text-foreground">{counts.on}</span> of <span className="tabular">{counts.all}</span> {counts.all === 1 ? "report is" : "reports are"} on
            {counts.stopped > 0 && <> · <span className="tabular">{counts.stopped}</span> stopped</>}
          </p>
        )}
      </div>

      <Card className="overflow-hidden">
        {list.isError && !data ? (
          <div className="p-5">
            <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
              <p className="font-medium">Could not load the reports.</p>
              <Button variant="outline" size="sm" className="rp-target mt-3" onClick={() => list.refetch()}>Try again</Button>
            </div>
          </div>
        ) : !data ? (
          <div className="space-y-2 p-4" aria-busy="true" aria-label="Loading the reports">
            {Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-14" />)}
          </div>
        ) : data.items.length === 0 ? (
          filtered ? (
            <EmptyState icon={<Search />} title="No reports match." description="Try another name, or show all reports."
              action={<Button variant="outline" onClick={() => { setText(""); navigate(pathname, { replace: true }); }}>Show all reports</Button>} />
          ) : (
            <EmptyState icon={<CalendarClock />} title="No reports yet."
              description="A report counts what happened in a day, a week or a month and emails it as PDF or Excel. Nothing in it names a candidate."
              action={<Button onClick={onNew}>New report</Button>} />
          )
        ) : (
          <div className={cn("rp-tablebox transition-opacity duration-150", list.isPlaceholderData && "opacity-60")} aria-busy={list.isPlaceholderData}>
            <table className="rp-table w-full border-separate border-spacing-0 text-sm">
              <caption className="sr-only">Scheduled reports</caption>
              <thead>
                <tr>
                  {["Report", "Schedule", "Last email", "On", ""].map((h, i) => (
                    <th key={i} scope="col" className="h-9 whitespace-nowrap border-b border-border px-4 text-left text-[0.78125rem] font-normal text-faint first:pl-5 last:pr-5">
                      {h || <span className="sr-only">Actions</span>}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.items.map((r) => (
                  <Row
                    key={r.id}
                    r={r}
                    zone={zone}
                    busy={busy[r.id] ?? null}
                    answer={answers[r.id] ?? null}
                    onDismiss={() => say(r.id, null)}
                    onToggle={(on) => toggle.mutate({ row: r, on })}
                    onOpen={() => navigate(reportsHref.edit(r.id))}
                    onSendNow={() => setAskSend(r)}
                    onDuplicate={() => duplicate.mutate(r)}
                    onHistory={() => navigate(`${reportsHref.sent()}?report=${r.id}`)}
                    onDelete={() => setAskDelete(r)}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {data && data.items.length > 0 && (
        <p className="text-[0.8125rem] text-muted-foreground">
          Showing <span className="tabular">{data.items.length}</span> {data.items.length === 1 ? "report" : "reports"}
          {filtered && counts ? <> of <span className="tabular">{counts.all}</span></> : null}.
        </p>
      )}

      <Dialog
        open={!!askSend}
        onClose={() => !sendNow.isPending && setAskSend(null)}
        title={askSend ? `Send “${askSend.name}” now?` : ""}
        description={askSend ? `It goes to ${askSend.recipients} ${askSend.recipients === 1 ? "address" : "addresses"} at once, covering ${SEND_NOW_COVERS[askSend.cadence]}. The schedule does not change.` : undefined}
        footer={
          <>
            <Button variant="outline" className="rp-target" disabled={sendNow.isPending} onClick={() => setAskSend(null)}>Cancel</Button>
            <Button className="rp-target" loading={sendNow.isPending} onClick={() => askSend && sendNow.mutate(askSend)}><Send aria-hidden /> Send now</Button>
          </>
        }
      >
        <p className="text-[0.8125rem] leading-5 text-muted-foreground">Each recipient gets their own email with their own stop link. The result per recipient shows in Sent history.</p>
      </Dialog>

      <Dialog
        open={!!askDelete}
        onClose={() => !remove.isPending && setAskDelete(null)}
        title={askDelete ? `Delete “${askDelete.name}”?` : ""}
        description="It stops sending at once, and it cannot be brought back."
        footer={
          <>
            <Button variant="outline" className="rp-target" disabled={remove.isPending} onClick={() => setAskDelete(null)}>Cancel</Button>
            <Button variant="destructive" className="rp-target" loading={remove.isPending} onClick={() => askDelete && remove.mutate(askDelete)}><Trash2 aria-hidden /> Delete report</Button>
          </>
        }
      >
        <p className="text-[0.8125rem] leading-5 text-muted-foreground">
          The emails it already sent stay in Sent history, with their results and their files for 30 days. To pause it instead, turn it off.
        </p>
      </Dialog>
    </div>
  );
}

const lowerFirst = (s: string) => (s ? s[0]!.toLowerCase() + s.slice(1) : s);

function Row({ r, zone, busy, answer, onDismiss, onToggle, onOpen, onSendNow, onDuplicate, onHistory, onDelete }: {
  r: ReportRow;
  zone: string;
  busy: string | null;
  answer: RowAnswer | null;
  onDismiss: () => void;
  onToggle: (on: boolean) => void;
  onOpen: () => void;
  onSendNow: () => void;
  onDuplicate: () => void;
  onHistory: () => void;
  onDelete: () => void;
}) {
  const cell = "border-b border-border px-4 py-3 align-top first:pl-5 last:pr-5";
  return (
    <tr className="rp-click" data-busy={busy === "delete" || undefined} onClick={onOpen}>
      <td className={cn(cell, "min-w-56 max-w-[30rem]")} data-label="">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <Link to={reportsHref.edit(r.id)} onClick={(e) => e.stopPropagation()}
              className="rounded-sm font-medium text-foreground underline-offset-2 [overflow-wrap:anywhere] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {r.name}
            </Link>
            <ReportStateBadge state={r.state} />
          </div>
          {/* The whole report in one sentence, from the server's one function (part 56) */}
          <p className="mt-0.5 text-[0.8125rem] leading-5 text-muted-foreground">{r.summary_line}</p>
          {r.state === "stopped" && r.stopped_reason && (
            <p className="mt-1 text-[0.8125rem] leading-5 text-warning">{r.stopped_reason} Turn it on to start it again; you become its owner.</p>
          )}
          {answer && (
            <div role="alert" className="mt-2 flex flex-wrap items-center gap-2 rounded-lg bg-destructive-soft px-3 py-2 text-[0.8125rem] leading-5 text-destructive" onClick={(e) => e.stopPropagation()}>
              <span className="min-w-0 flex-[1_1_12rem] [overflow-wrap:anywhere]">{answer.text}</span>
              {answer.retry && <Button variant="outline" size="sm" className="rp-target" onClick={answer.retry}>Try again</Button>}
              <button type="button" className="rp-target grid h-7 w-7 place-items-center rounded-md hover:bg-hover" aria-label="Dismiss this message" onClick={onDismiss}>
                <X className="h-4 w-4" aria-hidden />
              </button>
            </div>
          )}
        </div>
      </td>
      <td className={cn(cell, "min-w-44 text-[0.8125rem] leading-5")} data-label="Schedule">
        <span className="min-w-0">
          <span className="block">{r.schedule_words}</span>
          <span className="block text-muted-foreground">
            {r.state === "on" && r.next_run_display ? `Next: ${r.next_run_display}` : r.state === "on" ? "Next: being worked out" : "Not sending while off"}
          </span>
        </span>
      </td>
      <td className={cn(cell, "min-w-36 text-[0.8125rem] leading-5")} data-label="Last email">
        {r.last_status ? (
          <span className="flex flex-col items-start gap-1">
            <RunStatusBadge status={r.last_status} />
            <span className="text-muted-foreground">{whenLabel(r.last_run_at, zone)}</span>
          </span>
        ) : (
          <span className="text-muted-foreground">Not sent yet</span>
        )}
      </td>
      <td className={cn(cell, "whitespace-nowrap")} data-label="On" onClick={(e) => e.stopPropagation()}>
        <span className="inline-flex items-center gap-2">
          <Switch checked={r.enabled} onChange={onToggle} label={`${r.enabled ? "Turn off" : "Turn on"} “${r.name}”`} disabled={busy === "toggle"} />
          {busy === "toggle" && <Loader2 className="h-4 w-4 animate-spin text-faint" aria-label="Saving" />}
        </span>
      </td>
      <td className={cn(cell, "w-12 text-right")} data-label="" onClick={(e) => e.stopPropagation()}>
        <span className="inline-flex items-center gap-1">
          {busy && busy !== "toggle" && <Loader2 className="h-4 w-4 animate-spin text-faint" aria-label="Working" />}
          <RowMenu
            label={`Actions for “${r.name}”`}
            items={[
              { key: "edit", label: "Edit", icon: <Pencil aria-hidden />, onSelect: onOpen },
              { key: "send", label: "Send now…", icon: <Send aria-hidden />, onSelect: onSendNow },
              { key: "copy", label: "Duplicate", icon: <Copy aria-hidden />, onSelect: onDuplicate },
              { key: "history", label: "Sent history", icon: <History aria-hidden />, onSelect: onHistory },
              { key: "delete", label: "Delete…", icon: <Trash2 aria-hidden />, danger: true, onSelect: onDelete },
            ]}
          />
        </span>
      </td>
    </tr>
  );
}
