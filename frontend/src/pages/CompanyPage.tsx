import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, ArrowLeft, ArrowRight, Building2, Eye, Globe, History, Lock, Mail, MapPin, Pencil, Phone, Plus, Power, Trash2 } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { ROLE_LABEL, useAuth } from "@/lib/auth";
import { companyKey, companyParam, inboxHealth, intakeSegments, percentLabel, type IntakeKey } from "@/lib/companies";
import { plural } from "@/lib/fetchOlder";
import type { Company, CompanyRole } from "@/lib/types";
import { cn, formatDate, relativeTime } from "@/lib/utils";
import { Button, Card, CardHeader, CountUp, Dialog, Dot, EmptyState, ErrorState, Input, Label, Skeleton } from "@/components/ui";
import {
  CompanyBasics, CompanyLogo, FormSection, LogoField, ProfileFields, emptyProfile, profileBody, profileOf, profileProblem,
  type LogoChoice, type ProfileForm,
} from "@/components/CompanyForm";
import { AddAccount } from "@/components/AddAccount";

const ROLES: CompanyRole[] = ["developer", "recruiter", "employee"];
const ROLE_NOTE: Record<CompanyRole, string> = {
  developer: "Runs the company: people, inboxes, audit log",
  recruiter: "Day-to-day hiring work",
  employee: "Reads, changes nothing",
};
const activeUsers = (c: Company) => ROLES.reduce((n, r) => n + c.counts.users[r].active, 0);
const allUsers = (c: Company) => ROLES.reduce((n, r) => n + c.counts.users[r].active + c.counts.users[r].inactive, 0);
const fail = (e: unknown) => toast.error(e instanceof Error ? e.message : "Request failed");
const n = (v: number) => v.toLocaleString();

/** Text links inside cards ("Manage", "Edit"). */
const cardLink = "inline-flex items-center gap-1 rounded-md text-[0.8125rem] font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** The colour of each part of the intake bar: what matters (evaluated) carries the accent, the rest stays neutral. */
const SEGMENT: Record<IntakeKey, string> = {
  evaluated: "bg-primary",
  duplicates: "bg-faint/45",
  processing: "bg-faint",
  failed: "bg-destructive",
};

/** Super admin: one company, its totals (never its records), accounts, inboxes, profile and life cycle. */
export default function CompanyPage() {
  const { id } = useParams();
  const companyId = companyParam(id ?? null);
  const qc = useQueryClient();
  const navigate = useNavigate();
  const q = useQuery({
    queryKey: companyKey(companyId ?? 0),
    queryFn: () => api.get<Company>(`/companies/${companyId}`),
    enabled: companyId !== null,
    // Opening a company from the list shows its row at once while the fresh totals load.
    initialData: () => qc.getQueryData<{ items: Company[] }>(["companies"])?.items.find((c) => c.id === companyId),
    initialDataUpdatedAt: () => qc.getQueryState(["companies"])?.dataUpdatedAt,
  });

  if (companyId === null || (q.error instanceof ApiError && q.error.status === 404)) {
    return (
      <>
        <BackLink />
        <Card className="mt-2">
          <EmptyState icon={<Building2 className="h-5 w-5" />} title="Company not found"
            description="It may have been deleted, or the address is wrong"
            action={<Button variant="outline" onClick={() => navigate("/companies")}>All companies</Button>} />
        </Card>
      </>
    );
  }
  if (q.isError && !q.data) return <><BackLink /><ErrorState error={q.error} onRetry={() => q.refetch()} /></>;
  if (!q.data) return <><BackLink /><PageSkeleton /></>;
  return <CompanyView company={q.data} />;
}

function BackLink() {
  return (
    <Link to="/companies" className="group mb-3 inline-flex items-center gap-1 rounded-md text-[0.8125rem] text-faint transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <ArrowLeft className="h-3.5 w-3.5 transition-transform group-hover:-translate-x-0.5" /> Companies
    </Link>
  );
}

