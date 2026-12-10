/* featureos:sign-in-code@1.0.0 featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Link } from "react-router-dom";
import { AlertTriangle, ArrowRight, Building2, CheckCircle2, Copy, History, Info, KeyRound, Lock, Mail, Pencil, Plus, RefreshCw, Send, ShieldCheck, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { ROLE_LABEL, roleLabel, useAuth } from "@/lib/auth";
import { companyParam, useCompanies } from "@/lib/companies";
import { SETTINGS_TAB_LABEL, settingsTab, settingsTabsFor, type SettingsTab } from "@/lib/routes";
import { useSidebarRail } from "@/lib/sidebarContext";
import type { Company, CompanyRole, GmailState, Mailbox, Paged, Role, User } from "@/lib/types";
import { agoText, mailboxName, mailboxState, TONE_TEXT } from "@/lib/inbox";
import { useNow } from "@/lib/motion";
import { listQuery, useListState } from "@/lib/listState";
import { cn, formatDate, relativeTime } from "@/lib/utils";
import { Avatar, Badge, Button, Card, CardBody, CardHeader, CountUp, Dialog, ErrorState, Input, Label, PageHeader, Select, Skeleton, Switch, Table, Td, Th } from "@/components/ui";
import { ScoringModelCard, useScoringModel } from "@/components/ScoringModel";
import { RejectionSettings } from "@/components/RejectionSettings";
import { FilterBar, NoMatches, Pagination, SearchInput } from "@/components/ListControls";
import { describeFilters, ExportButton, exportParams } from "@/components/export/ExportDialog";
import { CompanyPicker } from "@/components/CompanyPicker";
import { AddAccount, ROLE_OPTIONS } from "@/components/AddAccount";

interface SettingsData {
  ai: { extraction_model: string; ocr_mode: string; ocr_model: string };
  uploads: { max_file_mb: number; max_files_per_batch: number; allow_images: boolean };
  processing: { max_attempts: number; worker_threads: number; ai_max_concurrency: number };
  retention: { enabled: boolean; candidate_retention_days: number };
  environment: {
    ai_configured: boolean; ai_base_url: string; embedding_model: string; embedding_dimensions: number;
    database_embedding_model: string | null; malware_scanner: string; worker_in_api: boolean;
  };
}

const DESCRIPTION: Record<Role, string> = {
  super_admin: "Platform settings, companies' inboxes and accounts. Changes are recorded in the audit log",
  developer: "Your company's inboxes, rejection e-mails, AI status, accounts and audit log. Platform settings are managed by the super admin",
  recruiter: "Rejection e-mails and your account. Your company's developer manages accounts and inboxes",
  employee: "Your account. Your company's developer manages accounts and inboxes",
};

export default function SettingsPage() {
  const { user, isSuperAdmin } = useAuth();
  const [params, setParams] = useSearchParams();
  const allowed = settingsTabsFor(user?.role);
  const first = allowed[0]!;
  const tab = settingsTab(user?.role, params.get("tab"));
  // A new tab starts with its own lists unfiltered.
  const setTab = (next: SettingsTab) => setParams(next === first ? {} : { tab: next });
  const q = useQuery({ queryKey: ["settings"], queryFn: () => api.get<SettingsData>("/settings"), enabled: isSuperAdmin });

  // Result of the Google sign-in redirect (/settings?tab=gmail&gmail=connected|denied|error&message=...&company=...).
  const handled = useRef<string | null>(null);
  useEffect(() => {
    const outcome = params.get("gmail");
    if (!outcome || handled.current === params.toString()) return;  // once, also under StrictMode
    handled.current = params.toString();
    const who = params.get("message");
    const noSend = params.get("send") === "no";
    if ((outcome === "connected" || outcome === "reconnected") && noSend) {
      toast.warning(`${who || "Gmail"} ${outcome}, without permission to send`, {
        description: "CVs are imported, but rejection e-mails cannot go out from it. Click Allow sending and tick “Send email on your behalf”",
        duration: 12000,
      });
    } else if (outcome === "connected") toast.success(`${who || "Gmail"} connected. New CVs will be imported automatically.`);
    else if (outcome === "reconnected") toast.success(`${who || "Gmail"} reconnected.`);
    else if (outcome === "denied") toast.error("Gmail was not connected: access was not granted.");
    else toast.error(params.get("message") || "Gmail could not be connected.");
    const company = companyParam(params.get("company"));
    setParams(company ? { tab: "gmail", company: String(company) } : { tab: "gmail" }, { replace: true });
  }, [params, setParams]);

  const tabs = allowed.map((value) => ({ value, label: SETTINGS_TAB_LABEL[value] }));
  const needsSettings = tab === "uploads" || tab === "retention" || (tab === "ai" && isSuperAdmin);
  // The sections are listed under Settings in the sidebar. Where the sidebar can't show them (folded to icons, or a
  // drawer on narrow screens), a picker on the page keeps every section one click away.
  const rail = useSidebarRail();

  return (
    <>
      <PageHeader title="Settings" description={DESCRIPTION[user?.role ?? "employee"]} />
      {tabs.length > 1 && (
        <div className={cn("-mt-3 mb-6", !rail && "lg:hidden")}>
          <Select className="w-full sm:w-72" value={tab} onChange={setTab} options={tabs} aria-label="Settings section" />
        </div>
      )}
      {tab === "account" ? <Account />
        : tab === "rejections" ? <RejectionSettings />
        : tab === "platform" ? <PlatformOverview />
        : tab === "gmail" ? <GmailTab />
        : tab === "email" ? <MailSettingsCard />
        : tab === "scoring" ? <ScoringInfo />
        : tab === "users" ? <Users />
        : tab === "audit" ? <AuditLog />
        : tab === "ai" && !isSuperAdmin ? <CompanyAI />
        : !needsSettings ? <Account />
        : q.isError ? <ErrorState error={q.error} />
        : !q.data ? <Skeleton className="h-80" />
        : tab === "ai" ? <AISettings data={q.data} />
        : tab === "uploads" ? <UploadSettings data={q.data} />
        : <RetentionSettings data={q.data} />}
    </>
  );
}

const OCR_OPTIONS = [
  { value: "auto", label: "Automatic", description: "Tesseract if installed, otherwise the vision model" },
  { value: "tesseract", label: "Tesseract only" },
  { value: "vision", label: "Vision model only" },
  { value: "off", label: "Disabled", description: "Scanned pages are not read" },
];

function useSaveSection(section: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: unknown) => api.put(`/settings/${section}`, body),
    onSuccess: () => { toast.success("Settings saved"); qc.invalidateQueries({ queryKey: ["settings"] }); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Save failed"),
  });
}

function ScoringInfo() {
  const model = useScoringModel();
  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-[360px_minmax(0,1fr)]">
      <ScoringModelCard />
      <Card>
        <CardHeader title="Why scoring is not configurable" description={model.data ? `Model version ${model.data.version}` : undefined} />
        <CardBody className="space-y-3 text-sm leading-relaxed text-muted-foreground">
          <p>Every job and every CV is scored with one fixed model defined in the backend code. This keeps scores comparable across jobs and prevents results from being tuned for individual candidates.</p>
          <p>The model was calibrated against real and test CVs with recruiter-judged expected scores, and an automated test checks those expectations on every change. Changing it is a code change that has to pass that test.</p>
          <p>HR still controls <strong className="text-foreground">what</strong> is required for each job: when reviewing a job description you can edit skill groups, mark groups as core or mandatory, and edit responsibilities and qualifications.</p>
        </CardBody>
      </Card>
    </div>
  );
}

function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Settings → Gmail. A developer manages their company's inboxes; the super admin picks a company, and also keeps
 *  the shared Google app that every company's inboxes may sign in with. */
function GmailTab() {
  const { isSuperAdmin } = useAuth();
  const [params, setParams] = useSearchParams();
  if (!isSuperAdmin) return <GmailSettings companyId={null} />;
  const company = companyParam(params.get("company"));
  const pick = (id: number | null) => setParams(id ? { tab: "gmail", company: String(id) } : { tab: "gmail" });
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader title="Company inboxes"
          description="Each company's Gmail inboxes bring its CVs in. Pick a company to connect, edit or remove its inboxes; the CVs stay with that company"
          action={<CompanyPicker value={company} onChange={pick} />} />
        {!company && (
          <CardBody className="pt-1">
            <p className="flex items-center gap-3 rounded-lg bg-sunken px-4 py-3 text-[0.8125rem] text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
              <Building2 className="h-4 w-4 shrink-0" /> Choose a company to see its inboxes
            </p>
          </CardBody>
        )}
      </Card>
      {company && <GmailSettings key={company} companyId={company} />}
      <SharedGoogleApp />
    </div>
  );
}

