import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, ArrowDownWideNarrow, Building2, ChevronRight, Eye, EyeOff, Plus } from "lucide-react";
import { api } from "@/lib/api";
import {
  COMPANY_SORTS, companyKey, companyParam, companySort, companyStatus, filterCompanies, inboxHealth, percentLabel, useCompanies,
  type CompanySort, type CompanyStatus,
} from "@/lib/companies";
import { plural } from "@/lib/fetchOlder";
import type { Company, CompanyRole } from "@/lib/types";
import { cn } from "@/lib/utils";
import { prefersReducedMotion } from "@/lib/motion";
import { Button, Card, CountUp, Dialog, Dot, EmptyState, ErrorState, Input, Label, PageHeader, Select, Skeleton, Tabs } from "@/components/ui";
import { FilterBar, NoMatches, SearchInput } from "@/components/ListControls";
import {
  CompanyBasics, CompanyLogo, FormSection, LogoField, ProfileFields, emailLooksValid, emptyProfile, passwordProblem, profileBody, profileProblem,
  type LogoChoice, type ProfileForm,
} from "@/components/CompanyForm";

const ROLES: CompanyRole[] = ["developer", "recruiter", "employee"];
const activeUsers = (c: Company) => ROLES.reduce((n, r) => n + c.counts.users[r].active, 0);
const n = (v: number) => v.toLocaleString();

/** Columns of the list on wide screens: company, CVs, candidates, open jobs, accounts, inboxes, chevron. */
const COLS = "md:grid-cols-[minmax(0,2.6fr)_minmax(0,1.4fr)_minmax(0,0.9fr)_minmax(0,0.8fr)_minmax(0,0.8fr)_minmax(0,1fr)_1rem]";

/** Super admin: the companies on the platform, how much each one holds (numbers only) and their life cycle. */
export default function CompaniesPage() {
  const q = useCompanies();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  // Older links opened a company with ?company=<id>; it now has its own page.
  const legacy = companyParam(params.get("company"));
  if (legacy !== null) return <Navigate to={`/companies/${legacy}`} replace />;

  // The address holds the search, status and order, so a view can be shared and survives Back.
  const search = params.get("q") ?? "";
  const status = companyStatus(params.get("status"));
  const sort = companySort(params.get("sort"));
  const setParam = (key: string, value: string, fallback: string) => setParams((p) => {
    const next = new URLSearchParams(p);
    if (value && value !== fallback) next.set(key, value); else next.delete(key);
    return next;
  }, { replace: true });
  const clear = () => setParams((p) => {
    const next = new URLSearchParams(p);
    next.delete("q"); next.delete("status");
    return next;
  }, { replace: true });

  // The totals cards act on the list below: bring it into view when one is clicked.
  const reveal = (focusSearch = false) => requestAnimationFrame(() => {
    const el = listRef.current;
    if (!el) return;
    el.scrollIntoView({ block: "nearest", behavior: prefersReducedMotion() ? "auto" : "smooth" });
    if (focusSearch) el.querySelector<HTMLInputElement>('input[type="search"]')?.focus({ preventScroll: true });
  });
  const sortBy = (next: CompanySort) => { setParam("sort", sort === next ? "name" : next, "name"); reveal(); };
  const showAll = () => {
    setParams((p) => {
      const next = new URLSearchParams(p);
      next.delete("q"); next.delete("status"); next.delete("sort");
      return next;
    }, { replace: true });
    reveal(true);
  };

  const items = q.data?.items ?? [];
  const shown = filterCompanies(items, { q: search, status, sort });
  const off = items.filter((c) => !c.is_active).length;
  const filtered = !!search || status !== "all";

  return (
    <>
      <PageHeader title="Companies"
        description="Each company's hiring data is sealed off from the others. Here you see how much each one holds; open a company to view its records read-only"
        actions={<Button onClick={() => setCreating(true)}><Plus /> Add company</Button>} />
      {q.isError ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !q.data ? <ListSkeleton /> : (
        <div className="space-y-4">
          <PlatformTotals items={items} sort={sort} onSort={sortBy} onShowAll={showAll} />

          <div ref={listRef} className="scroll-mt-20 scroll-mb-4">
          <Card data-list className="rise overflow-hidden" style={{ ["--i" as string]: 4 }}>
            {!items.length ? (
              <EmptyState icon={<Building2 className="h-5 w-5" />} title="No companies yet"
                description="Add a company together with its developer, who runs it from the inside"
                action={<Button onClick={() => setCreating(true)}><Plus /> Add company</Button>} />
            ) : (
              <>
                <FilterBar isFiltered={filtered} onClear={clear} className="border-b border-border">
                  <SearchInput value={search} onChange={(v) => setParam("q", v, "")} placeholder="Search companies" className="w-64" delay={150} />
                  <Tabs<CompanyStatus> value={status} onChange={(v) => setParam("status", v, "all")} className="max-sm:!basis-full" items={[
                    { value: "all", label: <>All <span className="tabular text-faint">{items.length}</span></> },
                    { value: "active", label: <>Active <span className="tabular text-faint">{items.length - off}</span></> },
                    { value: "off", label: <>Switched off <span className="tabular text-faint">{off}</span></> },
                  ]} />
                  <Select<CompanySort> value={sort} onChange={(v) => setParam("sort", v, "name")} options={COMPANY_SORTS}
                    aria-label="Order" className="ml-auto w-40 max-sm:ml-0 max-sm:!basis-full" />
                </FilterBar>

                {!shown.length ? <NoMatches noun="companies" onClear={clear} /> : (
                  <>
                    <div aria-hidden className={cn("hidden gap-x-6 border-b border-border px-5 py-2.5 text-[0.78125rem] text-faint md:grid", COLS)}>
                      <span>Company</span><span>CVs received</span><span className="text-right">Candidates</span>
                      <span className="text-right">Open jobs</span><span className="text-right">Accounts</span><span>Inboxes</span><span />
                    </div>
                    <ul>
                      {shown.map((c) => <CompanyRow key={c.id} company={c} />)}
                    </ul>
                  </>
                )}
                <p className="border-t border-border px-5 py-3 text-xs text-faint">
                  {filtered ? `${n(shown.length)} of ${plural(items.length, "company", "companies")}` : plural(items.length, "company", "companies")}
                  {" · "}totals only, open a company to view its records read-only
                </p>
              </>
            )}
          </Card>
          </div>
        </div>
      )}
      <CreateCompany open={creating} onClose={() => setCreating(false)} onCreated={(c) => navigate(`/companies/${c.id}`)} />
    </>
  );
}

function ListSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true" aria-label="Loading companies">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-24" />)}
      </div>
      <Skeleton className="h-80" />
    </div>
  );
}

/** The platform at a glance: four compact cards, the figure on the left and what is behind it on the right. Each one
 *  acts on the page: shows the whole list, sorts it by itself (pressed while it does), or opens Users. */
function PlatformTotals({ items, sort, onSort, onShowAll }: {
  items: Company[];
  sort: CompanySort;
  onSort: (sort: CompanySort) => void;
  onShowAll: () => void;
}) {
  const sum = (f: (c: Company) => number) => items.reduce((t, c) => t + f(c), 0);
  const off = items.filter((c) => !c.is_active).length;
  const received = sum((c) => c.counts.documents.received);
  const evaluated = sum((c) => c.counts.documents.evaluated);
  const share = received ? evaluated / received : 0;
  const roles = ROLES.map((r) => ({ role: r, count: sum((c) => c.counts.users[r].active) }));
  const inactive = sum((c) => ROLES.reduce((t, r) => t + c.counts.users[r].inactive, 0));
  const logos = [...items].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" })).slice(0, 4);
  return (
    <div className="@container">
    <div className="grid gap-3 @xl:grid-cols-2 @5xl:grid-cols-4">
      <TotalCard index={0} label="Companies" value={items.length} title="Show every company" onClick={onShowAll}
        note={<><Dot tone={!items.length ? "neutral" : off ? "warning" : "success"} className="mr-1.5 align-middle" />
          {!items.length ? "None yet" : off ? `${n(off)} switched off` : "All switched on"}</>}
        aside={logos.length > 0 && (
          <span className="flex -space-x-2" aria-hidden>
            {logos.map((c) => <CompanyLogo key={c.id} url={c.logo_url} name={c.name} className="h-9 w-9 rounded-[10px] bg-card ring-2 ring-card" />)}
            {items.length > logos.length && (
              <span className="tabular grid h-9 min-w-9 place-items-center rounded-[10px] bg-sunken px-1.5 text-xs text-muted-foreground ring-2 ring-card">
                +{n(items.length - logos.length)}
              </span>
            )}
          </span>
        )} />

      <TotalCard index={1} label="CVs received" value={received} title="Sort the list by CVs received"
        pressed={sort === "cvs"} onClick={() => onSort("cvs")}
        note={<><span className="tabular">{n(sum((c) => c.counts.documents.evaluated_last_30_days))}</span> evaluated in 30 days</>}
        aside={<Ring value={share} label={percentLabel(share)} />} />

      <TotalCard index={2} label="Active candidates" value={sum((c) => c.counts.candidates.active)} title="Sort the list by active candidates"
        pressed={sort === "candidates"} onClick={() => onSort("candidates")}
        note={<><span className="tabular">{n(sum((c) => c.counts.candidates.archived))}</span> archived</>}
        aside={<Figures rows={[
          { value: sum((c) => c.counts.jobs.open), label: "open jobs" },
          { value: sum((c) => c.counts.scores.strong), label: "strong matches" },
        ]} />} />

      <TotalCard index={3} label="Accounts" value={roles.reduce((t, r) => t + r.count, 0)} title="Manage accounts in Settings › Users"
        to="/settings?tab=users"
        note={inactive ? <><span className="tabular">{n(inactive)}</span> deactivated</> : "None deactivated"}
        aside={<Figures rows={roles.map((r) => ({ value: r.count, label: ROLE_PLURAL[r.role], dot: ROLE_TONE[r.role] }))} />} />
    </div>
    </div>
  );
}