function PageSkeleton() {
  return (
    <div className="space-y-6" aria-busy="true" aria-label="Loading the company">
      <div className="flex items-center gap-4">
        <Skeleton className="h-14 w-14 rounded-xl" />
        <div className="space-y-2"><Skeleton className="h-7 w-56" /><Skeleton className="h-4 w-72" /></div>
      </div>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,22rem)] xl:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
        <div className="space-y-4"><Skeleton className="h-64" /><Skeleton className="h-32" /></div>
        <div className="space-y-4"><Skeleton className="h-56" /><Skeleton className="h-48" /></div>
      </div>
    </div>
  );
}

function CompanyView({ company }: { company: Company }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [editing, setEditing] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [viewing, setViewing] = useState(false);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["companies"] });
    qc.invalidateQueries({ queryKey: ["platform"] });
    qc.invalidateQueries({ queryKey: ["users"] });
  };
  const toggle = useMutation({
    mutationFn: (is_active: boolean) => api.patch<Company>(`/companies/${company.id}`, { is_active }),
    onSuccess: (saved, is_active) => {
      qc.setQueryData(companyKey(saved.id), saved);
      refresh();
      setSwitching(false);
      toast.success(is_active ? `${saved.name} switched on` : `${saved.name} switched off`);
    },
    onError: fail,
  });

  const meta = [`${company.country} · ${company.currency}`, `Added ${formatDate(company.created_at)}`];
  return (
    <>
      <BackLink />

      <header className="rise mb-6 flex flex-wrap items-center justify-between gap-x-6 gap-y-4">
        <div className="flex min-w-0 flex-[1_1_20rem] items-center gap-4">
          <CompanyLogo url={company.logo_url} name={company.name} className="h-14 w-14 rounded-xl" />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <h1 className="text-[1.75rem] font-medium leading-9 tracking-[-0.02em] [overflow-wrap:anywhere]">{company.name}</h1>
              <StatusTag active={company.is_active} />
            </div>
            <p className="mt-1 text-sm text-muted-foreground [overflow-wrap:anywhere]">
              {company.tagline ? <>{company.tagline}<span className="px-2 text-faint" aria-hidden>·</span></> : null}
              <span className="text-faint">{meta.join("  ·  ")}</span>
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 max-sm:w-full">
          <Button onClick={() => setViewing(true)} aria-haspopup="dialog"><Eye /> View company</Button>
          <Button variant="outline" onClick={() => setEditing(true)}><Pencil /> Edit company</Button>
          {company.is_active
            ? <Button variant="outline" onClick={() => setSwitching(true)}><Power /> Switch off</Button>
            : <Button loading={toggle.isPending} onClick={() => toggle.mutate(true)}><Power /> Switch on</Button>}
        </div>
      </header>

      {!company.is_active && (
        <p role="status" className="rise mb-4 flex items-start gap-2.5 rounded-xl bg-warning-soft px-4 py-3 text-[0.8125rem] leading-5 text-warning" style={{ ["--i" as string]: 1 }}>
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>Switched off. Its people can't sign in, its inboxes don't import CVs and no rejection e-mails go out. Nothing has been deleted</span>
        </p>
      )}

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,22rem)] xl:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
        <div className="min-w-0 space-y-4">
          <IntakeCard company={company} />
          <WorkCard company={company} />
          <ProfileCard company={company} onEdit={() => setEditing(true)} />
        </div>
        <div className="min-w-0 space-y-4">
          <AccountsCard company={company} />
          <InboxesCard company={company} />
          <DeleteCard company={company} onDelete={() => setDeleting(true)} />
        </div>
      </div>

      <p className="mt-6 text-xs text-faint">
        Totals only. The CVs, candidates and jobs behind these numbers stay with {company.name}; to see them, view the company read-only
      </p>

      <StartView company={company} open={viewing} onClose={() => setViewing(false)} />

      <EditCompany company={editing ? company : null} onClose={() => setEditing(false)} />

      <Dialog open={switching} onClose={() => setSwitching(false)} title={`Switch off ${company.name}?`}
        description="You can switch it back on at any time, and everything will be as it was"
        footer={<>
          <Button variant="outline" onClick={() => setSwitching(false)}>Cancel</Button>
          <Button variant="destructive" loading={toggle.isPending} onClick={() => toggle.mutate(false)}>Switch off</Button>
        </>}>
        <ul className="list-disc space-y-1.5 pl-5 text-sm leading-relaxed text-muted-foreground">
          <li>Its {plural(activeUsers(company), "account")} {activeUsers(company) === 1 ? "is" : "are"} signed out and can't sign in.</li>
          <li>Its Gmail inboxes stop importing CVs and no rejection e-mails go out.</li>
          <li>Nothing is deleted.</li>
        </ul>
      </Dialog>

      <DeleteCompany company={deleting ? company : null} onClose={() => setDeleting(false)}
        onDeleted={() => navigate("/companies", { replace: true })} />
    </>
  );
}