/** The shared Google app (a platform setting, super admin only): one Client ID and secret any inbox may use. */
function SharedGoogleApp() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["gmail", "platform"], queryFn: () => api.get<GmailState>("/pipeline/gmail") });
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [confirmShared, setConfirmShared] = useState(false);
  const loadedClient = useRef<string | null>(null);
  useEffect(() => {
    // Fill the Client ID once per value from the server; never overwrite what is being typed.
    if (q.data && loadedClient.current !== (q.data.client_id ?? "")) {
      loadedClient.current = q.data.client_id ?? "";
      setClientId(q.data.client_id ?? "");
    }
  }, [q.data]);
  const saveCreds = useMutation({
    mutationFn: () => api.put<GmailState>("/pipeline/gmail/credentials", { client_id: clientId.trim(), client_secret: secret.trim() || null }),
    onSuccess: (g) => {
      setSecret("");
      setConfirmShared(false);
      qc.setQueryData(["gmail", "platform"], g);
      qc.invalidateQueries({ queryKey: ["gmail"] });
      toast.success("Google credentials saved");
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Request failed"),
  });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Skeleton className="h-60" />;
  const g = q.data;
  const sharedChanging = !!g.client_id && !!clientId.trim() && clientId.trim() !== g.client_id;
  const copy = () => navigator.clipboard?.writeText(g.redirect_uri).then(() => toast.success("Redirect URI copied"));
  return (
    <Card>
      <CardHeader title="Shared Google app"
        description="One Client ID and secret that every company's inboxes can sign in with, unless an inbox has its own Google app" />
      <CardBody className="space-y-4 pt-1 text-sm">
        <div>
          <Label htmlFor="gcid">Client ID</Label>
          <Input id="gcid" value={clientId} placeholder="1234567890-abc123.apps.googleusercontent.com" autoComplete="off"
            onChange={(e) => setClientId(e.target.value)} />
        </div>
        <div>
          <Label htmlFor="gcs" hint={g.has_client_secret ? "(saved, leave empty to keep it)" : undefined}>Client secret</Label>
          <Input id="gcs" type="password" value={secret} autoComplete="new-password"
            placeholder={g.has_client_secret ? "••••••••••••••••" : "GOCSPX-..."} onChange={(e) => setSecret(e.target.value)} />
        </div>
        <div>
          <Label>Authorized redirect URI <span className="text-muted-foreground">(add this in Google Cloud)</span></Label>
          <div className="flex gap-2">
            <Input readOnly value={g.redirect_uri} className="font-mono text-xs" onFocus={(e) => e.currentTarget.select()} />
            <Button variant="outline" size="icon" aria-label="Copy redirect URI" onClick={copy}><Copy className="h-4 w-4" /></Button>
          </div>
        </div>
        {sharedChanging && (
          <p className="flex items-start gap-2 rounded-lg bg-warning-soft px-3 py-2 text-xs text-warning">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            A different Client ID signs out every inbox, in every company, that uses the shared app; each one then has to be
            reconnected. Inboxes with their own Google app are not affected
          </p>
        )}
        <div className="flex justify-end">
          <Button variant="outline" disabled={!clientId.trim() || (!secret.trim() && !g.has_client_secret)} loading={saveCreds.isPending}
            onClick={() => (sharedChanging ? setConfirmShared(true) : saveCreds.mutate())}>Save credentials</Button>
        </div>
      </CardBody>
      <Dialog open={confirmShared} onClose={() => setConfirmShared(false)} title="Change the shared Client ID?"
        description="Google ties each sign-in to the app that made it"
        footer={<>
          <Button variant="outline" onClick={() => setConfirmShared(false)}>Cancel</Button>
          <Button variant="destructive" loading={saveCreds.isPending} onClick={() => saveCreds.mutate()}>Save and sign them out</Button>
        </>}>
        <p className="text-sm leading-relaxed text-muted-foreground">
          Every inbox that signs in with the shared app stops importing until it is reconnected, in every company.
          Inboxes with their own Google app keep working.
        </p>
      </Dialog>
    </Card>
  );
}

