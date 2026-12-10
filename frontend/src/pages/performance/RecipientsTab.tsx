/* featureos:page-performance@1.2.0 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, Mail, Pencil, Send, X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  addEmails, emailOk, LEVELS, METRIC_LABEL, METRICS, PERF_KEY, plural, receivers, SECONDS, splitEmails, useScope,
  type CopyMode, type Metric, type OrgSetting, type Recipients, type Settings,
} from "@/lib/perf";
import { Button, Dialog, EmptyState, ErrorState, Input, Label, Skeleton, Switch } from "@/components/ui";
import { Pagination, SearchInput } from "@/components/ListControls";
import { usePerf } from "./data";
import { Cell, Section, Sort, SortTh } from "./parts";

const MODES: { value: CopyMode; label: string; hint: string }[] = [
  { value: "all", label: "Every alert", hint: "Warning, Slow, Critical, escalation and recovery" },
  { value: "critical", label: "Critical and escalations only", hint: "Plus the recovery of a Critical incident" },
  { value: "escalation", label: "Escalations only", hint: "Only when an incident is still open at the escalation time" },
];

export default function RecipientsTab() {
  const s = usePerf<Settings>("settings", null);
  const qc = useQueryClient();
  const { set } = useScope();
  const [form, setForm] = useState<Recipients | null>(null);
  const [typed, setTyped] = useState("");
  const [confirm, setConfirm] = useState(false);
  const saved = s.data;
  useEffect(() => { if (saved && !form) setForm(saved.recipients); }, [saved, form]);
  const save = useMutation({
    mutationFn: (r: Recipients) => api.put<Settings>("/page-performance/settings", { recipients: r }),
    onSuccess: (next) => {
      qc.setQueryData([...PERF_KEY, "settings", ""], next);
      setForm(next.recipients);
      setTyped("");
      toast.success("Recipients saved");
      qc.invalidateQueries({ queryKey: PERF_KEY });
    },
  });
  const test = useMutation({
    mutationFn: () => api.post<{ recipients: string[] }>("/page-performance/settings/test-email", {}),
    onSuccess: (r) => {
      setConfirm(false);
      toast.success("Test email sent", { description: `To ${r.recipients.join(", ")}` });
      qc.invalidateQueries({ queryKey: PERF_KEY });
    },
  });
  if (s.isError) return <ErrorState error={s.error} onRetry={() => s.refetch()} />;
  if (!saved || !form) return <Skeleton className="h-96" />;
  const pending = splitEmails(typed);
  const list = addEmails(form.adminRecipients, pending);
  const bad = list.filter((e) => !emailOk(e));
  const tooMany = list.length > 50;
  const dirty = JSON.stringify({ ...form, adminRecipients: list }) !== JSON.stringify(saved.recipients);
  const commit = (text: string) => {
    const parts = splitEmails(text);
    if (parts.length) setForm({ ...form, adminRecipients: addEmails(form.adminRecipients, parts) });
    setTyped("");
  };
  const live: Recipients = { ...form, adminRecipients: list.filter(emailOk) };
  // A test goes to every saved recipient whatever "Send them" says (as the server sends it), plus the super admins when copied
  const savedTo = [...new Set([...saved.recipients.adminRecipients, ...(saved.recipients.copySuperAdmins ? saved.superAdmins : [])])];
  return (
    <div className="space-y-4">
      {!saved.mailConfigured && (
        <p className="flex items-start gap-2 rounded-[14px] bg-warning-soft px-5 py-3 text-[0.8125rem] text-foreground">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
          <span>No outgoing mail server is set up, so alerts are recorded but not delivered. <Link to="/settings?tab=email" className="text-primary hover:underline">Set up outgoing email</Link></span>
        </p>
      )}
      <Section title="Alert recipients" description="Who gets the page load emails. Each organization's developers can be added per organization below">
        <div className="space-y-5 px-5 pb-5 text-[0.8125rem]">
          <div>
            <Label htmlFor="perf-recipients" hint="type or paste; commas, spaces and Enter separate them">Email IDs</Label>
            <div className="flex min-h-10 flex-wrap items-center gap-1.5 rounded-lg bg-panel px-2 py-1.5 shadow-[inset_0_0_0_1px_var(--input)] focus-within:shadow-[inset_0_0_0_1px_var(--primary)]">
              {form.adminRecipients.map((e) => (
                <span key={e} className={cn("inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs", emailOk(e) ? "bg-muted" : "bg-destructive-soft text-destructive")}>
                  {e}<button type="button" aria-label={`Remove ${e}`} onClick={() => setForm({ ...form, adminRecipients: form.adminRecipients.filter((x) => x !== e) })}><X className="h-3 w-3" /></button>
                </span>
              ))}
              <Input id="perf-recipients" className="h-7 min-w-[12rem] flex-1 border-0 bg-transparent px-1 shadow-none focus-visible:ring-0" value={typed} maxLength={4000}
                placeholder={form.adminRecipients.length ? "" : "ops@yourcompany.com"}
                onChange={(e) => (/[\s,;]$/.test(e.target.value) ? commit(e.target.value) : setTyped(e.target.value))}
                onKeyDown={(e) => {
                  if (e.key === "Enter") { e.preventDefault(); commit(typed); }
                  else if (e.key === "Backspace" && !typed && form.adminRecipients.length) setForm({ ...form, adminRecipients: form.adminRecipients.slice(0, -1) });
                }}
                onBlur={() => typed && commit(typed)} onPaste={(e) => { e.preventDefault(); commit(`${typed} ${e.clipboardData.getData("text")}`); }} />
            </div>
            {bad.length > 0 ? <p className="mt-1 text-xs text-destructive">Invalid Email ID: {bad[0]}. Fix or remove it to save.</p>
              : tooMany ? <p className="mt-1 text-xs text-destructive">At most 50 Email IDs</p>
              : <p className="mt-1 text-xs text-faint">{plural(list.length, "address", "addresses")}</p>}
          </div>
          <fieldset>
            <legend className="mb-2 font-medium">Send them</legend>
            <div className="grid gap-2 sm:grid-cols-3">
              {MODES.map((m) => (
                <label key={m.value} className={cn("flex cursor-pointer items-start gap-2.5 rounded-lg px-3 py-2.5 shadow-[inset_0_0_0_1px_var(--border)]", form.copyAdmins === m.value && "bg-primary-soft/50 shadow-[inset_0_0_0_1px_var(--acc-line)]")}>
                  <input type="radio" name="perf-mode" className="mt-0.5 h-4 w-4 accent-[var(--primary)]" checked={form.copyAdmins === m.value} onChange={() => setForm({ ...form, copyAdmins: m.value })} />
                  <span><span className="block">{m.label}</span><span className="text-xs text-faint">{m.hint}</span></span>
                </label>
              ))}
            </div>
          </fieldset>
          <label className="flex items-start gap-2.5">
            <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[var(--primary)]" checked={form.copySuperAdmins} onChange={(e) => setForm({ ...form, copySuperAdmins: e.target.checked })} />
            <span>Also copy every super admin user<span className="block text-xs text-faint">{saved.superAdmins.join(", ") || "No super admin account"} · every alert</span></span>
          </label>
          <div className="rounded-lg bg-sunken px-3 py-2.5 opacity-80">
            <p className="flex items-center gap-2 font-medium">Attach a PDF report <span className="rounded bg-muted px-1.5 text-[0.6875rem] font-normal text-faint">Not available on this server</span></p>
            <div className="mt-1.5 grid gap-1 text-xs text-faint sm:grid-cols-2">
              {["Incident summary", "Load time chart", "API calls and database commands", "How to resolve"].map((t) => (
                <label key={t} className="flex items-center gap-2"><input type="checkbox" disabled checked={false} readOnly className="h-3.5 w-3.5" />{t}</label>
              ))}
            </div>
            <p className="mt-1.5 text-xs text-faint">The figures a report would hold are written in the email itself.</p>
          </div>
          <div>
            <p className="mb-2 font-medium">Who receives what <span className="font-normal text-faint">· follows your choices as you change them</span></p>
            <div className="relative overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="text-faint"><tr><th className="py-1.5 pr-3 font-normal">Email</th><th className="py-1.5 font-normal">Goes to</th></tr></thead>
                <tbody>
                  {([["Warning", "warning"], ["Slow", "slow"], ["Critical", "critical"], ["Escalation", "escalation"], ["Recovery of a Critical incident", "recovery-critical"], ["Other recoveries", "recovery"]] as const).map(([l, k]) => {
                    const to = receivers(live, saved.superAdmins, k);
                    return (
                      <tr key={k} className="border-t border-border">
                        <td className="py-1.5 pr-3 text-foreground">{l}</td>
                        <td className="py-1.5">{to.length ? to.join(", ") : <span className="text-faint">Nobody here</span>}<span className="text-faint"> + the organization's developers when on, + the incident's assignees</span></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t border-border pt-4">
            <Button variant="outline" size="sm" disabled={test.isPending} onClick={() => {
              if (dirty) { toast.error("Save first — a test goes to the saved list, not to unsaved changes"); return; }
              setConfirm(true);
            }}><Send /> Send test email</Button>
            <span className="text-xs text-faint">A sample Critical alert to the saved recipients</span>
            <div className="ml-auto flex gap-2">
              <Button variant="ghost" size="sm" disabled={!dirty} onClick={() => { setForm(saved.recipients); setTyped(""); }}>Cancel</Button>
              <Button size="sm" loading={save.isPending} disabled={!dirty || bad.length > 0 || tooMany} onClick={() => save.mutate({ ...form, adminRecipients: list })}>Save Recipients</Button>
            </div>
          </div>
          {save.isError && <p className="text-xs text-destructive">{save.error instanceof ApiError ? save.error.message : "Could not save"}</p>}
          <p className="text-xs text-faint">Limits and timing are on <button type="button" className="text-primary hover:underline" onClick={() => set({ tab: "thresholds" }, true)}>Thresholds & Rules</button>;
            what has been sent is on <button type="button" className="text-primary hover:underline" onClick={() => set({ tab: "alerts" }, true)}>Alerts</button>; the state of every page is on the <button type="button" className="text-primary hover:underline" onClick={() => set({ tab: "overview" }, true)}>Overview</button>.</p>
        </div>
      </Section>

      <OrgSettings settings={saved} />

      <Dialog open={confirm} onClose={() => setConfirm(false)} title="Send a test email?"
        description="A sample Critical alert, marked as a test, goes to the saved recipients"
        footer={<>
          <Button variant="outline" onClick={() => setConfirm(false)}>Cancel</Button>
          <Button loading={test.isPending} disabled={!savedTo.length} onClick={() => test.mutate()}><Mail /> Send test</Button>
        </>}>
        <div className="text-[0.8125rem]">
          {savedTo.length ? (
            <><p className="mb-2 text-muted-foreground">It goes to:</p><ul className="grid gap-1">{savedTo.map((e) => <li key={e} className="font-mono text-xs">{e}</li>)}</ul></>
          ) : <p className="text-destructive">No saved recipients: add Email IDs and save them first.</p>}
          {test.isError && <p className="mt-3 text-destructive">{test.error instanceof ApiError ? test.error.message : "The test email could not be sent"}</p>}
        </div>
      </Dialog>
    </div>
  );
}

function OrgSettings({ settings }: { settings: Settings }) {
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>({ key: "name", dir: "asc" });
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(10);
  const [edit, setEdit] = useState<OrgSetting | null>(null);
  const data = usePerf<{ items: OrgSetting[]; total: number; pills: Record<string, number> }>("organizations/settings", null,
    { q, sort: sort.key, dir: sort.dir, limit: size, offset: (page - 1) * size });
  const ss = (s: Sort) => { setSort(s); setPage(1); };
  const p = data.data?.pills;
  return (
    <Section title="Per organization" description="Pause monitoring, email an organization's developers, or give it its own limits"
      action={<SearchInput value={q} onChange={(v) => { setQ(v); setPage(1); }} placeholder="Search organizations" className="w-56" delay={200} />}>
      {p && (
        <p className="flex flex-wrap gap-x-4 gap-y-1 border-t border-border px-5 py-2.5 text-xs text-faint">
          <span>{plural(p.organizations, "organization")}</span><span>{p.monitored} monitored</span><span>{p.paused} paused</span>
          <span>{p.ownerEmailed} emailing their developers</span><span>{p.withOverrides} with their own limits</span>
        </p>
      )}
      {data.isError ? <div className="p-4"><ErrorState error={data.error} onRetry={() => data.refetch()} /></div> : !data.data ? <div className="px-5 pb-5"><Skeleton className="h-40" /></div>
        : !data.data.items.length ? <EmptyState title={q ? "No organization matches" : "No organizations"} /> : (
          <>
            <div className="relative overflow-x-auto">
              <table className="w-full border-separate border-spacing-0 text-[0.8125rem]">
                <thead><tr>
                  <SortTh k="name" label="Organization" sort={sort} onSort={ss} defaultDir="asc" />
                  <SortTh k="owner" label="Owner emailed" sub="the organization's developers" sort={sort} onSort={ss} defaultDir="asc" />
                  <SortTh label="Profile" sub="own limits" />
                  <SortTh k="monitoring" label="Monitoring" sort={sort} onSort={ss} />
                  <SortTh label={<span className="sr-only">Edit</span>} />
                </tr></thead>
                <tbody>
                  {data.data.items.map((o) => (
                    <tr key={o.id} data-open="" tabIndex={0} onClick={() => setEdit(o)} onKeyDown={(e) => e.key === "Enter" && setEdit(o)}>
                      <Cell className="min-w-[10rem]"><p className="font-medium">{o.name}</p>{!o.isActive && <p className="text-xs text-faint">Switched off</p>}</Cell>
                      <Cell className="min-w-[12rem]">
                        <p>{o.ownerEmailed ? "Yes" : "No"}</p>
                        <p className="text-xs text-faint">{o.owners.length ? o.owners.map((x) => x.email).join(", ") : "No developer account"}</p>
                      </Cell>
                      <Cell>{o.overrideCount ? `${plural(o.overrideCount, "own limit")}` : <span className="text-faint">Global limits</span>}</Cell>
                      <Cell><span className={cn("rounded-md px-1.5 py-0.5 text-xs", o.monitored ? "bg-success-soft text-success" : "bg-muted text-muted-foreground")}>{o.monitored ? "On" : "Paused"}</span></Cell>
                      <Cell><Button variant="ghost" size="icon" aria-label={`Edit ${o.name}`} onClick={(e) => { e.stopPropagation(); setEdit(o); }}><Pencil className="h-4 w-4" /></Button></Cell>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pageSize={size} total={data.data.total} onPageChange={setPage} onPageSizeChange={(s) => { setSize(s); setPage(1); }} noun="organizations" className="border-t border-border px-4 py-3" />
          </>
        )}
      {edit && <OrgWindow org={edit} settings={settings} onClose={() => setEdit(null)} />}
    </Section>
  );
}

type OvForm = Record<Metric, Record<"warning" | "slow" | "critical", string>>;

function OrgWindow({ org, settings, onClose }: { org: OrgSetting; settings: Settings; onClose: () => void }) {
  const qc = useQueryClient();
  const [monitored, setMonitored] = useState(org.monitored);
  const [owner, setOwner] = useState(org.ownerEmailed);
  const [ov, setOv] = useState<OvForm>(() => Object.fromEntries(METRICS.map((m) => [m, Object.fromEntries(LEVELS.map((l) => [l,
    org.overrides?.[m]?.[l] !== undefined ? String(org.overrides[m]![l]) : ""]))])) as OvForm);
  const base = settings.thresholds;
  const problem = (() => {
    for (const m of METRICS) {
      for (const l of LEVELS) {
        const raw = ov[m][l].trim();
        if (raw && (raw.length > 8 || !/^\d*\.?\d+$/.test(raw) || !(Number(raw) > 0))) return `${METRIC_LABEL[m]}: ${l} must be a positive number`;
      }
      const v = LEVELS.map((l) => (ov[m][l].trim() ? Number(ov[m][l]) : base[m][l]));
      if (!(v[0] <= v[1] && v[1] <= v[2])) return `${METRIC_LABEL[m]}: Warning ≤ Slow ≤ Critical.`;
    }
    return null;
  })();
  const save = useMutation({
    mutationFn: () => {
      const overrides: Record<string, Record<string, number>> = {};
      for (const m of METRICS) for (const l of LEVELS) if (ov[m][l].trim()) (overrides[m] ??= {})[l] = Number(ov[m][l]);
      return api.put(`/page-performance/organizations/${org.id}/settings`, { monitored, ownerEmailed: owner, overrides });
    },
    onSuccess: () => {
      toast.success(`${org.name} saved`);
      qc.invalidateQueries({ queryKey: PERF_KEY });
      onClose();
    },
  });
  return (
    <Dialog open onClose={onClose} wide title={org.name} description="Monitoring, who is emailed and this organization's own limits"
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button loading={save.isPending} disabled={!!problem} onClick={() => save.mutate()}>Save</Button>
      </>}>
      <div className="space-y-5 text-[0.8125rem]">
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="flex items-start gap-3 rounded-lg px-3 py-2.5 shadow-[inset_0_0_0_1px_var(--border)]">
            <Switch checked={monitored} onChange={setMonitored} label="Monitoring" />
            <div><p className="font-medium">Monitoring {monitored ? "on" : "paused"}</p><p className="text-xs text-faint">Paused: its pages are still measured and shown, but no incident or email</p></div>
          </div>
          <div className="flex items-start gap-3 rounded-lg px-3 py-2.5 shadow-[inset_0_0_0_1px_var(--border)]">
            <Switch checked={owner} onChange={setOwner} label="Email its developers" />
            <div><p className="font-medium">Email its developers</p><p className="text-xs text-faint">{org.owners.length ? org.owners.map((o) => o.email).join(", ") : "This organization has no developer account yet"}</p></div>
          </div>
        </div>
        <div>
          <p className="mb-2 text-muted-foreground">Own limits, used when this organization is picked in the filter and by the monitor. Leave a box empty to use the global limit shown in grey.</p>
          <div className="relative overflow-x-auto">
            <table className="w-full min-w-[36rem]">
              <thead className="text-xs text-faint"><tr><th className="py-1.5 text-left font-normal">Measure</th>{LEVELS.map((l) => <th key={l} className="py-1.5 text-left font-normal capitalize">{l}</th>)}</tr></thead>
              <tbody>
                {METRICS.map((m) => (
                  <tr key={m} className="border-t border-border">
                    <td className="py-2 pr-3">{METRIC_LABEL[m]}</td>
                    {LEVELS.map((l) => (
                      <td key={l} className="py-1.5 pr-2">
                        <div className="relative">
                          <Input inputMode="decimal" maxLength={8} aria-label={`${METRIC_LABEL[m]} ${l}`} className="h-8 pr-7" placeholder={String(base[m][l])}
                            value={ov[m][l]} onChange={(e) => setOv({ ...ov, [m]: { ...ov[m], [l]: e.target.value } })} />
                          <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-xs text-faint">{SECONDS.includes(m) ? "s" : "%"}</span>
                        </div>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        {problem && <p className="text-destructive">{problem}</p>}
        {save.isError && <p className="text-destructive">{save.error instanceof ApiError ? save.error.message : "Could not save"}</p>}
      </div>
    </Dialog>
  );
}