/** Each role keeps one colour: developers carry the accent, the rest are lighter steps of it. */
const ROLE_TONE: Record<CompanyRole, string> = { developer: "bg-primary", recruiter: "bg-primary-mid", employee: "bg-faint/60" };
const ROLE_PLURAL: Record<CompanyRole, string> = { developer: "developers", recruiter: "recruiters", employee: "employees" };

/** A share as a ring with the percentage in it. */
function Ring({ value, label }: { value: number; label: string }) {
  const v = Math.max(0, Math.min(1, value || 0));
  const r = 23;
  const c = 2 * Math.PI * r;
  return (
    <span className="relative grid h-14 w-14 shrink-0 place-items-center" aria-hidden>
      <svg viewBox="0 0 56 56" className="absolute inset-0 h-full w-full -rotate-90">
        <circle cx="28" cy="28" r={r} fill="none" stroke="var(--muted)" strokeWidth="5" />
        {v > 0 && (
          <circle cx="28" cy="28" r={r} fill="none" stroke="var(--primary)" strokeWidth="5" strokeLinecap="round"
            strokeDasharray={c} strokeDashoffset={c * (1 - v)} className="transition-[stroke-dashoffset] duration-700 ease-out" />
        )}
      </svg>
      <span className="tabular relative text-[0.8125rem] font-medium leading-none">{label}</span>
    </span>
  );
}

/** A short right-aligned column of figures, each with its label (and a colour key when it has one). */
function Figures({ rows }: { rows: { value: number; label: string; dot?: string }[] }) {
  return (
    <span className="grid shrink-0 grid-cols-[auto_auto] items-baseline gap-x-2 gap-y-1 text-xs">
      {rows.map((row) => (
        <span key={row.label} className="contents">
          <span className="tabular text-right font-medium text-foreground">{n(row.value)}</span>
          <span className="flex items-center gap-1.5 text-muted-foreground">
            {row.dot && <span aria-hidden className={cn("h-1.5 w-1.5 shrink-0 rounded-full", row.dot)} />}
            {row.label}
          </span>
        </span>
      ))}
    </span>
  );
}