function GmailSettings({ companyId }: { companyId: number | null }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { can } = useAuth();
  const canWork = can("recruiter");  // checking an inbox and fetching older CVs handle the company's CVs
  const key = ["gmail", companyId ?? "own"];
  const scope = companyId ? `?company_id=${companyId}` : "";
  const q = useQuery({ queryKey: key, queryFn: () => api.get<GmailState>(`/pipeline/gmail${scope}`), refetchInterval: 15000 });
  const now = useNow(15000);
  const [editing, setEditing] = useState<Mailbox | null>(null);
  const [removing, setRemoving] = useState<Mailbox | null>(null);
  const [adding, setAdding] = useState(false);
  const [appFor, setAppFor] = useState<Mailbox | null>(null);
  const [guide, setGuide] = useState(false);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["gmail"] });
    qc.invalidateQueries({ queryKey: ["pipeline-summary"] });
    qc.invalidateQueries({ queryKey: ["companies"] });
  };
  const fail = (e: unknown) => toast.error(e instanceof Error ? e.message : "Request failed");
  // A mailbox id reconnects it; null adds one with the shared app; a Client ID and secret add one with its own app.
  const connect = useMutation({
    mutationFn: (v: number | null | OwnApp) =>
      api.post<{ auth_url: string }>("/pipeline/gmail/connect", {
        ...(typeof v === "number" ? { mailbox_id: v } : v ?? {}),
        ...(companyId ? { company_id: companyId } : {}),
      }),
    onSuccess: (r) => window.location.assign(r.auth_url),
    onError: fail,
  });
  const saveApp = useMutation({
    mutationFn: ({ id, body }: { id: number; body: { client_id: string | null; client_secret?: string | null }; reconnect: boolean }) =>
      api.put<GmailState>(`/pipeline/gmail/mailboxes/${id}/google-app${scope}`, body),
    onSuccess: (g, v) => {
      qc.setQueryData(key, g);
      refresh();
      setAppFor(null);
      if (v.reconnect) connect.mutate(v.id);  // straight on to Google to sign in with the new app
      else toast.success("Google app saved");
    },
    onError: fail,
  });
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: { enabled?: boolean; label?: string | null; import_since?: string } }) =>
      api.put<Mailbox>(`/pipeline/gmail/mailboxes/${id}${scope}`, body),
    onSuccess: () => { refresh(); toast.success("Saved"); },
    onError: fail,
  });
  const check = useMutation({
    mutationFn: (id: number) => api.post(`/pipeline/gmail/mailboxes/${id}/check`),
    onSuccess: () => { refresh(); toast.success("Checking now"); },
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.del<GmailState>(`/pipeline/gmail/mailboxes/${id}${scope}`),
    onSuccess: (g) => { qc.setQueryData(key, g); refresh(); setRemoving(null); toast.success("Mailbox removed"); },
    onError: fail,
  });

  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Skeleton className="h-80" />;
  const g = q.data;
  const full = g.mailboxes.length >= g.max_mailboxes;
  const copy = () => navigator.clipboard?.writeText(g.redirect_uri).then(() => toast.success("Redirect URI copied"));
  const interval = g.poll_interval_seconds || 120;

  return (
    <div>
      <div className="space-y-6">
        <Card>
          <CardHeader title={companyId && g.company ? `${g.company.name}: mailboxes` : "Connected mailboxes"}
            description={`E-mails are never changed, moved or deleted; the only e-mails sent are rejection e-mails, when switched on. Each mailbox is checked every ${Math.round(interval / 60)} minutes and every CV found goes to ${companyId ? "this company" : "your company"} only`}
            action={
              <div className="flex items-center gap-1.5">
                <Button variant="ghost" size="icon" aria-label="Google setup guide" title="Google setup guide" onClick={() => setGuide(true)}>
                  <Info className="h-4 w-4" />
                </Button>
                <Button size="sm" disabled={full} title={full ? `At most ${g.max_mailboxes} mailboxes` : undefined}
                  onClick={() => setAdding(true)}>
                  <Plus className="h-3.5 w-3.5" /> Add Gmail account
                </Button>
              </div>
            } />
          {g.mailboxes.length === 0 ? (
            <CardBody className="pt-1">
              <div className="flex items-center gap-3 rounded-lg bg-sunken px-4 py-3 text-[0.8125rem] text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
                <Mail className="h-4 w-4 shrink-0" />
                <span className="flex-1">No mailbox yet. Click Add Gmail account and sign in with the HR mailbox</span>
                <button type="button" onClick={() => setGuide(true)} className="shrink-0 font-medium text-foreground underline-offset-2 hover:underline">
                  Setup guide
                </button>
              </div>
            </CardBody>
          ) : (
            <ul className="border-t border-border">
              {g.mailboxes.map((m) => {
                const st = mailboxState(m, now, interval);
                const busy = (v: unknown) => v === m.id;
                return (
                  <li key={m.id} className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b border-border px-5 py-3.5 last:border-b-0">
                    <span className={cn("live-dot shrink-0", TONE_TEXT[st.tone], st.live && "pulse")} />
                    <div className="min-w-50 flex-1">
                      <p className="text-sm font-medium [overflow-wrap:anywhere]">
                        {mailboxName(m)}
                        {m.label && <span className="ml-2 font-normal text-faint">{m.email}</span>}
                      </p>
                      <p className="mt-0.5 text-xs text-faint">
                        {[st.label, st.live ? agoText(st.since) : null, `${m.cvs_imported} CV${m.cvs_imported === 1 ? "" : "s"}`,
                          m.import_since ? `from ${formatDate(m.import_since)}` : null, m.own_app ? "Own Google app" : null].filter(Boolean).join(" · ")}
                      </p>
                      {m.last_error && (m.status !== "connected" || !m.connected) && (
                        <p className={cn("mt-1 text-xs [overflow-wrap:anywhere]", m.status === "reauth_required" ? "text-destructive" : "text-warning")}>{m.last_error}</p>
                      )}
                      {m.connected && !m.can_send && (
                        <p className="mt-1 text-xs text-warning">Not allowed to send: rejection e-mails cannot go out from it. Click Allow sending</p>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 max-sm:w-full max-sm:flex-nowrap max-sm:pl-6">
                      {m.connected ? (
                        <>
                          <Switch checked={m.enabled} label={`Import from ${m.email}`} disabled={update.isPending && busy(update.variables?.id)}
                            onChange={(v) => update.mutate({ id: m.id, body: { enabled: v } })} />
                          <span className="mr-1 text-xs text-muted-foreground sm:w-13">{m.enabled ? "On" : "Paused"}</span>
                          {canWork && (
                            <>
                              <Button variant="ghost" size="sm" disabled={!m.enabled} loading={check.isPending && busy(check.variables)}
                                onClick={() => check.mutate(m.id)}><RefreshCw className="h-3.5 w-3.5" /> Check now</Button>
                              <Button variant="ghost" size="icon" disabled={!m.enabled} aria-label={`Fetch older CVs from ${m.email}`}
                                title={m.enabled ? "Fetch older CVs" : "Switch the inbox on to fetch older CVs"}
                                onClick={() => navigate(`/pipeline?fetch=${m.id}`)}><History className="h-3.5 w-3.5" /></Button>
                            </>
                          )}
                          {!m.can_send && (
                            <Button variant="outline" size="sm" disabled={!g.configured && !m.own_app} loading={connect.isPending && busy(connect.variables)}
                              title="Sign in again and allow sending, for rejection e-mails" onClick={() => connect.mutate(m.id)}>
                              <Send className="h-3.5 w-3.5" /> Allow sending
                            </Button>
                          )}
                        </>
                      ) : (
                        <Button size="sm" disabled={!g.configured && !m.own_app} loading={connect.isPending && busy(connect.variables)}
                          title={!g.configured && !m.own_app ? "Save the shared Google app or give this mailbox its own" : undefined}
                          onClick={() => connect.mutate(m.id)}><Mail className="h-3.5 w-3.5" /> Reconnect</Button>
                      )}
                      <Button variant="ghost" size="icon" className="max-sm:ml-auto" aria-label={`Google app for ${m.email}`} title="Google app"
                        onClick={() => setAppFor(m)}><KeyRound className="h-3.5 w-3.5" /></Button>
                      <Button variant="ghost" size="icon" aria-label={`Edit ${m.email}`} onClick={() => setEditing(m)}><Pencil className="h-3.5 w-3.5" /></Button>
                      <Button variant="ghost" size="icon" aria-label={`Remove ${m.email}`} className="text-faint hover:text-destructive"
                        onClick={() => setRemoving(m)}><Trash2 className="h-3.5 w-3.5" /></Button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
          {full && <p className="border-t border-border px-5 py-2.5 text-xs text-faint">{g.max_mailboxes} mailboxes is the maximum. Remove one to add another</p>}
        </Card>

        {!g.configured && (
          <p className="flex items-start gap-2.5 rounded-lg bg-sunken px-4 py-3 text-[0.8125rem] leading-5 text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-faint" />
            {companyId ? "The shared Google app is not saved yet (below). Until then, each mailbox needs its own Google app"
              : "The shared Google app is not set up yet: the super admin saves it. Until then, give each mailbox its own Google app when you add it"}
          </p>
        )}
      </div>

      <Dialog open={guide} onClose={() => setGuide(false)} title="One-time Google setup" wide
        description="About 10 minutes, done once per Google Workspace"
        footer={<Button variant="outline" onClick={() => setGuide(false)}>Close</Button>}>
          <ol className="list-decimal space-y-2.5 pl-4 text-[0.8125rem] leading-relaxed text-muted-foreground">
            <li>Open <strong className="text-foreground">console.cloud.google.com</strong>, create a project, then go to <em>APIs &amp; Services → Library</em> and enable the <strong className="text-foreground">Gmail API</strong>.</li>
            <li>Open <em>OAuth consent screen</em> and choose <strong className="text-foreground">Internal</strong>, while signed in to the Google Workspace that owns the mailbox. Internal needs no publishing and no verification. Add the scopes <code className="text-foreground">gmail.readonly</code> and <code className="text-foreground">gmail.send</code> (send is only used for rejection e-mails).</li>
            <li>Open <em>Credentials → Create credentials → OAuth client ID</em>, type <strong className="text-foreground">Web application</strong>, and add this redirect URI under <em>Authorized redirect URIs</em>:
              <button type="button" onClick={copy} className="mt-1.5 flex w-full items-center gap-2 rounded-md bg-sunken px-2.5 py-1.5 text-left font-mono text-xs text-foreground shadow-[inset_0_0_0_1px_var(--border)] hover:bg-hover">
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{g.redirect_uri}</span>
                <Copy className="h-3.5 w-3.5 shrink-0 text-faint" aria-hidden />
                <span className="sr-only">Copy redirect URI</span>
              </button>
            </li>
            <li>The shared Google app is saved once by the super admin, for every company. A mailbox in another Workspace: repeat steps 1 to 3 signed in to that Workspace, and enter that Client ID and secret when you add the mailbox (<em>Its own Google app</em>).</li>
            <li>Then click <strong className="text-foreground">Add Gmail account</strong> and sign in with an HR mailbox. Repeat for every mailbox that receives CVs, up to {g.max_mailboxes}.</li>
            <li>Personal Gmail addresses cannot use Internal: choose <strong className="text-foreground">External</strong> and click <strong className="text-foreground">Publish app</strong> so the status is <em>In production</em> (in “Testing” Google ends the access every 7 days). Google then shows an “unverified app” notice once per mailbox: choose <em>Advanced → Continue</em>.</li>
          </ol>
      </Dialog>

      <AddMailbox open={adding} g={g} onClose={() => setAdding(false)} busy={connect.isPending && typeof connect.variables !== "number"}
        onContinue={(own) => connect.mutate(own)} />
      <MailboxApp mailbox={appFor} g={g} onClose={() => setAppFor(null)} saving={saveApp.isPending || connect.isPending}
        onSave={(m, body, reconnect) => saveApp.mutate({ id: m.id, body, reconnect })} />
      <EditMailbox mailbox={editing} onClose={() => setEditing(null)} saving={update.isPending}
        onSave={(id, body) => update.mutate({ id, body }, { onSuccess: () => setEditing(null) })} />
      <Dialog open={!!removing} onClose={() => setRemoving(null)} title={`Remove ${removing?.email ?? "mailbox"}`}
        description="The app stops reading this mailbox and its access at Google is revoked"
        footer={<>
          <Button variant="outline" onClick={() => setRemoving(null)}>Cancel</Button>
          <Button variant="destructive" loading={remove.isPending} onClick={() => removing && remove.mutate(removing.id)}>Remove mailbox</Button>
        </>}>
        <p className="text-sm leading-relaxed text-muted-foreground">
          {(removing?.cvs_imported ?? 0) === 1 ? "The CV already received stays" : `The ${removing?.cvs_imported ?? 0} CVs already received stay`} in the candidate database.
          If you add this mailbox again later, e-mails that were already read are not imported a second time.
        </p>
      </Dialog>
    </div>
  );
}

interface OwnApp {
  client_id: string;
  client_secret: string;
}
type AppChoice = "shared" | "own";

/** Which Google app signs a mailbox in: the shared one, or its own Client ID and secret (another Workspace). */
function AppFields({ g, choice, onChoice, clientId, onClientId, secret, onSecret, secretSaved }: {
  g: GmailState;
  choice: AppChoice;
  onChoice: (c: AppChoice) => void;
  clientId: string;
  onClientId: (v: string) => void;
  secret: string;
  onSecret: (v: string) => void;
  secretSaved?: boolean;
}) {
  const copy = () => navigator.clipboard?.writeText(g.redirect_uri).then(() => toast.success("Redirect URI copied"));
  return (
    <div className="space-y-4">
      <div role="radiogroup" aria-label="Google app" className="grid gap-2 sm:grid-cols-2">
        <label className="xp-choice">
          <input type="radio" name="gapp" className="xp-sr-input" checked={choice === "shared"} disabled={!g.configured}
            onChange={() => onChoice("shared")} />
          <span className="min-w-0 flex-1">
            <span className="xp-choice-title block text-[0.8125rem]">Shared Google app</span>
            <span className="block text-xs text-faint">{g.configured ? "Saved by the super admin, for every company" : "None saved yet"}</span>
          </span>
        </label>
        <label className="xp-choice">
          <input type="radio" name="gapp" className="xp-sr-input" checked={choice === "own"} onChange={() => onChoice("own")} />
          <span className="min-w-0 flex-1">
            <span className="xp-choice-title block text-[0.8125rem]">Its own Google app</span>
            <span className="block text-xs text-faint">For a mailbox in another Workspace</span>
          </span>
        </label>
      </div>
      <div aria-live="polite" className="flex items-start gap-2.5 rounded-lg bg-sunken px-3 py-2.5 text-xs leading-relaxed text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-faint" aria-hidden />
        {choice === "shared" ? (
          <p>
            <strong className="font-medium text-foreground">Shared Google app:</strong> one Client ID and secret, saved once by the
            super admin, used by every mailbox that picks it. Choose this when the mailbox is in the Workspace that app belongs to,
            for example hr@company.com and careers@company.com.
          </p>
        ) : (
          <p>
            <strong className="font-medium text-foreground">Its own Google app:</strong> a separate Client ID and secret just for this
            mailbox. Choose this when the mailbox is on a different company domain, for example hr@company.com and hr@company-two.com.
            Someone from that domain creates the app in Google Cloud and sets it to <em>Internal</em>: no publishing, no verification
            and no “unverified app” warning.
          </p>
        )}
      </div>
      {choice === "own" && (
        <>
          <div>
            <Label htmlFor="ogcid">Client ID</Label>
            <Input id="ogcid" value={clientId} placeholder="1234567890-abc123.apps.googleusercontent.com" autoComplete="off"
              onChange={(e) => onClientId(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="ogcs" hint={secretSaved ? "(saved, leave empty to keep it)" : undefined}>Client secret</Label>
            <Input id="ogcs" type="password" value={secret} autoComplete="new-password"
              placeholder={secretSaved ? "••••••••••••••••" : "GOCSPX-..."} onChange={(e) => onSecret(e.target.value)} />
          </div>
          <p className="text-xs leading-relaxed text-faint">
            In that Google Cloud project, set the consent screen to <em>Internal</em> and add this redirect URI to the OAuth client:
            <button type="button" onClick={copy} className="mt-1 flex w-full items-center gap-2 rounded-md bg-sunken px-2.5 py-1.5 text-left font-mono text-[0.6875rem] text-foreground shadow-[inset_0_0_0_1px_var(--border)] hover:bg-hover">
              <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{g.redirect_uri}</span>
              <Copy className="h-3.5 w-3.5 shrink-0 text-faint" aria-hidden />
              <span className="sr-only">Copy redirect URI</span>
            </button>
          </p>
        </>
      )}
    </div>
  );
}

function AddMailbox({ open, g, onClose, onContinue, busy }: {
  open: boolean;
  g: GmailState;
  onClose: () => void;
  onContinue: (own: OwnApp | null) => void;
  busy: boolean;
}) {
  const [choice, setChoice] = useState<AppChoice>("shared");
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const configured = g.configured;
  useEffect(() => {
    if (open) {
      setChoice(configured ? "shared" : "own");
      setClientId("");
      setSecret("");
    }
  }, [open, configured]);
  if (!open) return null;
  const ready = choice === "shared" ? g.configured : !!clientId.trim() && !!secret.trim();
  return (
    <Dialog open onClose={onClose} title="Add Gmail account"
      description="Google then asks you to pick the mailbox and allow reading it and sending e-mail (only used for rejection e-mails)"
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button disabled={!ready} loading={busy}
          onClick={() => onContinue(choice === "own" ? { client_id: clientId.trim(), client_secret: secret.trim() } : null)}>
          Continue to Google
        </Button>
      </>}>
      <AppFields g={g} choice={choice} onChoice={setChoice} clientId={clientId} onClientId={setClientId} secret={secret} onSecret={setSecret} />
    </Dialog>
  );
}

/** Give one mailbox its own Google app, change it, or move it back to the shared one. */
function MailboxApp({ mailbox, g, onClose, onSave, saving }: {
  mailbox: Mailbox | null;
  g: GmailState;
  onClose: () => void;
  onSave: (m: Mailbox, body: { client_id: string | null; client_secret?: string | null }, reconnect: boolean) => void;
  saving: boolean;
}) {
  const [choice, setChoice] = useState<AppChoice>("shared");
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  useEffect(() => {
    if (mailbox) {
      setChoice(mailbox.own_app ? "own" : "shared");
      setClientId(mailbox.client_id ?? "");
      setSecret("");
    }
  }, [mailbox]);
  if (!mailbox) return null;
  const own = choice === "own";
  const current = mailbox.own_app ? mailbox.client_id : g.client_id;
  const next = own ? clientId.trim() : g.client_id;
  const changesApp = next !== current;  // the sign-in belongs to the old app: sign in again
  const ready = own ? !!clientId.trim() && (!!secret.trim() || mailbox.own_app) : g.configured;
  const unchanged = own === mailbox.own_app && !changesApp && !secret.trim();
  const reconnect = changesApp || !mailbox.connected;
  return (
    <Dialog open onClose={onClose} title={`Google app for ${mailbox.email}`}
      description="The Google Cloud OAuth client this mailbox signs in with"
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button disabled={!ready || unchanged} loading={saving}
          onClick={() => onSave(mailbox, own ? { client_id: clientId.trim(), client_secret: secret.trim() || null } : { client_id: null }, reconnect)}>
          {reconnect ? "Save and reconnect" : "Save"}
        </Button>
      </>}>
      <AppFields g={g} choice={choice} onChoice={setChoice} clientId={clientId} onClientId={setClientId}
        secret={secret} onSecret={setSecret} secretSaved={mailbox.own_app} />
      {changesApp && mailbox.connected && (
        <p className="mt-4 flex items-start gap-2 rounded-lg bg-warning-soft px-3 py-2 text-xs text-warning">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          A different app signs this mailbox out. Google opens next so you can sign in to {mailbox.email} again
        </p>
      )}
    </Dialog>
  );
}

function EditMailbox({ mailbox, onClose, onSave, saving }: {
  mailbox: Mailbox | null;
  onClose: () => void;
  onSave: (id: number, body: { label: string | null; import_since?: string }) => void;
  saving: boolean;
}) {
  const [label, setLabel] = useState("");
  const [since, setSince] = useState("");
  useEffect(() => {
    if (mailbox) {
      setLabel(mailbox.label ?? "");
      setSince(toLocalInput(mailbox.import_since));
    }
  }, [mailbox]);
  if (!mailbox) return null;
  const sinceChanged = !!since && since !== toLocalInput(mailbox.import_since);
  return (
    <Dialog open onClose={onClose} title={`Edit ${mailbox.email}`}
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button loading={saving} onClick={() => onSave(mailbox.id, {
          label: label.trim() || null,
          ...(sinceChanged ? { import_since: new Date(`${since}T00:00:00`).toISOString() } : {}),
        })}>Save</Button>
      </>}>
      <div className="space-y-4">
        <div>
          <Label htmlFor="mblabel" hint="(optional, shown instead of the address)">Name</Label>
          <Input id="mblabel" value={label} maxLength={60} placeholder="Careers" onChange={(e) => setLabel(e.target.value)} />
        </div>
        <div>
          <Label htmlFor="mbsince" hint="(older e-mails are never imported)">Import e-mails received from</Label>
          <Input id="mbsince" type="date" className="w-48" value={since} onChange={(e) => setSince(e.target.value)} />
          <p className="mt-1.5 text-xs text-faint">An earlier date reads older e-mails once; e-mails already read are skipped. At most one year back</p>
        </div>
      </div>
    </Dialog>
  );
}

interface AICredentials {
  configured: boolean;
  key_hint: string | null;
  base_url: string;
  custom_endpoint: boolean;
  updated_at: string | null;
  checked_at: string | null;
  problem: string | null;
}

/** The OpenAI API key: entered here, checked with the provider, stored encrypted; only a hint is ever shown. */
function AIKeyCard() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["ai-credentials"], queryFn: () => api.get<AICredentials>("/settings/ai-credentials") });
  const [key, setKey] = useState("");
  const [endpoint, setEndpoint] = useState("");
  const [showEndpoint, setShowEndpoint] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const loaded = useRef<string | null>(null);
  useEffect(() => {
    if (q.data && loaded.current !== q.data.base_url) {
      loaded.current = q.data.base_url;
      setEndpoint(q.data.custom_endpoint ? q.data.base_url : "");
      setShowEndpoint(q.data.custom_endpoint);
    }
  }, [q.data]);
  const done = (c: AICredentials, msg: string) => {
    qc.setQueryData(["ai-credentials"], c);
    qc.invalidateQueries({ queryKey: ["settings"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
    qc.invalidateQueries({ queryKey: ["platform"] });
    toast.success(msg);
  };
  const fail = (e: unknown) => toast.error(e instanceof Error ? e.message : "Request failed");
  const save = useMutation({
    mutationFn: () => api.put<AICredentials>("/settings/ai-credentials", { api_key: key.trim() || null, base_url: endpoint.trim() || null }),
    onSuccess: (c) => { setKey(""); done(c, "API key checked and saved"); },
    onError: fail,
  });
  const test = useMutation({
    mutationFn: () => api.post<{ ok: boolean; models: number; status: AICredentials }>("/settings/ai-credentials/test"),
    onSuccess: (r) => done(r.status, `The key works${r.models ? ` · ${r.models} models available` : ""}`),
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: () => api.del<AICredentials>("/settings/ai-credentials"),
    onSuccess: (c) => { setConfirmRemove(false); done(c, "API key removed"); },
    onError: fail,
  });

  if (q.isError) return <Card><CardBody><ErrorState error={q.error} onRetry={() => q.refetch()} /></CardBody></Card>;
  if (!q.data) return <Skeleton className="h-48" />;
  const c = q.data;
  const endpointChanged = (endpoint.trim().replace(/\/+$/, "") || "https://api.openai.com/v1") !== c.base_url;
  const canSave = !!key.trim() || (c.configured && endpointChanged);

  return (
    <Card className="lg:col-span-2">
      <CardHeader title="OpenAI API key"
        description="Used to read CVs and job descriptions, create embeddings and write AI summaries. Stored encrypted; it is never shown again or sent to the browser" />
      <CardBody className="space-y-4 pt-1 text-sm">
        <div className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg px-3.5 py-2.5 text-[0.8125rem]",
          c.configured ? "bg-sunken shadow-[inset_0_0_0_1px_var(--border)]" : "bg-warning-soft text-warning")}>
          {c.configured ? <CheckCircle2 className="h-4 w-4 shrink-0 text-success" /> : <AlertTriangle className="h-4 w-4 shrink-0" />}
          {c.configured ? (
            <span>
              Key saved <code className="ml-1 font-mono text-foreground">{c.key_hint}</code>
              <span className="text-faint"> · {c.custom_endpoint ? c.base_url : "OpenAI"}{c.checked_at ? ` · last checked ${relativeTime(c.checked_at)}` : ""}</span>
            </span>
          ) : <span>{c.problem ?? "No API key yet. CVs and job descriptions cannot be read until one is saved"}</span>}
        </div>

        <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_auto] md:items-end">
          <div>
            <Label htmlFor="aikey" hint={c.configured ? "(leave empty to keep the saved key)" : undefined}>{c.configured ? "Replace the API key" : "API key"}</Label>
            <Input id="aikey" type="password" autoComplete="off" spellCheck={false} value={key} placeholder={c.configured ? `${c.key_hint} (saved)` : "sk-..."}
              onChange={(e) => setKey(e.target.value)} onKeyDown={(e) => e.key === "Enter" && canSave && save.mutate()} />
          </div>
          <div className="flex flex-wrap gap-2">
            <Button disabled={!canSave} loading={save.isPending} onClick={() => save.mutate()}>Check and save</Button>
            {c.configured && <Button variant="outline" loading={test.isPending} onClick={() => test.mutate()}>Test key</Button>}
            {c.configured && <Button variant="ghost" className="text-destructive" onClick={() => setConfirmRemove(true)}><Trash2 className="h-4 w-4" /> Remove</Button>}
          </div>
        </div>

        {showEndpoint ? (
          <div>
            <Label htmlFor="aiurl" hint="(optional: an OpenAI-compatible gateway, e.g. Azure or a local server)">Endpoint</Label>
            <Input id="aiurl" value={endpoint} placeholder="https://api.openai.com/v1" spellCheck={false} onChange={(e) => setEndpoint(e.target.value)} />
          </div>
        ) : (
          <button type="button" className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline" onClick={() => setShowEndpoint(true)}>
            Use another OpenAI-compatible endpoint
          </button>
        )}
        <p className="text-xs text-faint">The key is checked with the provider before it is saved and applies to every worker within seconds, without a restart. Create one at platform.openai.com → API keys</p>
      </CardBody>
      <Dialog open={confirmRemove} onClose={() => setConfirmRemove(false)} title="Remove the API key"
        description="CVs and job descriptions that arrive afterwards cannot be read until a new key is saved"
        footer={<>
          <Button variant="outline" onClick={() => setConfirmRemove(false)}>Cancel</Button>
          <Button variant="destructive" loading={remove.isPending} onClick={() => remove.mutate()}>Remove key</Button>
        </>}>
        <p className="text-sm text-muted-foreground">Scores, candidates and saved AI summaries stay as they are.</p>
      </Dialog>
    </Card>
  );
}

/* ---------------------------------------------------------------- outgoing email (sign-in codes) */
interface MailSettings {
  configured: boolean; host: string | null; port: number | null; security: MailSecurity; username: string | null;
  has_password: boolean; from_email: string | null; from_name: string; updated_at: string | null; checked_at: string | null;
  development: boolean; problem: string | null;
}
type MailSecurity = "starttls" | "ssl" | "none";
const MAIL_PORT: Record<MailSecurity, number> = { starttls: 587, ssl: 465, none: 25 };

function MailSettingsCard() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["mail-settings"], queryFn: () => api.get<MailSettings>("/settings/email") });
  const [form, setForm] = useState({ host: "", port: "587", security: "starttls" as MailSecurity, username: "", password: "", from_email: "", from_name: "Candihub" });
  const [confirmRemove, setConfirmRemove] = useState(false);
  const loaded = useRef<string | null>(null);
  useEffect(() => {
    const m = q.data;
    if (!m || loaded.current === (m.updated_at ?? "none")) return;
    loaded.current = m.updated_at ?? "none";
    setForm({ host: m.host ?? "", port: String(m.port ?? MAIL_PORT[m.security]), security: m.security, username: m.username ?? "",
      password: "", from_email: m.from_email ?? "", from_name: m.from_name || "Candihub" });
  }, [q.data]);

  const done = (m: MailSettings, msg: string) => {
    loaded.current = null;
    qc.setQueryData(["mail-settings"], m);
    qc.invalidateQueries({ queryKey: ["login-code-available"] });
    toast.success(msg);
  };
  const fail = (e: unknown) => toast.error(e instanceof Error ? e.message : "Request failed");
  const save = useMutation({
    mutationFn: () => api.put<MailSettings>("/settings/email", {
      host: form.host.trim(), port: Number(form.port) || null, security: form.security, username: form.username.trim() || null,
      password: form.password || null, from_email: form.from_email.trim(), from_name: form.from_name.trim() || null,
    }),
    onSuccess: (m) => done(m, "Mail server checked and saved"),
    onError: fail,
  });
  const test = useMutation({
    mutationFn: () => api.post<{ ok: boolean; sent_to: string; status: MailSettings }>("/settings/email/test"),
    onSuccess: (r) => done(r.status, `Test email sent to ${r.sent_to}`),
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: () => api.del<MailSettings>("/settings/email"),
    onSuccess: (m) => { setConfirmRemove(false); done(m, "Mail server removed"); },
    onError: fail,
  });

  if (q.isError) return <Card><CardBody><ErrorState error={q.error} onRetry={() => q.refetch()} /></CardBody></Card>;
  if (!q.data) return <Skeleton className="h-80" />;
  const m = q.data;
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const securityOptions = [
    { value: "starttls" as const, label: "STARTTLS", description: "Usually port 587" },
    { value: "ssl" as const, label: "SSL/TLS", description: "Usually port 465" },
    ...(m.development ? [{ value: "none" as const, label: "None", description: "Development only: a local test server" }] : []),
  ];
  const keepsPassword = m.has_password && form.username.trim() === (m.username ?? "");
  const canSave = !!form.host.trim() && !!form.from_email.trim() && (!form.username.trim() || !!form.password || keepsPassword);

  return (
    <div className="grid gap-5 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader title="Outgoing email"
          description="Sends the 6-digit codes for “Try another way” on the sign-in page, and a notice after each code sign-in. Nothing else is sent" />
        <CardBody className="space-y-4 pt-1 text-sm">
          <div className={cn("flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg px-3.5 py-2.5 text-[0.8125rem]",
            m.configured ? "bg-sunken shadow-[inset_0_0_0_1px_var(--border)]" : "bg-warning-soft text-warning")}>
            {m.configured ? <CheckCircle2 className="h-4 w-4 shrink-0 text-success" /> : <AlertTriangle className="h-4 w-4 shrink-0" />}
            {m.configured ? (
              <span>
                Sending from <span className="font-medium text-foreground">{m.from_email}</span>
                <span className="text-faint"> · {m.host}:{m.port}{m.checked_at ? ` · last checked ${relativeTime(m.checked_at)}` : ""}</span>
              </span>
            ) : (
              <span>{m.problem ?? (m.development
                ? "No mail server yet. In development, sign-in codes are written to the server log instead"
                : "No mail server yet. “Email me a sign-in code” is hidden on the sign-in page until one is saved")}</span>
            )}
          </div>

          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (canSave) save.mutate(); }}>
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_120px_160px]">
              <div>
                <Label htmlFor="smtp-host">SMTP server</Label>
                <Input id="smtp-host" value={form.host} placeholder="smtp.gmail.com" spellCheck={false} autoComplete="off"
                  onChange={(e) => set({ host: e.target.value })} />
              </div>
              <div>
                <Label htmlFor="smtp-port">Port</Label>
                <Input id="smtp-port" inputMode="numeric" value={form.port} onChange={(e) => set({ port: e.target.value.replace(/\D/g, "").slice(0, 5) })} />
              </div>
              <div>
                <Label htmlFor="smtp-security">Security</Label>
                <Select id="smtp-security" value={form.security} options={securityOptions}
                  onChange={(v) => set({ security: v, port: form.port === String(MAIL_PORT[form.security]) ? String(MAIL_PORT[v]) : form.port })} />
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <Label htmlFor="smtp-user" hint="(often the email address)">Username</Label>
                <Input id="smtp-user" value={form.username} spellCheck={false} autoComplete="off" onChange={(e) => set({ username: e.target.value })} />
              </div>
              <div>
                <Label htmlFor="smtp-pass" hint={keepsPassword ? "(saved, leave empty to keep it)" : undefined}>Password</Label>
                <Input id="smtp-pass" type="password" value={form.password} autoComplete="new-password" placeholder={keepsPassword ? "•••••••• (saved)" : "App password"}
                  onChange={(e) => set({ password: e.target.value })} />
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <Label htmlFor="smtp-from">Send from</Label>
                <Input id="smtp-from" type="email" value={form.from_email} placeholder="no-reply@yourcompany.com" spellCheck={false}
                  onChange={(e) => set({ from_email: e.target.value })} />
              </div>
              <div>
                <Label htmlFor="smtp-name">Sender name</Label>
                <Input id="smtp-name" value={form.from_name} maxLength={100} onChange={(e) => set({ from_name: e.target.value })} />
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button type="submit" disabled={!canSave} loading={save.isPending}>Check and save</Button>
              {m.configured && <Button type="button" variant="outline" loading={test.isPending} onClick={() => test.mutate()}><Mail className="h-4 w-4" /> Send test email</Button>}
              {m.configured && <Button type="button" variant="ghost" className="text-destructive" onClick={() => setConfirmRemove(true)}><Trash2 className="h-4 w-4" /> Remove</Button>}
            </div>
          </form>
          <p className="text-xs text-faint">
            Saving connects to the server and signs in to check it; no email is sent. The password is stored encrypted and never shown again.
            The test email goes to your own address.
          </p>
        </CardBody>
        <Dialog open={confirmRemove} onClose={() => setConfirmRemove(false)} title="Remove the mail server"
          description="“Email me a sign-in code” disappears from the sign-in page until a new one is saved"
          footer={<>
            <Button variant="outline" onClick={() => setConfirmRemove(false)}>Cancel</Button>
            <Button variant="destructive" loading={remove.isPending} onClick={() => remove.mutate()}>Remove mail server</Button>
          </>}>
          <p className="text-sm text-muted-foreground">Everyone can still sign in with their password.</p>
        </Dialog>
      </Card>

      <Card>
        <CardHeader title="Where to get these" />
        <CardBody className="space-y-3 pt-1 text-[0.8125rem] leading-5 text-muted-foreground">
          <p><span className="text-foreground">Google Workspace or Gmail:</span> smtp.gmail.com, STARTTLS, port 587, with an app password (Google account → Security → App passwords).</p>
          <p><span className="text-foreground">Microsoft 365:</span> smtp.office365.com, STARTTLS, port 587.</p>
          <p><span className="text-foreground">A sending service</span> (SendGrid, Mailgun, Amazon SES): use the SMTP details from its dashboard.</p>
        </CardBody>
      </Card>
    </div>
  );
}