function StatusTag({ active }: { active: boolean }) {
  return (
    <span className="inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-md bg-sunken px-2 text-xs text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
      <Dot tone={active ? "success" : "warning"} /> {active ? "Active" : "Switched off"}
    </span>
  );
}

/* ---------------------------------------------------------------- CV intake: the one chart on the page */
function IntakeCard({ company }: { company: Company }) {
  const d = company.counts.documents;
  const segments = intakeSegments(d);
  const shown = segments.filter((s) => s.value > 0);
  const summary = shown.length
    ? shown.map((s) => `${s.label} ${n(s.value)} (${percentLabel(s.share)})`).join(", ")
    : "No CVs received yet";
  return (
    <Card className="rise" style={{ ["--i" as string]: 1 }}>
      <CardHeader title="CV intake" description="Every CV the company received, by what happened to it" />
      <div className="px-5 pb-5">
        <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
          <div>
            <p className="text-[2.5rem] font-medium leading-[2.75rem] tracking-[-0.02em]"><CountUp value={d.received} /></p>
            <p className="mt-1 text-[0.8125rem] text-muted-foreground">CVs received</p>
          </div>
          <p className="text-[0.8125rem] text-muted-foreground">
            <span className="tabular font-medium text-foreground">{n(d.evaluated_last_30_days)}</span> evaluated in the last 30 days
          </p>
        </div>

        <div role="img" aria-label={summary} className="mt-5 flex h-2.5 gap-0.5 overflow-hidden rounded-full bg-muted">
          {shown.map((s) => (
            <span key={s.key} className={cn("h-full min-w-1 first:rounded-l-full last:rounded-r-full", SEGMENT[s.key])}
              style={{ flexGrow: s.value, flexBasis: 0 }} />
          ))}
        </div>

        <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
          {segments.map((s) => (
            <div key={s.key} className="min-w-0">
              <dt className="flex items-center gap-2 text-[0.8125rem] text-muted-foreground">
                <span aria-hidden className={cn("h-2 w-2 shrink-0 rounded-full", SEGMENT[s.key])} />{s.label}
              </dt>
              <dd className="mt-1 flex items-baseline gap-2 pl-4">
                <span className={cn("tabular text-lg font-medium leading-6", s.key === "failed" && s.value > 0 && "text-destructive")}>{n(s.value)}</span>
                <span className="tabular text-xs text-faint">{percentLabel(s.share)}</span>
              </dd>
            </div>
          ))}
        </dl>

        <div className="mt-5 grid gap-x-6 gap-y-2 border-t border-border pt-4 text-[0.8125rem] sm:grid-cols-2">
          <p className="flex items-baseline justify-between gap-3">
            <span className="text-muted-foreground">Evaluated from Gmail</span>
            <span className="tabular font-medium">{n(d.evaluated_email)}</span>
          </p>
          <p className="flex items-baseline justify-between gap-3">
            <span className="text-muted-foreground">Evaluated from uploads</span>
            <span className="tabular font-medium">{n(d.evaluated_upload)}</span>
          </p>
          <p className="flex items-baseline justify-between gap-3 sm:col-span-2">
            <span className="text-muted-foreground">E-mail attachments turned away as not CVs</span>
            <span className="tabular font-medium">{n(d.not_cv)}</span>
          </p>
        </div>
      </div>
    </Card>
  );
}

