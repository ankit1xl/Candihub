/* featureos:scheduled-reports-module@1.0.10 */
// The Login history filter (parts 172-179), right under its sheet while it is ticked: which dates, which product,
// which logins, extra columns, what Candihub does not keep (said once), and the live size check.
import { useId } from "react";
import { useQuery } from "@tanstack/react-query";
import { Input } from "@/components/ui";
import { canonical } from "@/lib/reportsForm";
import { LIMITS, reportsApi, type LoginDates, type LoginKinds, type ReportDefinition, type ReportOptions } from "@/lib/reports";
import { loginReportLine } from "@/lib/reportsSchedule";
import { FieldError, Note, useDebounced } from "../common";

const DATES: { value: LoginDates; label: string }[] = [
  { value: "report", label: "Same dates as the report" },
  { value: "last_30", label: "Last 30 days" },
  { value: "custom", label: "Custom dates" },
];
const KINDS: { value: LoginKinds; label: string; line: string }[] = [
  { value: "successful", label: "Successful only", line: "When they signed in to use it." },
  { value: "failed", label: "Failed only", line: "A wrong password or a wrong e-mail code." },
  { value: "both", label: "Both", line: "Every attempt, with a Result column." },
];

export function LoginFilter({ def, update, options, nextSendAt, errors }: {
  def: ReportDefinition;
  update: (fn: (d: ReportDefinition) => ReportDefinition) => void;
  options: ReportOptions;
  nextSendAt: string | null;
  errors: Record<string, string>;
}) {
  const id = useId();
  const login = def.login;
  const set = (patch: Partial<ReportDefinition["login"]>) => update((d) => ({ ...d, login: { ...d.login, ...patch } }));

  // The size check: one count, for the next email's sheet, as any choice changes (debounced, part 179).
  const settled = useDebounced(def, 700);
  const size = useQuery({
    queryKey: ["reports", "login-size", canonical({ ...settled, name: "", subject: "", note: "", recipients: [] })],
    queryFn: () => reportsApi.loginSize(settled),
    enabled: settled.sheets.includes("login_history") && settled.mode === "companies" && settled.companies.length > 0,
    staleTime: 60_000,
    retry: false,
  });

  return (
    <div className="rp-sub space-y-5" role="group" aria-label="Login history filter">
      <fieldset>
        <legend className="rp-q">1. Which dates?</legend>
        <div className="space-y-2">
          {DATES.map((o) => (
            <label key={o.value} className="flex cursor-pointer items-start gap-2.5 text-sm">
              <input type="radio" name={`${id}-dates`} className="mt-0.5" checked={login.dates === o.value}
                onChange={() => set({ dates: o.value, ...(o.value === "custom" ? {} : { date_from: null, date_to: null }) })} />
              <span className="min-w-0">
                <span className="font-medium">{o.label}</span>
                {o.value === "report" && <span className="block text-[0.8125rem] leading-5 text-muted-foreground">{loginReportLine(def.schedule.cadence, nextSendAt, def.schedule.zone)}</span>}
                {o.value === "last_30" && <span className="block text-[0.8125rem] leading-5 text-muted-foreground">The 30 days before each email is sent.</span>}
                {o.value === "custom" && <span className="block text-[0.8125rem] leading-5 text-muted-foreground">The same two dates in every email, at most {LIMITS.loginCustomMaxDays} days.</span>}
              </span>
            </label>
          ))}
        </div>
        {login.dates === "custom" && (
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="rp-login-date_from" className="mb-1.5 block text-[0.8125rem] font-medium">First day</label>
              <Input id="rp-login-date_from" type="date" value={login.date_from ?? ""} onChange={(e) => set({ date_from: e.target.value || null })}
                aria-invalid={!!errors["login.date_from"]} aria-describedby={errors["login.date_from"] ? "rp-ldf-err" : undefined} className="rp-target" />
              <FieldError id="rp-ldf-err" text={errors["login.date_from"]} />
            </div>
            <div>
              <label htmlFor="rp-login-date_to" className="mb-1.5 block text-[0.8125rem] font-medium">Last day</label>
              <Input id="rp-login-date_to" type="date" value={login.date_to ?? ""} onChange={(e) => set({ date_to: e.target.value || null })}
                aria-invalid={!!errors["login.date_to"]} aria-describedby={errors["login.date_to"] ? "rp-ldt-err" : undefined} className="rp-target" />
              <FieldError id="rp-ldt-err" text={errors["login.date_to"]} />
            </div>
          </div>
        )}
      </fieldset>

      <div>
        <p className="rp-q">2. Which products?</p>
        <p className="text-[0.8125rem] leading-5 text-muted-foreground">
          {options.products.length === 1
            ? `${options.products[0]} is the only product, so every login listed is a sign-in to ${options.products[0]}.`
            : `All products: ${options.products.join(", ")}.`}
        </p>
      </div>

      <fieldset>
        <legend className="rp-q">3. Which logins?</legend>
        <div className="space-y-2">
          {KINDS.map((o) => (
            <label key={o.value} className="flex cursor-pointer items-start gap-2.5 text-sm">
              <input type="radio" name={`${id}-kinds`} className="mt-0.5" checked={login.kinds === o.value} onChange={() => set({ kinds: o.value })} />
              <span className="min-w-0"><span className="font-medium">{o.label}</span><span className="block text-[0.8125rem] leading-5 text-muted-foreground">{o.line}</span></span>
            </label>
          ))}
        </div>
        <p className="mt-2 text-[0.8125rem] leading-5 text-muted-foreground">Signing out, resetting a password and asking for a code are not logins, and never appear.</p>
      </fieldset>

      <fieldset>
        <legend className="rp-q">4. Extra columns</legend>
        <p className="mb-2 text-[0.8125rem] leading-5 text-muted-foreground">They add columns, never rows: the same logins are listed either way.</p>
        <div className="space-y-2">
          {options.login_columns.map((c) => (
            <label key={c.key} className="flex cursor-pointer items-start gap-2.5 text-sm">
              <input type="checkbox" className="mt-0.5" checked={login.columns.includes(c.key)}
                onChange={(e) => set({ columns: e.target.checked ? [...login.columns, c.key] : login.columns.filter((k) => k !== c.key) })} />
              <span className="min-w-0"><span className="font-medium">{c.label}</span>{c.line && <span className="block text-[0.8125rem] leading-5 text-muted-foreground">{c.line}</span>}</span>
            </label>
          ))}
        </div>
        {options.login_not_kept && <Note>{options.login_not_kept}</Note>}
      </fieldset>

      <div aria-live="polite">
        {!(def.mode === "companies" && def.companies.length) ? (
          <p className="text-[0.8125rem] text-muted-foreground">Choose a company in A to see how many logins the next email would list.</p>
        ) : size.isError ? (
          <p className="text-[0.8125rem] text-muted-foreground">
            Could not count the logins just now. <button type="button" className="rp-linkbtn" onClick={() => size.refetch()}>Count again</button>
          </p>
        ) : !size.data ? (
          <p className="text-[0.8125rem] text-muted-foreground">Counting the logins of the next email…</p>
        ) : size.data.capped ? (
          <Note tone="warning">{size.data.message} Shorter dates, or fewer companies or people, keep every login in the file.</Note>
        ) : (
          <p className="text-[0.8125rem] font-medium">{size.data.message}</p>
        )}
      </div>
    </div>
  );
}