function AISettings({ data }: { data: SettingsData }) {
  const [ai, setAi] = useState(data.ai);
  const [proc, setProc] = useState(data.processing);
  const saveAi = useSaveSection("ai");
  const saveProc = useSaveSection("processing");
  const reembed = useMutation({
    mutationFn: () => api.post<{ queued: number }>("/settings/reembed"),
    onSuccess: (r) => toast.success(`Queued ${r.queued} candidates for re-embedding`),
  });
  const env = data.environment;
  const modelMismatch = env.database_embedding_model && env.database_embedding_model !== env.embedding_model;
  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      <AIKeyCard />
      <Card>
        <CardHeader title="AI models" description="Which models read the documents" />
        <CardBody className="space-y-4 text-sm">
          <dl className="grid grid-cols-2 gap-2 text-xs">
            <dt className="text-muted-foreground">Endpoint</dt><dd className="[overflow-wrap:anywhere]">{env.ai_base_url}</dd>
            <dt className="text-muted-foreground">Embedding model</dt><dd>{env.embedding_model} ({env.embedding_dimensions} dims, fixed)</dd>
            <dt className="text-muted-foreground">Malware scanning</dt><dd>{env.malware_scanner}</dd>
          </dl>
          {modelMismatch && <p className="rounded-md bg-warning-soft px-3 py-2 text-xs text-warning">Stored embeddings were created with {env.database_embedding_model}. Re-embed to use {env.embedding_model}.</p>}
          <div><Label htmlFor="em">Extraction model</Label><Input id="em" value={ai.extraction_model} onChange={(e) => setAi({ ...ai, extraction_model: e.target.value })} /></div>
          <div>
            <Label htmlFor="ocr">OCR for scanned documents</Label>
            <Select id="ocr" value={ai.ocr_mode} onChange={(v) => setAi({ ...ai, ocr_mode: v })} options={OCR_OPTIONS} />
          </div>
          <div><Label htmlFor="ocrm">Vision OCR model</Label><Input id="ocrm" value={ai.ocr_model} onChange={(e) => setAi({ ...ai, ocr_model: e.target.value })} /></div>
          <div className="flex justify-end"><Button loading={saveAi.isPending} onClick={() => saveAi.mutate(ai)}>Save</Button></div>
        </CardBody>
      </Card>
      <Card>
        <CardHeader title="Processing" description="Applied within a few seconds, no restart needed" />
        <CardBody className="space-y-4 text-sm">
          <NumberField id="wt" label="Worker threads" hint="(CVs and jobs processed at the same time, 1–16)" min={1} max={16}
            value={proc.worker_threads} onChange={(v) => setProc({ ...proc, worker_threads: v })}
            note={env.worker_in_api ? "More threads process uploads faster but use more memory and AI capacity" : "Background processing runs in a separate worker process, which reads this value too"} />
          <NumberField id="ac" label="AI requests at once" hint="(across all threads, 1–32)" min={1} max={32}
            value={proc.ai_max_concurrency} onChange={(v) => setProc({ ...proc, ai_max_concurrency: v })}
            note="Lower it if OpenAI reports rate limits; raise it if your OpenAI tier allows more" />
          <NumberField id="ma" label="Maximum attempts" hint="(per document, with exponential back-off, 1–10)" min={1} max={10}
            value={proc.max_attempts} onChange={(v) => setProc({ ...proc, max_attempts: v })} />
          <div className="flex justify-end">
            <Button loading={saveProc.isPending}
              disabled={![[proc.worker_threads, 1, 16], [proc.ai_max_concurrency, 1, 32], [proc.max_attempts, 1, 10]].every(([v, lo, hi]) => Number.isInteger(v) && v >= lo && v <= hi)}
              onClick={() => saveProc.mutate(proc)}>Save</Button>
          </div>
          <div className="border-t border-border pt-4">
            <p className="text-sm font-medium">Re-embed all candidates</p>
            <p className="mt-1 text-xs text-muted-foreground">Only needed if stored embeddings were made with another model (a warning appears above when they were). Uses stored structured data, so CVs are not re-extracted.</p>
            <Button variant="outline" className="mt-3" loading={reembed.isPending} onClick={() => reembed.mutate()}>Queue re-embedding</Button>
          </div>
        </CardBody>
      </Card>
    </div>
  );
}