/* ---------------------------------------------------------------- candidates, jobs and scores */
function WorkCard({ company }: { company: Company }) {
  const c = company.counts;
  const cells: { label: string; value: number; note: string }[] = [
    { label: "Active candidates", value: c.candidates.active, note: `${n(c.candidates.archived)} archived` },
    { label: "Open jobs", value: c.jobs.open, note: `${n(c.jobs.total)} in total` },
    { label: "Scores computed", value: c.scores.computed, note: `${n(c.scores.strong)} strong ${c.scores.strong === 1 ? "match" : "matches"}` },
  ];
  return (
    <Card className="rise grid divide-y divide-border sm:grid-cols-3 sm:divide-x sm:divide-y-0" style={{ ["--i" as string]: 2 }}>
      {cells.map((x) => (
        <div key={x.label} className="min-w-0 px-5 py-4">
          <p className="text-[0.8125rem] text-muted-foreground">{x.label}</p>
          <p className="tabular mt-2 text-2xl font-medium leading-8 tracking-[-0.02em]">{n(x.value)}</p>
          <p className="mt-0.5 text-xs text-faint">{x.note}</p>
        </div>
      ))}
    </Card>
  );
}

/* ---------------------------------------------------------------- read-only view */
/** Confirm, then open the company read-only: the app becomes its employee's view, with a strip to leave it. */
function StartView({ company, open, onClose }: { company: Company; open: boolean; onClose: () => void }) {
  const { startView } = useAuth();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (open) { setError(null); setPending(false); } }, [open]);
  const start = async () => {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      await startView(company.id); // the app reloads on the company's dashboard: stay busy until it does
    } catch (e) {
      setPending(false);
      setError(e instanceof Error ? e.message : "The company could not be opened");
    }
  };
  const points: [ReactNode, string][] = [
    [<Eye className="h-4 w-4" />, "Its dashboard, candidates, jobs, scores and pipeline, as its employees see them"],
    [<Lock className="h-4 w-4" />, "Read-only: nothing can be changed, sent or exported, and its settings stay hidden"],
    [<History className="h-4 w-4" />, `Starting and leaving the view are recorded in ${company.name}'s audit log and the platform's, and so is each candidate profile you open`],
  ];
  return (
    <Dialog open={open} onClose={onClose} title={`View ${company.name} read-only?`}
      description="You see the company's records as its people do, until you exit the view or sign out"
      footer={<>
        {error && <p role="alert" className="mr-auto flex max-w-xs items-start gap-2 self-center text-[0.8125rem] text-destructive">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{error}</p>}
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button loading={pending} onClick={start} autoFocus><Eye /> View company</Button>
      </>}>
      <ul className="space-y-3">
        {points.map(([icon, text]) => (
          <li key={text} className="flex items-start gap-3 text-sm leading-5">
            <span aria-hidden className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-sunken text-muted-foreground">{icon}</span>
            <span className="pt-1">{text}</span>
          </li>
        ))}
      </ul>
      {!company.is_active && (
        <p className="mt-4 flex items-start gap-2 rounded-lg bg-warning-soft px-3 py-2 text-xs leading-[1.125rem] text-warning">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          {company.name} is switched off: its people can't sign in, but you can still view it
        </p>
      )}
    </Dialog>
  );
}