/** One total. The whole card is the control; `pressed` marks the card the list is sorted by. */
function TotalCard({ label, value, note, aside, title, pressed, onClick, to, index }: {
  label: string;
  value: number;
  note: ReactNode;
  aside: ReactNode;
  title: string;
  pressed?: boolean;
  onClick?: () => void;
  to?: string;
  index: number;
}) {
  const className = cn(
    "rise group flex min-w-0 items-center gap-4 rounded-[14px] bg-card px-5 py-4 text-left text-card-foreground",
    "transition-[box-shadow,background-color,transform] duration-150 active:scale-[0.99]",
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-panel",
    pressed ? "shadow-[inset_0_0_0_1.5px_var(--primary),var(--sh-card)]" : "shadow-card hover:shadow-raise",
  );
  const body = (
    <>
      <span className="min-w-0 flex-1">
        <span className={cn("block truncate text-[0.8125rem] transition-colors",
          pressed ? "text-primary" : "text-muted-foreground group-hover:text-foreground")}>{label}</span>
        <span className="mt-1 flex items-center gap-2">
          <span className="text-[1.75rem] font-medium leading-8 tracking-[-0.02em]"><CountUp value={value} delay={index * 60} /></span>
          {pressed && (
            <span className="grid h-5 w-5 shrink-0 place-items-center rounded-md bg-primary-soft text-primary" title="Sorted by this">
              <ArrowDownWideNarrow className="h-3 w-3" aria-hidden />
            </span>
          )}
        </span>
        <span className="mt-1 block truncate text-xs text-faint">{note}</span>
      </span>
      {aside}
      <span className="sr-only">. {title}</span>
    </>
  );
  const style = { ["--i" as string]: index };
  const tip = pressed ? `${title}: click again for name order` : title;
  return to
    ? <Link to={to} title={tip} className={className} style={style}>{body}</Link>
    : <button type="button" onClick={onClick} aria-pressed={pressed} title={tip} className={className} style={style}>{body}</button>;
}

/** A figure in a row: on phones it carries its own label, on wide screens the header row names it. */
function Cell({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn("min-w-0", className)}>
      <p className="text-xs text-faint md:hidden">{label}</p>
      {children}
    </div>
  );
}

function CompanyRow({ company: c }: { company: Company }) {
  const d = c.counts.documents;
  const share = d.received ? Math.min(1, d.evaluated / d.received) : 0;
  const health = inboxHealth(c.counts.mailboxes);
  const noDeveloper = c.is_active && c.counts.users.developer.active === 0;
  return (
    <li className="border-b border-border last:border-b-0">
      <Link to={`/companies/${c.id}`}
        className={cn("group grid grid-cols-2 items-center gap-x-6 gap-y-3 px-5 py-4 transition-colors hover:bg-hover/60",
          "focus-visible:bg-hover/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring max-sm:px-4", COLS)}>
        <div className="col-span-2 flex min-w-0 items-center gap-3 md:col-span-1">
          <CompanyLogo url={c.logo_url} name={c.name} className="h-9 w-9 rounded-[10px]" />
          <div className="min-w-0">
            <p className="truncate text-sm font-medium" title={c.name}>{c.name}</p>
            <p className="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-faint">
              <Dot tone={c.is_active ? "success" : "warning"} />
              <span className={cn("shrink-0", !c.is_active && "text-warning")}>{c.is_active ? "Active" : "Switched off"}</span>
              <span aria-hidden>·</span>
              <span className="truncate">{noDeveloper ? <span className="text-warning">No developer yet</span> : c.country}</span>
            </p>
          </div>
        </div>

        <Cell label="CVs received" className="col-span-2 md:col-span-1">
          <p className="text-sm"><span className="tabular font-medium">{n(d.received)}</span>
            <span className="tabular text-xs text-faint"> · {n(d.evaluated)} evaluated</span></p>
          <span aria-hidden className="mt-1.5 block h-1 w-full max-w-40 overflow-hidden rounded-full bg-muted">
            <span className="block h-full origin-left rounded-full bg-primary" style={{ transform: `scaleX(${share})` }} />
          </span>
        </Cell>
        <Cell label="Candidates" className="md:text-right"><p className="tabular text-sm">{n(c.counts.candidates.active)}</p></Cell>
        <Cell label="Open jobs" className="md:text-right"><p className="tabular text-sm">{n(c.counts.jobs.open)}</p></Cell>
        <Cell label="Accounts" className="md:text-right"><p className="tabular text-sm">{n(activeUsers(c))}</p></Cell>
        <Cell label="Inboxes">
          <p className="flex items-center gap-1.5 text-sm" title={health.label}>
            <Dot tone={health.tone} />
            {c.counts.mailboxes.total
              ? <span className="tabular">{n(c.counts.mailboxes.connected)} <span className="text-faint">of {n(c.counts.mailboxes.total)}</span></span>
              : <span className="text-faint">None</span>}
            <span className="sr-only">, {health.label}</span>
          </p>
        </Cell>
        <ChevronRight aria-hidden className="hidden h-4 w-4 text-faint transition-[color,transform] group-hover:translate-x-0.5 group-hover:text-foreground md:block" />
      </Link>
    </li>
  );
}