function UploadSettings({ data }: { data: SettingsData }) {
  const [u, setU] = useState(data.uploads);
  const save = useSaveSection("uploads");
  return (
    <Card className="max-w-xl">
      <CardHeader title="Upload limits" />
      <CardBody className="space-y-4">
        <div><Label htmlFor="mf">Maximum file size (MB)</Label><Input id="mf" type="number" min={1} max={50} value={u.max_file_mb} onChange={(e) => setU({ ...u, max_file_mb: Number(e.target.value) })} /></div>
        <div><Label htmlFor="mb">Maximum files per upload</Label><Input id="mb" type="number" min={1} max={1000} value={u.max_files_per_batch} onChange={(e) => setU({ ...u, max_files_per_batch: Number(e.target.value) })} /></div>
        <label className="flex items-center gap-3 text-sm"><Switch checked={u.allow_images} onChange={(v) => setU({ ...u, allow_images: v })} label="Allow image CVs" /> Accept image CVs (PNG/JPG, processed with OCR)</label>
        <div className="flex justify-end"><Button loading={save.isPending} onClick={() => save.mutate(u)}>Save</Button></div>
      </CardBody>
    </Card>
  );
}

function RetentionSettings({ data }: { data: SettingsData }) {
  const [r, setR] = useState(data.retention);
  const save = useSaveSection("retention");
  const preview = useQuery({ queryKey: ["retention-preview", data.retention], queryFn: () => api.get<{ candidates_affected: number; days: number }>("/settings/retention/preview") });
  return (
    <Card className="max-w-xl">
      <CardHeader title="Data retention" description="Candidates whose profile has had no activity for longer than the retention period are deleted automatically, together with their files" />
      <CardBody className="space-y-4">
        <label className="flex items-center gap-3 text-sm"><Switch checked={r.enabled} onChange={(v) => setR({ ...r, enabled: v })} label="Enable retention policy" /> Enable automatic deletion</label>
        <div><Label htmlFor="rd">Retention period (days)</Label><Input id="rd" type="number" min={30} max={3650} value={r.candidate_retention_days} onChange={(e) => setR({ ...r, candidate_retention_days: Number(e.target.value) })} /></div>
        {preview.data && (
          <p className="rounded-md bg-muted px-3 py-2 text-xs">With the saved period ({preview.data.days} days), <strong>{preview.data.candidates_affected}</strong> candidates are currently past retention.</p>
        )}
        <div className="flex justify-end"><Button loading={save.isPending} onClick={() => save.mutate(r)}>Save</Button></div>
      </CardBody>
    </Card>
  );
}