/* ---------------------------------------------------------------- accounts */
function AccountsCard({ company }: { company: Company }) {
  const c = company.counts;
  const active = activeUsers(company);
  const [adding, setAdding] = useState<CompanyRole | null>(null);
  const noDeveloper = c.users.developer.active === 0;
  return (
    <Card className="rise" style={{ ["--i" as string]: 1 }}>
      <CardHeader title="Accounts" description={`${plural(active, "active account")}`}
        action={<Link to={`/settings?tab=users&users-company=${company.id}`} className={cardLink}>Manage <ArrowRight className="h-3.5 w-3.5" /></Link>} />
      <ul className="border-t border-border">
        {ROLES.map((r) => (
          <li key={r} className="flex items-center justify-between gap-4 border-b border-border px-5 py-3 last:border-b-0">
            <div className="min-w-0">
              <p className="text-sm">{ROLE_LABEL[r]}</p>
              <p className="text-xs text-faint">{ROLE_NOTE[r]}</p>
            </div>
            <div className="shrink-0 text-right">
              <p className="tabular text-sm font-medium">{n(c.users[r].active)}</p>
              {c.users[r].inactive > 0 && <p className="tabular text-xs text-faint">{n(c.users[r].inactive)} deactivated</p>}
            </div>
          </li>
        ))}
      </ul>
      {noDeveloper && (
        <div className="mx-4 mb-4 flex items-start gap-2 rounded-lg bg-warning-soft px-3 py-2 text-xs leading-[1.125rem] text-warning">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <p className="min-w-0 flex-1">
            No developer yet. Add one so the company can run its own inboxes and people.{" "}
            <button type="button" onClick={() => setAdding("developer")}
              className="rounded font-medium underline underline-offset-2 hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              Add developer
            </button>
          </p>
        </div>
      )}
      <button type="button" onClick={() => setAdding(noDeveloper ? "developer" : "recruiter")}
        className="flex w-full items-center gap-2 rounded-b-[inherit] border-t border-border px-5 py-3 text-left text-[0.8125rem] font-medium text-primary transition-colors hover:bg-sunken focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
        <Plus className="h-4 w-4" /> Add account
      </button>
      <AddAccount open={adding !== null} onClose={() => setAdding(null)} company={company} role={adding ?? "recruiter"} />
    </Card>
  );
}

