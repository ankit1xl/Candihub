import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, Eye, EyeOff } from "lucide-react";
import { api } from "@/lib/api";
import { ROLE_LABEL, useAuth } from "@/lib/auth";
import type { Company, CompanyRole, User } from "@/lib/types";
import { Button, Dialog, Input, Label, Select } from "./ui";
import { CompanyPicker } from "./CompanyPicker";
import { emailLooksValid, passwordProblem } from "./CompanyForm";

export const ROLE_OPTIONS: { value: CompanyRole; label: string; description: string }[] = [
  { value: "developer", label: ROLE_LABEL.developer, description: "Everything in the company, plus its accounts, inboxes and audit log" },
  { value: "recruiter", label: ROLE_LABEL.recruiter, description: "Uploads, jobs, scoring, shortlists and deletions" },
  { value: "employee", label: ROLE_LABEL.employee, description: "Read-only" },
];

const FORM_ID = "add-account-form";
const blank = (role: CompanyRole) => ({ full_name: "", email: "", role, password: "" });

/** What is wrong with the account as typed, if anything obvious (the server checks everything again). */
export function accountProblem(f: { full_name: string; email: string; password: string }, company: number | null, needsCompany: boolean): string | null {
  if (needsCompany && company === null) return "Choose the company the account belongs to";
  if (!f.full_name.trim()) return "Enter the person's name";
  if (!emailLooksValid(f.email)) return "Enter a valid e-mail address";
  return passwordProblem(f.password);
}

/**
 * Add an account to a company. A developer adds to their own company. The super admin picks the company, or adds
 * straight to `company` (from its page), where the choice is fixed.
 */
export function AddAccount({ open, onClose, companyId = null, company, role = "recruiter" }: {
  open: boolean;
  onClose: () => void;
  /** The company picked in advance in the super admin's picker. */
  companyId?: number | null;
  /** The company the account joins, fixed: no picker. */
  company?: Company;
  /** The role picked when the dialog opens. */
  role?: CompanyRole;
}) {
  const qc = useQueryClient();
  const { isSuperAdmin, user: me } = useAuth();
  const [f, setF] = useState(() => blank(role));
  const [picked, setPicked] = useState<number | null>(companyId);
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!open) return;
    setF(blank(role));
    setPicked(companyId);
    setShowPassword(false);
    setError(null);
  }, [open]); // reset only when the dialog opens

  const target = company ? company.id : isSuperAdmin ? picked : null;
  const create = useMutation({
    mutationFn: () => api.post<User>("/users", {
      full_name: f.full_name.trim(), email: f.email.trim(), role: f.role, password: f.password,
      ...(isSuperAdmin ? { company_id: target } : {}),
    }),
    onSuccess: (u) => {
      toast.success(`${ROLE_LABEL[f.role]} account created${u.company ? ` in ${u.company.name}` : ""}`,
        { description: `${u.email} can sign in with the password you set` });
      qc.invalidateQueries({ queryKey: ["users"] });
      qc.invalidateQueries({ queryKey: ["companies"] });
      qc.invalidateQueries({ queryKey: ["platform"] });
      onClose();
    },
    onError: (e) => setError(e instanceof Error ? e.message : "The account could not be created"),
  });
  const edit = (patch: Partial<typeof f>) => { setF((x) => ({ ...x, ...patch })); setError(null); };
  const submit = () => {
    const problem = accountProblem(f, target, isSuperAdmin);
    if (problem) return setError(problem);
    create.mutate();
  };

  const description = company
    ? `The account joins ${company.name} for good. Share the password with the person; they can change it in My account`
    : isSuperAdmin
      ? "The account belongs to the company you pick, for good. Share the password with the person; they can change it in My account"
      : `The account joins ${me?.company?.name ?? "your company"}. Share the password with the person; they can change it in My account`;

  return (
    <Dialog open={open} onClose={onClose} title={company ? `Add account to ${company.name}` : "Add account"} description={description}
      footer={<>
        {error && <p role="alert" className="mr-auto flex max-w-xs items-start gap-2 self-center text-[0.8125rem] text-destructive">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{error}</p>}
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button type="submit" form={FORM_ID} loading={create.isPending}>Create account</Button>
      </>}>
      <form id={FORM_ID} noValidate className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (!create.isPending) submit(); }}>
        {company && !company.is_active && (
          <p className="flex items-start gap-2 rounded-lg bg-warning-soft px-3 py-2 text-xs leading-[1.125rem] text-warning">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {company.name} is switched off. The person can sign in once it is switched back on
          </p>
        )}
        {isSuperAdmin && !company && (
          <div><Label>Company</Label><CompanyPicker className="w-full" value={picked} onChange={(v) => { setPicked(v); setError(null); }} /></div>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="min-w-0">
            <Label htmlFor="acc-name">Full name</Label>
            <Input id="acc-name" value={f.full_name} maxLength={200} autoComplete="off" autoFocus onChange={(e) => edit({ full_name: e.target.value })} />
          </div>
          <div className="min-w-0">
            <Label htmlFor="acc-email">E-mail</Label>
            <Input id="acc-email" type="email" inputMode="email" value={f.email} maxLength={200} autoComplete="off" placeholder="name@company.com"
              onChange={(e) => edit({ email: e.target.value })} />
          </div>
        </div>
        <div>
          <Label htmlFor="acc-role">Role</Label>
          <Select<CompanyRole> id="acc-role" className="w-full" value={f.role} onChange={(v) => edit({ role: v })} options={ROLE_OPTIONS} />
        </div>
        <div>
          <Label htmlFor="acc-pw" hint="(at least 10 characters, letters with numbers or symbols)">Password</Label>
          <div className="relative">
            <Input id="acc-pw" type={showPassword ? "text" : "password"} value={f.password} maxLength={200} autoComplete="new-password"
              className="pr-10" onChange={(e) => edit({ password: e.target.value })} />
            <button type="button" onClick={() => setShowPassword((v) => !v)} aria-label={showPassword ? "Hide password" : "Show password"}
              aria-pressed={showPassword}
              className="absolute inset-y-0 right-0 grid w-10 place-items-center rounded-r-lg text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
        </div>
      </form>
    </Dialog>
  );
}