const ACTIVE_FILTER_OPTIONS = [
  { value: "", label: "Any status" },
  { value: "true", label: "Active" },
  { value: "false", label: "Deactivated" },
];

/** Settings → Users. A developer manages their company's accounts; the super admin every company's, with a company
 *  filter, and picks the company when adding an account. */
function Users() {
  const qc = useQueryClient();
  const { user: me, isSuperAdmin } = useAuth();
  const list = useListState({ prefix: "users-", filters: { q: "", role: "", active: "", company: "" } });
  const { q: search, role, active, company } = list.filters;
  const companyId = isSuperAdmin ? companyParam(company) : null;
  const qs = listQuery(list, { q: search, role, active, company_id: companyId ? String(companyId) : "" });
  const q = useQuery({ queryKey: ["users", qs], queryFn: () => api.get<Paged<User>>(`/users?${qs}`), placeholderData: keepPreviousData });
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<User | null>(null);
  const update = useMutation({
    mutationFn: ({ id, body }: { id: number; body: Partial<User> }) => api.patch(`/users/${id}`, body),
    onSuccess: () => {
      toast.success("Account updated");
      qc.invalidateQueries({ queryKey: ["users"] });
      qc.invalidateQueries({ queryKey: ["companies"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Update failed"),
  });
  const roleFilter = [
    { value: "", label: "All roles" },
    ...(isSuperAdmin ? [{ value: "super_admin", label: ROLE_LABEL.super_admin }] : []),
    ...ROLE_OPTIONS.map(({ value, label }) => ({ value, label })),
  ];
  const companies = useCompanies(isSuperAdmin);
  const companyFilter = [{ value: "", label: "All companies" },
    ...(companies.data?.items ?? []).map((c) => ({ value: String(c.id), label: c.name }))];
  // An account with no company that is not the super admin: a former super admin, kept for the audit trail.
  const retired = (u: User) => u.role !== "super_admin" && u.company_id === null;
  return (
    <Card data-list>
      <CardHeader title="Users & access"
        description={isSuperAdmin
          ? "Every company's accounts. Developer: runs one company · Recruiter: uploads, jobs, scoring, shortlists and deletions · Employee: read-only"
          : `${me?.company?.name ?? "Your company"}'s accounts. Developer: accounts, inboxes and the audit log · Recruiter: uploads, jobs, scoring, shortlists and deletions · Employee: read-only`}
        action={<Button size="sm" onClick={() => setOpen(true)}><Plus className="h-3.5 w-3.5" /> Add account</Button>} />
      <FilterBar isFiltered={list.isFiltered} onClear={list.clear} className="pt-0">
        <SearchInput className="min-w-50 flex-1" value={search} onChange={(v) => list.setFilter("q", v)} placeholder="Search name or email" label="Search accounts" />
        {isSuperAdmin && (
          <CompanyPicker className="w-48" value={companyId} allLabel="All companies"
            onChange={(id) => list.setFilter("company", id ? String(id) : "")} />
        )}
        <Select className="w-40" value={role} onChange={(v) => list.setFilter("role", v)} options={roleFilter} aria-label="Role" />
        <Select className="w-36" value={active} onChange={(v) => list.setFilter("active", v)} options={ACTIVE_FILTER_OPTIONS} aria-label="Account status" />
        <ExportButton className="ml-auto" request={{ source: "users", params: exportParams(qs),
          filters: describeFilters([["Search", search], ...(isSuperAdmin ? [["Company", company, companyFilter] as [string, string, typeof companyFilter]] : []),
            ["Role", role, roleFilter], ["Account status", active, ACTIVE_FILTER_OPTIONS]]) }} />
      </FilterBar>
      {q.isError ? <CardBody><ErrorState error={q.error} onRetry={() => q.refetch()} /></CardBody> : !q.data ? <CardBody><Skeleton className="h-32" /></CardBody> : !q.data.items.length ? (
        <NoMatches noun="accounts" onClear={list.clear} />
      ) : (
        <>
        <Table className={cn("transition-opacity duration-150", q.isPlaceholderData && "opacity-60")}>
          <thead><tr><Th>Name</Th><Th>Email</Th>{isSuperAdmin && <Th>Company</Th>}<Th>Role</Th><Th>Status</Th><Th>Last sign-in</Th><Th><span className="sr-only">Actions</span></Th></tr></thead>
          <tbody>
            {q.data.items.map((u) => {
              const self = u.id === me?.id;
              return (
                <tr key={u.id}>
                  <Td>
                    <div className="flex min-w-0 items-center gap-3">
                      <Avatar name={u.full_name} size={28} />
                      <span className="min-w-32 font-medium [overflow-wrap:anywhere]">{u.full_name}</span>
                      {self && <Badge>You</Badge>}
                    </div>
                  </Td>
                  <Td className="[overflow-wrap:anywhere]">{u.email}</Td>
                  {isSuperAdmin && (
                    <Td className="text-[0.8125rem] [overflow-wrap:anywhere]">
                      {u.company ? u.company.name : <span className="text-faint">{u.role === "super_admin" ? "Platform" : "None"}</span>}
                    </Td>
                  )}
                  <Td>
                    {u.role === "super_admin" ? (
                      <span className="inline-flex items-center gap-1.5 text-[0.8125rem]"
                        title={u.managed_by_env ? "There is only one super admin. Its sign-in is set by SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD in the server's .env" : "There is only one super admin. Hand the role over with the server command transfer-super-admin."}>
                        <Lock className="h-3.5 w-3.5 text-faint" /> Super admin
                      </span>
                    ) : retired(u) ? (
                      <span className="text-[0.8125rem] text-faint" title="This account held the super admin role before it was handed over">Former super admin</span>
                    ) : self ? (
                      <span className="text-[0.8125rem]" title="You can't change your own role">{roleLabel(u.role)}</span>
                    ) : (
                      <Select size="sm" className="w-36" value={u.role} disabled={update.isPending}
                        onChange={(v) => update.mutate({ id: u.id, body: { role: v as CompanyRole } })} aria-label={`Role of ${u.full_name}`}
                        options={ROLE_OPTIONS} />
                    )}
                  </Td>
                  <Td>
                    {u.role === "super_admin" ? <span className="text-xs text-faint">Always active</span>
                      : retired(u) ? <span className="text-xs text-faint">Deactivated</span>
                      : self ? <span className="text-xs">Active</span> : (
                      <label className="flex items-center gap-2 text-xs"><Switch checked={u.is_active} disabled={update.isPending} onChange={(v) => update.mutate({ id: u.id, body: { is_active: v } })} label={`Active: ${u.full_name}`} />{u.is_active ? "Active" : "Deactivated"}</label>
                    )}
                  </Td>
                  <Td className="text-xs text-muted-foreground">{u.last_login_at ? relativeTime(u.last_login_at) : "Never"}</Td>
                  <Td className="text-right">
                    {!self && !retired(u) && !(u.role === "super_admin") && (
                      <Button variant="ghost" size="icon" aria-label={`Edit ${u.full_name}`} title="Edit name or reset password"
                        onClick={() => setEditing(u)}><Pencil className="h-3.5 w-3.5" /></Button>
                    )}
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </Table>
        <Pagination noun="accounts" page={list.page} pageSize={list.pageSize} total={q.data.total} onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
        </>
      )}
      <AddAccount open={open} onClose={() => setOpen(false)} companyId={companyId} />
      <EditUser user={editing} onClose={() => setEditing(null)} />
    </Card>
  );
}

/** Rename an account or set a new password for it (the person is signed out of nothing; the old password stops working). */
function EditUser({ user, onClose }: { user: User | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  useEffect(() => { if (user) { setName(user.full_name); setPassword(""); } }, [user]);
  const save = useMutation({
    mutationFn: () => api.patch<User>(`/users/${user!.id}`, {
      ...(name.trim() !== user!.full_name ? { full_name: name.trim() } : {}),
      ...(password ? { password } : {}),
    }),
    onSuccess: () => {
      toast.success(password ? "Account updated and password reset" : "Account updated");
      qc.invalidateQueries({ queryKey: ["users"] });
      onClose();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Update failed"),
  });
  const changed = !!user && ((!!name.trim() && name.trim() !== user.full_name) || !!password);
  return (
    <Dialog open={!!user} onClose={onClose} title={user ? `Edit ${user.full_name}` : "Edit account"}
      description={user ? `${user.email}${user.company ? ` · ${user.company.name}` : ""}` : undefined}
      footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button loading={save.isPending} disabled={!changed} onClick={() => save.mutate()}>Save</Button></>}>
      <div className="space-y-3">
        <div><Label htmlFor="eun">Full name</Label><Input id="eun" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /></div>
        <div>
          <Label htmlFor="eup" hint="(leave empty to keep the current one)">New password</Label>
          <Input id="eup" type="password" autoComplete="new-password" maxLength={200} value={password} onChange={(e) => setPassword(e.target.value)} />
          <p className="mt-1.5 text-xs text-faint">At least 10 characters, with letters and numbers or symbols. Share it with the person; they can change it in My account</p>
        </div>
      </div>
    </Dialog>
  );
}

interface AuditItem { id: number; user: string | null; user_id: number | null; action: string; entity_type: string | null; entity_id: string | null; details: Record<string, unknown>; ip_address: string | null; created_at: string }
interface AuditFacets { categories: string[]; users: { id: number; name: string }[]; has_system: boolean }

const PERIOD_OPTIONS = [
  { value: "", label: "Any time" },
  { value: "24h", label: "Last 24 hours" },
  { value: "7d", label: "Last 7 days" },
  { value: "30d", label: "Last 30 days" },
  { value: "90d", label: "Last 90 days" },
];
const CATEGORY_LABEL: Record<string, string> = {
  auth: "Sign-ins and passwords", candidate: "Candidates", candidates: "Candidates", documents: "Documents", document: "Documents",
  job: "Jobs", jobs: "Jobs", settings: "Settings", user: "Accounts", users: "Accounts", shortlist: "Shortlists",
  identity: "Duplicates", processing: "Processing", match: "Searches", gmail: "Gmail", super_admin: "Super admin",
  company: "Companies", rejections: "Rejection e-mails", export: "Exports",
};
const categoryLabel = (c: string) => CATEGORY_LABEL[c] ?? c.charAt(0).toUpperCase() + c.slice(1).replace(/_/g, " ");

function AuditLog() {
  const { isSuperAdmin } = useAuth();
  const list = useListState({ prefix: "audit-", filters: { q: "", action: "", user: "", period: "" } });
  const { q: search, action, user, period } = list.filters;
  const qs = listQuery(list, { q: search, action, user_id: user, period });
  const q = useQuery({ queryKey: ["audit", qs], queryFn: () => api.get<Paged<AuditItem>>(`/audit-logs?${qs}`), placeholderData: keepPreviousData });
  const facets = useQuery({ queryKey: ["audit-facets"], queryFn: () => api.get<AuditFacets>("/audit-logs/facets"), staleTime: 60_000 });
  const categoryOptions = [{ value: "", label: "All actions" },
    ...(facets.data?.categories ?? []).map((c) => ({ value: c, label: categoryLabel(c), description: c }))];
  if (action && !categoryOptions.some((o) => o.value === action)) categoryOptions.push({ value: action, label: action, description: action });
  const userOptions = [{ value: "", label: "Everyone" },
    ...(facets.data?.has_system ? [{ value: "0", label: "System" }] : []),
    ...(facets.data?.users ?? []).map((u) => ({ value: String(u.id), label: u.name }))];
  if (user && !userOptions.some((o) => o.value === user)) userOptions.push({ value: user, label: user === "0" ? "System" : `User #${user}` });

  return (
    <Card data-list>
      <CardHeader title="Audit log" description={isSuperAdmin
        ? "Platform events: companies, accounts, platform settings and your own sign-ins. Each company's work is in its own log, kept by its developer"
        : "Your company's sign-ins, uploads, profile views, downloads, searches, deletions and configuration changes"} />
      <FilterBar isFiltered={list.isFiltered} onClear={list.clear} className="pt-0">
        <SearchInput className="min-w-50 flex-1" value={search} onChange={(v) => list.setFilter("q", v)} placeholder="Search action, entity, details or IP" label="Search the audit log" />
        <Select className="w-48" value={action} onChange={(v) => list.setFilter("action", v)} options={categoryOptions} aria-label="Action type" />
        <Select className="w-44" value={user} onChange={(v) => list.setFilter("user", v)} options={userOptions} aria-label="User" />
        <Select className="w-40" value={period} onChange={(v) => list.setFilter("period", v)} options={PERIOD_OPTIONS} aria-label="Time period" />
        <ExportButton className="ml-auto" request={{ source: "audit-log", params: exportParams(qs),
          filters: describeFilters([["Search", search], ["Action", action, categoryOptions], ["User", user, userOptions], ["Period", period, PERIOD_OPTIONS]]) }} />
      </FilterBar>
      {q.isError ? <CardBody><ErrorState error={q.error} onRetry={() => q.refetch()} /></CardBody> : !q.data ? <CardBody><Skeleton className="h-40" /></CardBody> : !q.data.items.length ? (
        list.isFiltered ? <NoMatches noun="entries" onClear={list.clear} /> : <CardBody className="text-sm text-muted-foreground">Nothing recorded yet</CardBody>
      ) : (
        <>
        <Table className={cn("transition-opacity duration-150", q.isPlaceholderData && "opacity-60")}>
          <thead><tr><Th>When</Th><Th>User</Th><Th>Action</Th><Th>Entity</Th><Th>Details</Th></tr></thead>
          <tbody>
            {q.data.items.map((a) => (
              <tr key={a.id}>
                <Td className="whitespace-nowrap text-xs text-muted-foreground">{formatDate(a.created_at, true)}</Td>
                <Td className="text-xs">{a.user ?? "System"}</Td>
                <Td><Badge>{a.action}</Badge></Td>
                <Td className="text-xs text-muted-foreground">{a.entity_type ? `${a.entity_type} ${a.entity_id ?? ""}` : "None"}</Td>
                <Td className="max-w-sm font-mono text-xs text-muted-foreground [word-break:break-all]">{Object.keys(a.details).length ? JSON.stringify(a.details) : ""}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
        <Pagination noun="entries" page={list.page} pageSize={list.pageSize} total={q.data.total} onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
        </>
      )}
    </Card>
  );
}

function Account() {
  const { user } = useAuth();
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const change = useMutation({
    mutationFn: () => api.post("/auth/change-password", { current_password: cur, new_password: next }),
    onSuccess: () => { toast.success("Password changed"); setCur(""); setNext(""); },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not change password"),
  });
  return (
    <Card className="max-w-xl">
      <CardHeader title="My account" description={`${user?.full_name} · ${user?.email}`} action={<Badge tone="primary"><ShieldCheck className="h-3 w-3" />{roleLabel(user?.role)}</Badge>} />
      {user?.managed_by_env ? (
        <CardBody>
          <div className="flex gap-3 rounded-xl bg-sunken p-4 text-[0.8125rem] leading-5 text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
            <Lock className="mt-0.5 h-4 w-4 shrink-0 text-faint" />
            <p>
              Your sign-in is set in the server's environment file. To change the password, edit{" "}
              <code className="font-mono text-foreground">SUPER_ADMIN_PASSWORD</code> in <code className="font-mono text-foreground">backend/.env</code>{" "}
              (or the production server's environment) and restart the app.
            </p>
          </div>
        </CardBody>
      ) : (
      <CardBody className="space-y-3">
        <div><Label htmlFor="cp">Current password</Label><Input id="cp" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></div>
        <div><Label htmlFor="np">New password</Label><Input id="np" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /></div>
        <div className="flex justify-end"><Button disabled={!cur || !next} loading={change.isPending} onClick={() => change.mutate()}>Change password</Button></div>
      </CardBody>
      )}
    </Card>
  );
}

interface Platform {
  companies: { total: number; active: number };
  per_company: Company[];
  cvs_evaluated: number;
  cvs_evaluated_by_source: { upload: number; email: number };
  cvs_evaluated_last_30_days: number;
  documents: { received: number; duplicates: number; failed: number; pending: number; not_cv: number };
  candidates: { active: number; archived: number };
  jobs: { open: number; total: number; archived: number };
  scores: { computed: number; strong: number };
  accounts: Record<Role, { active: number; inactive: number }>;
  gmail: { connected: boolean; mailboxes: number; connected_mailboxes: number; last_success_at: string | null };
  ai_configured: boolean;
  embedding_model: string;
}

/** Super admin: totals across every company (numbers only), accounts per role, each company's totals and the
 *  platform's integrations. */
function PlatformOverview() {
  const q = useQuery({ queryKey: ["platform"], queryFn: () => api.get<Platform>("/platform"), refetchInterval: 30000 });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Skeleton className="h-80" />;
  const p = q.data;
  const total = Math.max(1, p.cvs_evaluated);
  const fig = (label: string, value: number, note?: React.ReactNode, i = 0) => (
    <div className="rise min-w-0 rounded-2xl bg-card px-4 py-3.5 shadow-card" style={{ ["--i" as string]: i }}>
      <p className="text-[0.78125rem] text-faint">{label}</p>
      <p className="mt-1 text-2xl font-medium tracking-[-0.02em]"><CountUp value={value} delay={i * 50} /></p>
      {note && <p className="mt-0.5 text-xs text-faint [overflow-wrap:anywhere]">{note}</p>}
    </div>
  );
  const ROLES: { key: Role; note?: string }[] = [
    { key: "super_admin", note: "platform" }, { key: "developer" }, { key: "recruiter" }, { key: "employee", note: "read-only" },
  ];
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <div className="kpi-card kpi-lead rise min-h-0" style={{ ["--i" as string]: 0 }}>
          <p className="text-[0.8125rem] text-white/75">CVs evaluated since the start, all companies</p>
          <p className="mt-2 text-[2.75rem] font-medium leading-[3rem] tracking-[-0.035em]"><CountUp value={p.cvs_evaluated} /></p>
          <p className="mt-1 text-[0.78125rem] text-white/70"><span className="font-medium text-white">{p.cvs_evaluated_last_30_days.toLocaleString()}</span> in the last 30 days</p>
          <div className="mt-4 flex h-2 gap-0.5 overflow-hidden rounded-full bg-white/10">
            <span className="anim-grow-x h-full bg-white/85" style={{ width: `${(p.cvs_evaluated_by_source.upload / total) * 100}%` }} />
            <span className="anim-grow-x h-full bg-[color-mix(in_oklab,var(--acc)_45%,white)]" style={{ width: `${(p.cvs_evaluated_by_source.email / total) * 100}%`, ["--i" as string]: 1 }} />
          </div>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-white/75">
            <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-white/85" />Uploaded {p.cvs_evaluated_by_source.upload.toLocaleString()}</span>
            <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-[color-mix(in_oklab,var(--acc)_45%,white)]" />From Gmail inboxes {p.cvs_evaluated_by_source.email.toLocaleString()}</span>
          </div>
        </div>
        <Card className="rise" style={{ ["--i" as string]: 1 }}>
          <CardHeader title="Accounts" description="Created and managed in Settings → Users" />
          <ul className="px-2 pb-2">
            {ROLES.map(({ key, note }) => (
              <li key={key} className="flex items-center justify-between gap-3 rounded-[10px] px-3 py-2">
                <span className="text-sm">{ROLE_LABEL[key]}{note && <span className="text-faint"> · {note}</span>}</span>
                <span className="tabular text-sm">
                  <span className="font-medium">{p.accounts[key].active}</span>
                  {p.accounts[key].inactive > 0 && <span className="text-xs text-faint"> + {p.accounts[key].inactive} deactivated</span>}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        {fig("Companies", p.companies.total, p.companies.active === p.companies.total ? "all switched on" : `${p.companies.total - p.companies.active} switched off`, 2)}
        {fig("CVs received", p.documents.received, `${p.documents.duplicates} duplicates`, 3)}
        {fig("Still processing", p.documents.pending, p.documents.failed ? `${p.documents.failed} failed` : "none failed", 4)}
        {fig("Active candidates", p.candidates.active, `${p.candidates.archived} archived`, 5)}
        {fig("Open jobs", p.jobs.open, `${p.jobs.total} jobs in total`, 6)}
        {fig("Scores computed", p.scores.computed, `${p.scores.strong} strong matches`, 7)}
      </div>
      <Card className="rise" style={{ ["--i" as string]: 8 }} data-list>
        <CardHeader title="Companies" description="Totals only: the records themselves stay with each company"
          action={<Link to="/companies" className="inline-flex items-center gap-1 text-[0.8125rem] font-medium text-primary hover:underline">Manage companies <ArrowRight className="h-3.5 w-3.5" /></Link>} />
        {!p.per_company.length ? (
          <CardBody className="text-sm text-muted-foreground">No companies yet</CardBody>
        ) : (
          <Table>
            <thead><tr><Th>Company</Th><Th className="text-right">CVs received</Th><Th className="text-right">Evaluated</Th><Th className="text-right">Candidates</Th><Th className="text-right">Open jobs</Th><Th className="text-right">Accounts</Th><Th>Inboxes</Th></tr></thead>
            <tbody>
              {p.per_company.map((c) => {
                const accounts = Object.values(c.counts.users).reduce((n, r) => n + r.active, 0);
                const m = c.counts.mailboxes;
                return (
                  <tr key={c.id}>
                    <Td>
                      <span className="inline-flex min-w-0 items-center gap-2">
                        <Building2 className="h-3.5 w-3.5 shrink-0 text-faint" />
                        <span className="font-medium [overflow-wrap:anywhere]">{c.name}</span>
                        {!c.is_active && <Badge tone="warning">Switched off</Badge>}
                      </span>
                    </Td>
                    <Td className="tabular text-right">{c.counts.documents.received.toLocaleString()}</Td>
                    <Td className="tabular text-right">{c.counts.documents.evaluated.toLocaleString()}</Td>
                    <Td className="tabular text-right">{c.counts.candidates.active.toLocaleString()}</Td>
                    <Td className="tabular text-right">{c.counts.jobs.open.toLocaleString()}</Td>
                    <Td className="tabular text-right">{accounts}</Td>
                    <Td className="text-xs text-muted-foreground">{m.total ? `${m.connected} of ${m.total} connected` : "None"}</Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Card>
      <Card className="rise" style={{ ["--i" as string]: 9 }}>
        <CardHeader title="Integrations" />
        <ul className="px-2 pb-2 text-sm">
          <li className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] px-3 py-2.5">
            <span className="inline-flex items-center gap-2"><Mail className="h-4 w-4 text-faint" /> Gmail inboxes</span>
            <span className={cn("inline-flex items-center gap-1.5 text-[0.8125rem]", p.gmail.connected ? "text-foreground" : "text-faint")}>
              <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", p.gmail.connected ? "bg-success" : "bg-faint")} />
              {p.gmail.mailboxes
                ? `${p.gmail.connected_mailboxes} of ${p.gmail.mailboxes} connected${p.gmail.last_success_at ? ` · last import check ${relativeTime(p.gmail.last_success_at)}` : ""}`
                : "None connected"}
            </span>
          </li>
          <li className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] px-3 py-2.5">
            <span className="inline-flex items-center gap-2"><ShieldCheck className="h-4 w-4 text-faint" /> AI provider</span>
            <span className={cn("inline-flex items-center gap-1.5 text-[0.8125rem]", p.ai_configured ? "text-foreground" : "text-warning")}>
              <span className={cn("h-1.5 w-1.5 rounded-full", p.ai_configured ? "bg-success" : "bg-warning")} />
              {p.ai_configured ? `Configured · ${p.embedding_model}` : "No API key (Settings → AI & processing)"}
            </span>
          </li>
        </ul>
      </Card>
    </div>
  );
}

interface AIStatus {
  ai_configured: boolean;
  extraction_model: string | null;
  ocr_mode: string | null;
  embedding_model: string;
  worker_threads: number | null;
  ai_max_concurrency: number | null;
  queue: { queued: number; running: number; completed: number; failed: number };
  documents: { evaluated: number; failed: number; pending: number; evaluated_last_30_days: number };
}

/** Developer: AI & processing as their company sees it. The key and the limits are the platform's (super admin);
 *  the developer sees whether AI works and can re-process their own company's CVs and jobs. */
function CompanyAI() {
  const qc = useQueryClient();
  const { user } = useAuth();
  const [confirm, setConfirm] = useState(false);
  const q = useQuery({ queryKey: ["ai-status"], queryFn: () => api.get<AIStatus>("/ai/status"), refetchInterval: 15000 });
  const reembed = useMutation({
    mutationFn: () => api.post<{ queued: number }>("/ai/reembed"),
    onSuccess: (r) => {
      setConfirm(false);
      toast.success(r.queued ? `${r.queued.toLocaleString()} CVs queued for re-processing` : "Nothing to re-process yet");
      qc.invalidateQueries({ queryKey: ["ai-status"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not queue re-processing"),
  });
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <Skeleton className="h-80" />;
  const a = q.data;
  const ocr = OCR_OPTIONS.find((o) => o.value === a.ocr_mode)?.label ?? a.ocr_mode ?? "Default";
  const row = (label: string, value: React.ReactNode) => (
    <li className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] px-3 py-2.5">
      <span className="text-muted-foreground">{label}</span><span className="text-[0.8125rem] [overflow-wrap:anywhere]">{value}</span>
    </li>
  );
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader title="AI status"
          description="The AI key, models and limits are set by the super admin for every company. The key is never shown to companies" />
        <ul className="px-2 pb-2 text-sm">
          {row("AI provider", (
            <span className={cn("inline-flex items-center gap-1.5", a.ai_configured ? "text-foreground" : "text-warning")}>
              <span className={cn("h-1.5 w-1.5 rounded-full", a.ai_configured ? "bg-success" : "bg-warning")} />
              {a.ai_configured ? "Working" : "Not set up yet: ask the super admin to add the AI key"}
            </span>
          ))}
          {row("Reading CVs", a.extraction_model ?? "Default")}
          {row("Scanned CVs (OCR)", ocr)}
          {row("Search and matching", a.embedding_model)}
          {a.worker_threads != null && row("CVs processed at once", `${a.worker_threads} workers · ${a.ai_max_concurrency ?? "?"} AI calls at a time`)}
        </ul>
      </Card>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {[
          ["CVs evaluated", a.documents.evaluated, `${a.documents.evaluated_last_30_days.toLocaleString()} in the last 30 days`],
          ["Still processing", a.documents.pending, `${a.queue.queued} queued · ${a.queue.running} running`],
          ["Failed", a.documents.failed, "retry them in the Processing center"],
          ["Tasks done", a.queue.completed, a.queue.failed ? `${a.queue.failed} tasks failed` : "none failed"],
        ].map(([label, value, note], i) => (
          <div key={label as string} className="rise min-w-0 rounded-2xl bg-card px-4 py-3.5 shadow-card" style={{ ["--i" as string]: i }}>
            <p className="text-[0.78125rem] text-faint">{label}</p>
            <p className="mt-1 text-2xl font-medium tracking-[-0.02em]"><CountUp value={value as number} delay={i * 50} /></p>
            <p className="mt-0.5 text-xs text-faint">{note}</p>
          </div>
        ))}
      </div>
      <Card>
        <CardHeader title="Re-process search data"
          description={`Rebuilds the search and matching data of ${user?.company?.name ?? "your company"}'s CVs and open jobs. Useful after the super admin changes the search model; scores are refreshed afterwards`}
          action={<Button variant="outline" size="sm" disabled={!a.ai_configured} onClick={() => setConfirm(true)}><RefreshCw className="h-3.5 w-3.5" /> Re-process</Button>} />
      </Card>
      <Dialog open={confirm} onClose={() => setConfirm(false)} title="Re-process every CV?"
        description="Each CV and open job is queued again; this uses AI credits and can take a while for large companies"
        footer={<>
          <Button variant="outline" onClick={() => setConfirm(false)}>Cancel</Button>
          <Button loading={reembed.isPending} onClick={() => reembed.mutate()}>Queue re-processing</Button>
        </>}>
        <p className="text-sm leading-relaxed text-muted-foreground">
          Candidates stay searchable while this runs. Only your company's CVs are touched.
        </p>
      </Dialog>
    </div>
  );
}

/** Whole-number input that shows the allowed range and flags values outside it. */
function NumberField({ id, label, hint, min, max, value, onChange, note }: {
  id: string; label: string; hint?: string; min: number; max: number; value: number; onChange: (v: number) => void; note?: string;
}) {
  const invalid = !Number.isInteger(value) || value < min || value > max;
  return (
    <div>
      <Label htmlFor={id} hint={hint}>{label}</Label>
      <Input id={id} type="number" inputMode="numeric" min={min} max={max} step={1} value={Number.isNaN(value) ? "" : value}
        aria-invalid={invalid} className={cn("w-32", invalid && "border-destructive focus:border-destructive")}
        onChange={(e) => onChange(e.target.value === "" ? Number.NaN : Number(e.target.value))} />
      {invalid ? <p className="mt-1.5 text-xs text-destructive">Enter a whole number from {min} to {max}</p>
        : note && <p className="mt-1.5 text-xs text-faint">{note}</p>}
    </div>
  );
}