const FORM_ID = "company-create-form";

function CreateCompany({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: (c: Company) => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<ProfileForm>(emptyProfile);
  const [owner, setOwner] = useState({ full_name: "", email: "", password: "" });
  const [logo, setLogo] = useState<LogoChoice>({ mode: "keep" });
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!open) return;
    setForm(emptyProfile());
    setOwner({ full_name: "", email: "", password: "" });
    setLogo({ mode: "keep" });
    setShowPassword(false);
    setError(null);
  }, [open]);
  const set = (patch: Partial<ProfileForm>) => { setForm((f) => ({ ...f, ...patch })); setError(null); };
  const create = useMutation({
    mutationFn: () => api.post<Company>("/companies", {
      ...profileBody(form),
      owner: { full_name: owner.full_name.trim(), email: owner.email.trim(), password: owner.password },
      ...(logo.mode === "set" ? { logo: logo.dataUrl } : {}),
    }),
    onSuccess: (c) => {
      toast.success(`${c.name} created`, { description: `${owner.email.trim().toLowerCase()} can sign in as its developer` });
      qc.setQueryData(companyKey(c.id), c);
      qc.invalidateQueries({ queryKey: ["companies"] });
      qc.invalidateQueries({ queryKey: ["platform"] });
      qc.invalidateQueries({ queryKey: ["users"] });
      onClose();
      onCreated(c);
    },
    onError: (e) => setError(e instanceof Error ? e.message : "The company could not be created"),
  });
  const ownerProblem = !owner.full_name.trim() ? "Enter the developer's name"
    : !emailLooksValid(owner.email) ? "Enter the developer's e-mail address"
    : passwordProblem(owner.password);
  const problem = profileProblem(form) ?? ownerProblem;
  const submit = () => {
    if (problem) return setError(problem);
    create.mutate();
  };
  return (
    <Dialog open={open} onClose={onClose} medium title="Add company"
      description="Creates the company and its first developer account together. Everything under Company profile is optional and can be added later from Edit company"
      footer={<>
        {error && <p role="alert" className="mr-auto flex max-w-md items-start gap-2 self-center text-[0.8125rem] text-destructive">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{error}</p>}
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button type="submit" form={FORM_ID} loading={create.isPending}>Create company</Button>
      </>}>
      <form id={FORM_ID} noValidate className="space-y-6" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <FormSection title="Company">
          <CompanyBasics form={form} set={set} autoFocus />
        </FormSection>
        <FormSection title="Developer account"
          description="The company's first account. The developer runs the company from the inside: its inboxes, people and settings. Share the password with them; they can change it in My account">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="min-w-0">
              <Label htmlFor="own-name">Developer name</Label>
              <Input id="own-name" value={owner.full_name} maxLength={200} autoComplete="off" placeholder="Full name"
                onChange={(e) => { setOwner({ ...owner, full_name: e.target.value }); setError(null); }} />
            </div>
            <div className="min-w-0">
              <Label htmlFor="own-email">Developer e-mail</Label>
              <Input id="own-email" type="email" inputMode="email" value={owner.email} maxLength={200} autoComplete="off" placeholder="name@company.com"
                onChange={(e) => { setOwner({ ...owner, email: e.target.value }); setError(null); }} />
            </div>
            <div className="min-w-0 sm:col-span-2">
              <Label htmlFor="own-pw" hint="(at least 10 characters, letters with numbers or symbols)">Password</Label>
              <div className="relative">
                <Input id="own-pw" type={showPassword ? "text" : "password"} value={owner.password} maxLength={200} autoComplete="new-password"
                  className="pr-10" onChange={(e) => { setOwner({ ...owner, password: e.target.value }); setError(null); }} />
                <button type="button" onClick={() => setShowPassword((v) => !v)} aria-label={showPassword ? "Hide password" : "Show password"}
                  aria-pressed={showPassword}
                  className="absolute inset-y-0 right-0 grid w-10 place-items-center rounded-r-lg text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>
          </div>
        </FormSection>
        <FormSection title="Company profile" description="Optional">
          <LogoField value={logo} onChange={(v) => { setLogo(v); setError(null); }} />
          <ProfileFields form={form} set={set} />
        </FormSection>
      </form>
    </Dialog>
  );
}