/* ---------------------------------------------------------------- Gmail inboxes */
function InboxesCard({ company }: { company: Company }) {
  const m = company.counts.mailboxes;
  const health = inboxHealth(m);
  const rows: [string, ReactNode][] = [
    ["Connected", <><span className="font-medium">{n(m.connected)}</span> <span className="text-faint">of {n(m.total)}</span></>],
    ["E-mails checked", <span className="font-medium">{n(m.emails_checked)}</span>],
    ["Last import check", m.last_success_at
      ? <time dateTime={m.last_success_at} title={formatDate(m.last_success_at, true)}>{relativeTime(m.last_success_at)}</time>
      : <span className="text-faint">Never</span>],
  ];
  return (
    <Card className="rise" style={{ ["--i" as string]: 2 }}>
      <CardHeader title="Gmail inboxes"
        description={<span className="inline-flex items-center gap-1.5"><Dot tone={health.tone} />{health.label}</span>}
        action={<Link to={`/settings?tab=gmail&company=${company.id}`} className={cardLink}>Manage <ArrowRight className="h-3.5 w-3.5" /></Link>} />
      <dl className="border-t border-border">
        {rows.map(([k, v]) => (
          <div key={k} className="flex items-center justify-between gap-4 border-b border-border px-5 py-3 text-sm last:border-b-0">
            <dt className="text-muted-foreground">{k}</dt>
            <dd className="tabular text-right">{v}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

/* ---------------------------------------------------------------- profile */
/** The profile as it reads: only what has been filled in. */
function ProfileCard({ company, onEdit }: { company: Company; onEdit: () => void }) {
  const link = "inline-flex min-w-0 items-center gap-1.5 text-primary hover:underline [overflow-wrap:anywhere]";
  const rows: [string, ReactNode][] = [["Region", `${company.country} · ${company.currency}`]];
  if (company.legal_name) rows.push(["Legal name", company.legal_name]);
  if (company.website) rows.push(["Website", <a href={company.website} target="_blank" rel="noopener noreferrer nofollow" className={link}>
    <Globe className="h-3.5 w-3.5 shrink-0" />{company.website.replace(/^https?:\/\//, "")}</a>]);
  if (company.support_email) rows.push(["Support e-mail", <a href={`mailto:${company.support_email}`} className={link}>
    <Mail className="h-3.5 w-3.5 shrink-0" />{company.support_email}</a>]);
  if (company.support_phone) rows.push(["Support phone", <a href={`tel:${company.support_phone.replace(/[^\d+]/g, "")}`} className={link}>
    <Phone className="h-3.5 w-3.5 shrink-0" />{company.support_phone}</a>]);
  if (company.office_address) rows.push(["Office address", <span className="inline-flex items-start gap-1.5">
    <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0 text-faint" /><span className="whitespace-pre-line">{company.office_address}</span></span>]);
  if (company.vat_number) rows.push(["VAT / TRN", <span className="font-mono text-[0.8125rem]">{company.vat_number}</span>]);
  if (company.brand_color) rows.push(["Brand colour", <span className="inline-flex items-center gap-2">
    <span className="h-4 w-4 rounded shadow-[inset_0_0_0_1px_var(--border)]" style={{ background: company.brand_color }} />
    <span className="font-mono text-[0.8125rem]">{company.brand_color}</span></span>]);
  if (company.tagline) rows.push(["Tagline", company.tagline]);
  const optional = [company.logo_url, company.legal_name, company.website, company.support_email, company.support_phone,
    company.office_address, company.vat_number, company.brand_color, company.tagline];
  const missing = optional.filter((v) => !v).length;
  return (
    <Card className="rise" style={{ ["--i" as string]: 3 }}>
      <CardHeader title="Company profile"
        description={missing === 0 ? "Complete" : missing === optional.length ? "Only the region so far" : `${missing} of ${optional.length} optional details missing`}
        action={<button type="button" onClick={onEdit} className={cardLink}><Pencil className="h-3.5 w-3.5" /> Edit</button>} />
      <dl className="grid border-t border-border sm:grid-cols-2">
        {rows.map(([k, v], i) => (
          <div key={k} className={cn("flex min-w-0 flex-col gap-1 border-border px-5 py-3 text-sm",
            i > 0 && "border-t", i === 1 && "sm:border-t-0", i % 2 === 1 && "sm:border-l")}>
            <dt className="text-xs text-faint">{k}</dt>
            <dd className="min-w-0 [overflow-wrap:anywhere]">{v}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

/* ---------------------------------------------------------------- delete */
function DeleteCard({ company, onDelete }: { company: Company; onDelete: () => void }) {
  return (
    <Card className="rise" style={{ ["--i" as string]: 3 }}>
      <CardHeader title="Delete company"
        description={company.is_active
          ? "Erases everything it holds and can't be undone. To keep the data, switch it off instead"
          : "Erases everything it holds and can't be undone. Switched off, it already keeps its data out of use"} />
      <div className="px-5 pb-5">
        <Button variant="outline" className="text-destructive hover:bg-destructive-soft" onClick={onDelete}><Trash2 /> Delete {company.name}</Button>
      </div>
    </Card>
  );
}

const FORM_ID = "company-edit-form";

/** Everything about the company itself: name, region, profile and logo. */
function EditCompany({ company, onClose }: { company: Company | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<ProfileForm>(emptyProfile);
  const [logo, setLogo] = useState<LogoChoice>({ mode: "keep" });
  const [error, setError] = useState<string | null>(null);
  const openId = company?.id;
  useEffect(() => {
    if (!company) return;
    setForm(profileOf(company));
    setLogo({ mode: "keep" });
    setError(null);
    // Only when the dialog opens: a refetch while it is open must not throw away what was typed.
  }, [openId]);
  const set = (patch: Partial<ProfileForm>) => { setForm((f) => ({ ...f, ...patch })); setError(null); };
  const save = useMutation({
    mutationFn: () => api.patch<Company>(`/companies/${company!.id}`, {
      ...profileBody(form),
      ...(logo.mode === "set" ? { logo: logo.dataUrl } : logo.mode === "remove" ? { logo: null } : {}),
    }),
    onSuccess: (c) => {
      toast.success(`${c.name} saved`);
      qc.setQueryData(companyKey(c.id), c);
      qc.invalidateQueries({ queryKey: ["companies"] });
      qc.invalidateQueries({ queryKey: ["platform"] });
      qc.invalidateQueries({ queryKey: ["users"] });
      onClose();
    },
    onError: (e) => setError(e instanceof Error ? e.message : "The changes could not be saved"),
  });
  if (!company) return null;
  const before = profileBody(profileOf(company));
  const now = profileBody(form);
  const dirty = logo.mode !== "keep" || (Object.keys(now) as (keyof ProfileForm)[]).some((k) =>
    k === "name" ? now.name.split(/\s+/).join(" ") !== before.name : now[k] !== before[k]);
  const submit = () => {
    const problem = profileProblem(form);
    if (problem) return setError(problem);
    save.mutate();
  };
  return (
    <Dialog open onClose={onClose} medium title={`Edit ${company.name}`}
      description="The company's name, region and profile. Its people and records are not touched"
      footer={<>
        {error && <p role="alert" className="mr-auto flex max-w-md items-start gap-2 self-center text-[0.8125rem] text-destructive">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{error}</p>}
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button type="submit" form={FORM_ID} loading={save.isPending} disabled={!dirty}>Save changes</Button>
      </>}>
      <form id={FORM_ID} noValidate className="space-y-6" onSubmit={(e) => { e.preventDefault(); if (dirty) submit(); }}>
        <FormSection title="Company">
          <CompanyBasics form={form} set={set} />
        </FormSection>
        <FormSection title="Company profile" description="Optional. Empty a field to remove it">
          <LogoField value={logo} onChange={(v) => { setLogo(v); setError(null); }} current={company.logo_url} />
          <ProfileFields form={form} set={set} />
        </FormSection>
      </form>
    </Dialog>
  );
}

function DeleteCompany({ company, onClose, onDeleted }: { company: Company | null; onClose: () => void; onDeleted: () => void }) {
  const qc = useQueryClient();
  const [typed, setTyped] = useState("");
  useEffect(() => setTyped(""), [company?.id]);
  const del = useMutation({
    mutationFn: () => api.del<{ ok: boolean }>(`/companies/${company!.id}`, { confirm_name: typed }),
    onSuccess: () => {
      const { id, name } = company!;
      toast.success(`${name} deleted`);
      onDeleted();
      qc.removeQueries({ queryKey: companyKey(id) });
      qc.invalidateQueries({ queryKey: ["companies"] });
      qc.invalidateQueries({ queryKey: ["platform"] });
      qc.invalidateQueries({ queryKey: ["users"] });
    },
    onError: fail,
  });
  if (!company) return null;
  const c = company.counts;
  const matches = typed.split(/\s+/).filter(Boolean).join(" ").toLowerCase() === company.name.toLowerCase();
  return (
    <Dialog open onClose={onClose} title={`Delete ${company.name} for good?`}
      description="This can't be undone. To keep the data, switch the company off instead"
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button variant="destructive" loading={del.isPending} disabled={!matches} onClick={() => del.mutate()}>Delete company</Button>
      </>}>
      <div className="space-y-4 text-sm">
        <p className="flex items-start gap-2.5 rounded-lg bg-destructive-soft px-3.5 py-3 leading-relaxed text-destructive">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            Permanently erases {plural(c.candidates.active + c.candidates.archived, "candidate")},{" "}
            {plural(c.documents.received + c.documents.not_cv, "CV file")}, {plural(c.jobs.total + c.jobs.archived, "job")},{" "}
            {plural(c.mailboxes.total, "inbox", "inboxes")}, the company's audit log and its {plural(allUsers(company), "account")}.
          </span>
        </p>
        <form onSubmit={(e) => { e.preventDefault(); if (matches && !del.isPending) del.mutate(); }}>
          <Label htmlFor="dc">Type <strong className="font-medium text-foreground">{company.name}</strong> to confirm</Label>
          <Input id="dc" value={typed} autoComplete="off" autoFocus maxLength={200} onChange={(e) => setTyped(e.target.value)} />
        </form>
      </div>
    </Dialog>
  );
}
