/* Settings → Rejection e-mails (a company's recruiters and developers): switch it on, when, for which scores, the template,
 * and what is planned and what went out. */
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, MailCheck, RotateCcw, Send } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Paged } from "@/lib/types";
import { listQuery, useListState } from "@/lib/listState";
import { cn, formatDate } from "@/lib/utils";
import {
  bandsText, draftBody, draftFrom, draftProblem, renderTemplate, roleLine, roleSourceText, sameDraft, sampleValues,
  type RejectionBand, type RejectionDraft, type RejectionItem, type RejectionSettings as Settings,
} from "@/lib/rejections";
import { Badge, Button, Card, CardBody, CardHeader, Dialog, EmptyState, ErrorState, Input, Label, Select, Skeleton, Switch, Table, Tabs, Td, Textarea, Th } from "./ui";
import { Pagination, SearchInput } from "./ListControls";

const KEY = ["rejection-settings"];

export function RejectionSettings() {
  const q = useQuery({ queryKey: KEY, queryFn: () => api.get<Settings>("/rejections/settings"), refetchInterval: 30000 });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Skeleton className="h-96" />;
  return (
    <div className="space-y-6">
      <SettingsForm settings={q.data} />
      <Lists settings={q.data} />
    </div>
  );
}

/* ---------------------------------------------------------------- the settings and the template */
function SettingsForm({ settings: s }: { settings: Settings }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { can } = useAuth();
  const [draft, setDraft] = useState<RejectionDraft>(() => draftFrom(s));
  const saved = useRef(draftFrom(s));
  const [confirming, setConfirming] = useState(false);
  const [tried, setTried] = useState(false);
  // Saved elsewhere (another tab, another recruiter): take it over unless something is being edited here.
  useEffect(() => {
    const fresh = draftFrom(s);
    if (!sameDraft(fresh, saved.current)) {
      setDraft((d) => (sameDraft(d, saved.current) ? fresh : d));
      saved.current = fresh;
    }
  }, [s]);

  const problem = draftProblem(draft, s);
  const dirty = !sameDraft(draft, saved.current);
  const save = useMutation({
    mutationFn: () => api.put<Settings>("/rejections/settings", draftBody(draft)),
    onSuccess: (next) => {
      const turnedOn = next.enabled && !saved.current.enabled;
      saved.current = draftFrom(next);
      setDraft(draftFrom(next));
      setConfirming(false);
      setTried(false);
      qc.setQueryData(KEY, next);
      qc.invalidateQueries({ queryKey: ["rejections"] });
      qc.invalidateQueries({ queryKey: ["rejection"] });
      toast.success(turnedOn ? "Rejection e-mails are on" : next.enabled || !saved.current.enabled ? "Saved" : "Rejection e-mails are off");
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not save"),
  });
  const submit = () => {
    setTried(true);
    if (problem) return;
    if (draft.enabled && !saved.current.enabled) setConfirming(true);  // switching on: say what will happen first
    else save.mutate();
  };
  const set = <K extends keyof RejectionDraft>(k: K, v: RejectionDraft[K]) => setDraft((d) => ({ ...d, [k]: v }));
  const toggleBand = (b: RejectionBand) =>
    set("bands", draft.bands.includes(b) ? draft.bands.filter((x) => x !== b) : s.band_options.map((o) => o.key).filter((k) => k === b || draft.bands.includes(k)));

  const blocked = s.inboxes.filter((i) => i.problem);
  const days = Number(draft.days) || s.days;

  return (
    <>
      <Card>
        <CardHeader title="Rejection e-mails"
          description="A polite e-mail to people whose CV scored low for the role they applied for. It goes out as a new e-mail, from the inbox that received the CV, to the address it came from"
          action={
            <label className="flex items-center gap-2.5 text-[0.8125rem] text-muted-foreground">
              <span className={cn(draft.enabled && "text-foreground")}>{draft.enabled ? "On" : "Off"}</span>
              <Switch checked={draft.enabled} onChange={(v) => set("enabled", v)} label="Send rejection e-mails" />
            </label>
          } />
        <CardBody className="space-y-6 pt-1">
          {s.enabled && s.enabled_since && (
            <p className="flex items-start gap-2 rounded-lg bg-success-soft px-3.5 py-2.5 text-[0.8125rem] text-success">
              <MailCheck className="mt-0.5 h-4 w-4 shrink-0" />
              <span>On since {formatDate(s.enabled_since, true)}. CVs received from then on are included</span>
            </p>
          )}
          {s.inboxes.length === 0 ? (
            <InboxNote>No inbox is connected yet. {can("developer") ? "Connect one in Settings → Gmail" : "Your company's developer connects one in Settings → Gmail"}</InboxNote>
          ) : blocked.length > 0 && (
            <InboxNote>
              <span className="block font-medium text-foreground">
                {blocked.length === s.inboxes.length ? "No inbox can send yet" : `${blocked.length} of ${s.inboxes.length} inboxes cannot send yet`}
              </span>
              <ul className="mt-1 space-y-0.5">
                {blocked.map((i) => <li key={i.id} className="[overflow-wrap:anywhere]"><b className="font-medium">{i.label || i.email}</b>: {i.problem}</li>)}
              </ul>
              <span className="mt-1.5 block">
                Their rejection e-mails wait until then. {can("developer")
                  ? <button type="button" className="font-medium text-foreground underline underline-offset-2" onClick={() => navigate("/settings?tab=gmail")}>Open Gmail settings</button>
                  : "Ask your company's developer to reconnect them and allow sending"}
              </span>
            </InboxNote>
          )}

          <div className="grid gap-6 md:grid-cols-2">
            <div>
              <Label htmlFor="rej-days" hint={`(${s.days_range[0]} to ${s.days_range[1]})`}>Send after</Label>
              <div className="flex items-center gap-2.5">
                <Input id="rej-days" type="number" inputMode="numeric" min={s.days_range[0]} max={s.days_range[1]} step={1}
                  className="tabular w-24" value={draft.days} onChange={(e) => set("days", e.target.value)} />
                <span className="text-[0.8125rem] text-muted-foreground">days after the CV arrives</span>
              </div>
            </div>
            <div>
              <Label htmlFor="rej-company" hint="(for {company})">Company name</Label>
              <Input id="rej-company" value={draft.company} maxLength={s.limits.company} placeholder="Acme Ltd"
                onChange={(e) => set("company", e.target.value)} />
            </div>
          </div>

          <div>
            <p className="mb-2 text-[0.8125rem] font-medium">Who gets one</p>
            <div className="flex flex-wrap gap-2" role="group" aria-label="Scores that get a rejection e-mail">
              {s.band_options.map((o) => {
                const on = draft.bands.includes(o.key);
                return (
                  <button key={o.key} type="button" aria-pressed={on} onClick={() => toggleBand(o.key)}
                    aria-label={`${o.label}, score ${o.min} to ${o.max - 1}`}
                    className={cn("flex min-w-36 flex-col items-start rounded-lg px-3 py-2 text-left transition-colors duration-150",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      on ? "bg-primary-soft text-primary shadow-[inset_0_0_0_1px_var(--primary)]"
                        : "text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)] hover:bg-hover hover:text-foreground")}>
                    <span className="text-[0.8125rem] font-medium">{o.label}</span>
                    <span className="tabular text-xs opacity-80">Score {o.min} to {o.max - 1}</span>
                  </button>
                );
              })}
            </div>
            <p className="mt-2 text-xs text-faint">
              The score is for the role they applied for: the one named in the e-mail subject, else the open role their CV
              scores best for. Strong matches, shortlisted candidates and forwarded CVs never get one
            </p>
          </div>
        </CardBody>
      </Card>

      <TemplateCard settings={s} draft={draft} set={set} />

      {(dirty || tried) && (
        <div className="sticky bottom-4 z-20 flex flex-wrap items-center gap-3 rounded-xl bg-panel px-4 py-3 shadow-raise ring-1 ring-border">
          <p className={cn("min-w-0 flex-1 text-[0.8125rem]", problem && tried ? "text-destructive" : "text-muted-foreground")} role={problem && tried ? "alert" : undefined}>
            {problem && tried ? problem : dirty ? "Unsaved changes" : "Saved"}
          </p>
          <Button variant="ghost" size="sm" disabled={!dirty || save.isPending} onClick={() => { setDraft(saved.current); setTried(false); }}>Discard</Button>
          <Button size="sm" loading={save.isPending} disabled={!dirty} onClick={submit}>Save</Button>
        </div>
      )}

      <Dialog open={confirming} onClose={() => setConfirming(false)} title="Switch on rejection e-mails?"
        footer={<>
          <Button variant="outline" onClick={() => setConfirming(false)}>Cancel</Button>
          <Button loading={save.isPending} onClick={() => save.mutate()}><Send className="h-4 w-4" /> Switch on</Button>
        </>}>
        <div className="space-y-3 text-sm text-muted-foreground">
          <p>
            From now on, a CV that scores <b className="font-medium text-foreground">{bandsText(draft.bands, s.band_options)}</b> for
            the role applied for gets this e-mail <b className="font-medium text-foreground">{days} day{days === 1 ? "" : "s"}</b> after it arrives.
          </p>
          <p>CVs already received are not included. Each e-mail can still be stopped from the Pipeline until it goes out.</p>
          {blocked.length > 0 && <p className="text-warning">{blocked.length === s.inboxes.length ? "No inbox" : `${blocked.length} inbox${blocked.length === 1 ? "" : "es"}`} cannot send yet: those e-mails wait.</p>}
        </div>
      </Dialog>
    </>
  );
}

function InboxNote({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-2 rounded-lg bg-warning-soft px-3.5 py-2.5 text-[0.8125rem] text-warning">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

function TemplateCard({ settings: s, draft, set }: {
  settings: Settings;
  draft: RejectionDraft;
  set: <K extends keyof RejectionDraft>(k: K, v: RejectionDraft[K]) => void;
}) {
  const subjectRef = useRef<HTMLInputElement>(null);
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const last = useRef<"subject" | "body">("body");
  const senders = s.inboxes.filter((i) => !i.problem);
  const [testFrom, setTestFrom] = useState("");
  const from = senders.find((i) => String(i.id) === testFrom) ?? senders[0] ?? s.inboxes[0] ?? null;
  const values = useMemo(() => sampleValues(draft.company || "Your company", s.roles[0]?.title), [draft.company, s.roles]);
  // A test needs only the template: the days and bands do not matter for it.
  const problem = draftProblem({ ...draft, enabled: false, days: String(s.days_range[0]), bands: ["weak"] }, s);

  const insert = (key: string) => {
    const field = last.current === "subject" ? subjectRef.current : bodyRef.current;
    const token = `{${key}}`;
    const text = last.current === "subject" ? draft.subject : draft.body;
    const start = field?.selectionStart ?? text.length, end = field?.selectionEnd ?? text.length;
    const next = text.slice(0, start) + token + text.slice(end);
    set(last.current, next);
    requestAnimationFrame(() => { field?.focus(); field?.setSelectionRange(start + token.length, start + token.length); });
  };
  const test = useMutation({
    mutationFn: () => api.post<{ to: string }>("/rejections/test", {
      mailbox_id: from?.id, subject: draft.subject, body: draft.body, company: draft.company,
    }),
    onSuccess: (r) => toast.success(`Test e-mail sent to ${r.to}`, { description: "With sample details. Check that inbox in a minute" }),
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not send the test e-mail"),
  });

  return (
    <Card>
      <CardHeader title="The e-mail"
        description="Plain text. Click a fill-in to add it where the cursor is; it is replaced with each person's details"
        action={<Button variant="ghost" size="sm" disabled={draft.subject === s.defaults.subject && draft.body === s.defaults.body}
          onClick={() => { set("subject", s.defaults.subject); set("body", s.defaults.body); }}>
          <RotateCcw className="h-3.5 w-3.5" /> Default text
        </Button>} />
      <CardBody className="grid gap-6 pt-1 lg:grid-cols-2">
        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Fill-ins">
            {s.placeholders.map((p) => (
              <button key={p.key} type="button" title={`Insert {${p.key}}`}
                onMouseDown={(e) => e.preventDefault()} onClick={() => insert(p.key)}
                className="h-7 rounded-md px-2 font-mono text-xs text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)] transition-colors hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                {`{${p.key}}`}<span className="ml-1.5 font-sans text-faint">{p.label}</span>
              </button>
            ))}
          </div>
          <div>
            <Label htmlFor="rej-subject">Subject</Label>
            <Input id="rej-subject" ref={subjectRef} value={draft.subject} maxLength={s.limits.subject + 50}
              onFocus={() => { last.current = "subject"; }} onChange={(e) => set("subject", e.target.value)} />
          </div>
          <div>
            <Label htmlFor="rej-body" hint={<span className="tabular">{draft.body.length.toLocaleString("en-US")} / {s.limits.body.toLocaleString("en-US")}</span>}>Message</Label>
            <Textarea id="rej-body" ref={bodyRef} rows={16} value={draft.body} className="resize-y"
              onFocus={() => { last.current = "body"; }} onChange={(e) => set("body", e.target.value)} />
          </div>
        </div>

        <div className="min-w-0">
          <p className="mb-2 text-[0.8125rem] font-medium">Preview <span className="font-normal text-faint">with sample details</span></p>
          <div className="overflow-hidden rounded-lg bg-panel shadow-[inset_0_0_0_1px_var(--border)]">
            <dl className="grid grid-cols-[64px_minmax(0,1fr)] gap-x-3 gap-y-1 border-b border-border bg-sunken px-4 py-3 text-[0.8125rem]">
              <dt className="text-faint">From</dt>
              <dd className="[overflow-wrap:anywhere]">{draft.company.trim() ? `${draft.company.trim()} ` : ""}<span className="text-muted-foreground">{from ? `<${from.email}>` : "<the inbox that received the CV>"}</span></dd>
              <dt className="text-faint">To</dt>
              <dd className="[overflow-wrap:anywhere]">Alex Morgan <span className="text-muted-foreground">{"<the address the CV came from>"}</span></dd>
              <dt className="text-faint">Subject</dt>
              <dd className="font-medium [overflow-wrap:anywhere]">{renderTemplate(draft.subject.replace(/\s+/g, " ").trim(), values) || <span className="text-faint">No subject</span>}</dd>
            </dl>
            <div className="max-h-[26rem] overflow-y-auto whitespace-pre-wrap px-4 py-3.5 text-sm leading-relaxed [overflow-wrap:anywhere]">
              {renderTemplate(draft.body, values) || <span className="text-faint">No message</span>}
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {senders.length > 1 && (
              <Select size="sm" className="w-56" value={String(from?.id ?? "")} onChange={setTestFrom} aria-label="Send the test from"
                options={senders.map((i) => ({ value: String(i.id), label: i.label || i.email || "Inbox", description: i.label ? i.email ?? undefined : undefined }))} />
            )}
            <Button variant="outline" size="sm" loading={test.isPending} disabled={!senders.length || !!problem}
              title={!senders.length ? "No inbox can send yet" : problem ?? undefined} onClick={() => test.mutate()}>
              <Send className="h-3.5 w-3.5" /> Send me a test
            </Button>
            <span className="min-w-0 text-xs text-faint [overflow-wrap:anywhere]">To {s.test_to}{senders.length === 1 && from ? `, from ${from.email}` : ""}</span>
          </div>
        </div>
      </CardBody>
    </Card>
  );
}

/* ---------------------------------------------------------------- planned and sent */
type View = "planned" | "waiting" | "held" | "sent" | "failed" | "skipped";
const VIEWS: { value: View; label: string; empty: string }[] = [
  { value: "planned", label: "Planned", empty: "Nothing planned. CVs that score in the chosen bands appear here until their day" },
  { value: "waiting", label: "Waiting", empty: "Nothing is waiting" },
  { value: "held", label: "Don't send", empty: "No e-mail was stopped. Use Don't send in the Pipeline or here" },
  { value: "sent", label: "Sent", empty: "No rejection e-mail was sent yet" },
  { value: "failed", label: "Failed", empty: "Nothing failed" },
  { value: "skipped", label: "Not sent", empty: "Nothing was left out yet" },
];
const HISTORY: View[] = ["sent", "failed", "skipped"];

function Lists({ settings: s }: { settings: Settings }) {
  const qc = useQueryClient();
  const list = useListState({ prefix: "rej-", filters: { view: "planned", q: "" }, pageSize: 25 });
  const view = (VIEWS.some((v) => v.value === list.filters.view) ? list.filters.view : "planned") as View;
  const history = HISTORY.includes(view);
  const qs = listQuery(list, history ? { status: view, q: list.filters.q } : { state: view });
  const q = useQuery({
    queryKey: ["rejections", view, qs],
    queryFn: () => api.get<Paged<RejectionItem>>(`/rejections/${history ? "history" : "upcoming"}?${qs}`),
    placeholderData: keepPreviousData, refetchInterval: 30000,
  });
  const act = useMutation({
    mutationFn: ({ id, action }: { id: number; action: "hold" | "release" | "retry" }) => api.post<RejectionItem>(`/rejections/messages/${id}/${action}`),
    onSuccess: (_, v) => {
      toast.success(v.action === "hold" ? "It will not be sent" : v.action === "release" ? "It goes out as planned" : "Trying again");
      qc.invalidateQueries({ queryKey: ["rejections"] });
      qc.invalidateQueries({ queryKey: KEY });
      qc.invalidateQueries({ queryKey: ["rejection", v.id] });
    },
    onError: (e) => {
      toast.error(e instanceof Error ? e.message : "Could not change it");
      qc.invalidateQueries({ queryKey: ["rejections"] });
    },
  });
  const count = (v: View) => s.counts[v === "planned" ? "planned" : v] ?? 0;
  const empty = VIEWS.find((v) => v.value === view)!.empty;

  return (
    <Card data-list>
      <CardHeader title="Planned and sent" description={s.enabled ? `Each e-mail is decided again on its day with the latest scores and shortlists` : "Switch rejection e-mails on to plan them. What was sent stays listed here"} />
      <div className="flex flex-wrap items-center gap-3 px-5 pb-4">
        <Tabs value={view} onChange={(v) => list.setFilters({ view: v, q: "" })}
          items={VIEWS.map((v) => ({ value: v.value, label: <>{v.label}<span className="tabular ml-1.5 text-faint">{count(v.value).toLocaleString("en-US")}</span></> }))} />
        {history && (
          <SearchInput className="min-w-48 flex-1 sm:max-w-72" value={list.filters.q} onChange={(v) => list.setFilter("q", v)}
            placeholder="Search name, address or role" label="Search rejection e-mails" />
        )}
      </div>
      {q.isError ? <CardBody><ErrorState error={q.error} onRetry={() => q.refetch()} /></CardBody>
        : !q.data ? <CardBody><Skeleton className="h-32" /></CardBody>
        : !q.data.items.length ? <CardBody className="pt-0"><EmptyState title={list.filters.q ? "No matches" : empty} /></CardBody> : (
          <>
            <Table className={cn(q.isPlaceholderData && "opacity-60")}>
              <thead><tr><Th>Applicant</Th><Th>Role</Th><Th>Inbox</Th><Th>{history ? (view === "sent" ? "Sent" : "Decided") : "Due"}</Th><Th>Note</Th><Th className="text-right"><span className="sr-only">Actions</span></Th></tr></thead>
              <tbody>
                {q.data.items.map((it) => {
                  return (
                    <tr key={it.message_id}>
                      <Td className="min-w-48">
                        {it.candidate_id ? <Link to={`/candidates/${it.candidate_id}`} className="font-medium hover:underline">{it.candidate_name || it.to_name || it.to_address}</Link>
                          : <span className="font-medium">{it.to_name || it.to_address}</span>}
                        <span className="block text-xs text-faint [overflow-wrap:anywhere]">{it.to_address}</span>
                      </Td>
                      <Td className="min-w-44 text-[0.8125rem]">{roleLine(it) ?? <span className="text-faint">Not known yet</span>}</Td>
                      <Td className="text-[0.8125rem] text-muted-foreground [overflow-wrap:anywhere]">{it.mailbox ?? "Removed inbox"}</Td>
                      <Td className="tabular whitespace-nowrap text-[0.8125rem]">
                        {formatDate(history ? (view === "sent" ? it.sent_at : it.decided_at) : it.due_at)}
                      </Td>
                      <Td className="min-w-56 text-[0.8125rem] text-muted-foreground">
                        {it.state === "failed" ? <span className="text-destructive">{it.reason ?? it.last_error}</span>
                          : it.state === "held" ? `Stopped by ${it.held_by ?? "a recruiter"}${it.held_at ? ` on ${formatDate(it.held_at)}` : ""}`
                          : it.state === "planned" && it.last_error && it.attempts ? <span className="text-warning">Trying again: {it.last_error}</span>
                          : it.reason ?? roleSourceText(it)}
                      </Td>
                      <Td className="whitespace-nowrap text-right">
                        {(it.state === "planned" || it.state === "waiting") && (
                          <Button variant="ghost" size="sm" loading={act.isPending && act.variables?.id === it.message_id} onClick={() => act.mutate({ id: it.message_id, action: "hold" })}>Don't send</Button>
                        )}
                        {it.state === "held" && (
                          <Button variant="ghost" size="sm" loading={act.isPending && act.variables?.id === it.message_id} onClick={() => act.mutate({ id: it.message_id, action: "release" })}>Send as planned</Button>
                        )}
                        {it.state === "failed" && (
                          <Button variant="ghost" size="sm" loading={act.isPending && act.variables?.id === it.message_id} onClick={() => act.mutate({ id: it.message_id, action: "retry" })}>Try again</Button>
                        )}
                        {it.state === "sent" && <Badge tone="success">Sent</Badge>}
                      </Td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
            <Pagination className="px-5 py-3" page={list.page} pageSize={list.pageSize} total={q.data.total}
              onPageChange={list.setPage} onPageSizeChange={list.setPageSize} noun="e-mails" />
          </>
        )}
    </Card>
  );
}
