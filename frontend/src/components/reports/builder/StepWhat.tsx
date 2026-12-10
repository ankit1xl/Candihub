/* featureos:scheduled-reports-module@1.0.10 */
// Step 1, What's in it (parts 9, 155-157, 166, 171-172): A. who the report is about · B. what it should show ·
// C. extra Excel sheets. Every option in plain words; the technical source in an ⓘ.
import { Fragment } from "react";
import { Lock } from "lucide-react";
import { Select, type SelectOption } from "@/components/ui";
import type { ExtraSheet, Mode, ReportDefinition, ReportOptions } from "@/lib/reports";
import { inCatalogueOrder } from "@/lib/reportsForm";
import { FieldError, InfoTip, Note } from "../common";
import { CompanyChoices } from "./CompanyChoice";
import { LoginFilter } from "./LoginFilter";

const ROWS: SelectOption[] = [
  { value: "5", label: "Table rows: up to 5" },
  { value: "10", label: "Table rows: up to 10" },
  { value: "25", label: "Table rows: up to 25" },
  { value: "0", label: "Table rows: all" },
];

export function StepWhat({ def, update, options, errors, onMode, modeMessage, excelNote, onSheet, nextSendAt }: {
  def: ReportDefinition;
  update: (fn: (d: ReportDefinition) => ReportDefinition) => void;
  options: ReportOptions;
  errors: Record<string, string>;
  onMode: (m: Mode) => void;
  modeMessage: string | null;
  excelNote: string | null;
  onSheet: (k: ExtraSheet, on: boolean) => void;
  nextSendAt: string | null;
}) {
  const company = def.mode === "companies";
  const developer = options.role === "developer";
  const own = options.own_company?.name ?? "your company";
  const someonePicked = company && def.companies.some((c) => c.people !== "all");
  const setParts = (keys: string[]) => update((d) => ({ ...d, parts: inCatalogueOrder(keys, options) }));
  const tickable = (keys: string[]) => keys.filter((k) => !options.groups.flatMap((g) => g.parts).find((p) => p.key === k)?.locked);

  return (
    <>
      {/* A. Who is this report about? */}
      <div>
        <p id="rp-qa" className="rp-q">A. Who is this report about?</p>
        <div id="rp-mode" className="rp-cards" role="radiogroup" aria-labelledby="rp-qa" tabIndex={-1}>
          <label className="rp-card" data-on={!company}>
            <input type="radio" name="rp-mode" checked={!company} onChange={() => onMode("business")} />
            <span className="min-w-0">
              <b className="block text-sm font-medium">The whole business</b>
              <span className="block text-[0.8125rem] leading-5 text-muted-foreground">
                {developer ? `Everyone at ${own}, as every report has always counted.` : `Every company and every person on ${options.product}.`}
              </span>
            </span>
          </label>
          <label className="rp-card" data-on={company}>
            <input type="radio" name="rp-mode" checked={company} onChange={() => onMode("companies")} />
            <span className="min-w-0">
              <b className="block text-sm font-medium">Chosen companies</b>
              <span className="block text-[0.8125rem] leading-5 text-muted-foreground">
                {developer ? `${own}, with all of its people or only the people you tick.` : "Only the companies you pick, and in each one all of its people or only the people you tick."}
              </span>
            </span>
          </label>
        </div>
        {modeMessage && <Note live>{modeMessage}</Note>}
        {company && (
          <div className="mt-3">
            <CompanyChoices companies={def.companies} onChange={(companies) => update((d) => ({ ...d, companies }))} options={options}
              errors={{ companies: errors.companies, people: errors.people }} />
          </div>
        )}
        <p className="mt-3 text-[0.8125rem] leading-5 text-muted-foreground">
          Products: {options.products.join(", ")}{options.products.length === 1 ? ` (the only product, so every count is ${options.products[0]}'s)` : ""}.
        </p>
      </div>

      {/* B. What should it show? */}
      <div id="rp-parts" tabIndex={-1}>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <p className="rp-q mb-0">B. What should it show?</p>
          <Select size="sm" aria-label="How many rows each table shows" value={String(def.row_limit)} options={ROWS}
            onChange={(v) => update((d) => ({ ...d, row_limit: Number(v) }))} className="rp-target w-52" />
        </div>
        <p className="mb-3 text-[0.8125rem] leading-5 text-muted-foreground">
          Counts only: no part names a candidate. {company ? "Each part counts the chosen companies only." : developer ? `Each part counts ${own} only.` : "Each part counts every company, with a row per company where it helps."}
        </p>
        <div className="mb-1 text-[0.8125rem]">
          <button type="button" className="rp-linkbtn" onClick={() => setParts(tickable(options.groups.flatMap((g) => g.parts.map((p) => p.key))))}>Tick all</button>
          <span className="text-faint"> · </span>
          <button type="button" className="rp-linkbtn" onClick={() => setParts([])}>Untick all</button>
        </div>
        {options.groups.map((g) => {
          const keys = g.parts.map((p) => p.key);
          const on = keys.filter((k) => def.parts.includes(k)).length;
          const gid = `rp-g-${g.label.replace(/\W+/g, "-").toLowerCase()}`;
          return (
            <div key={g.label} className="rp-group" role="group" aria-labelledby={gid}>
              <p className="rp-group-h">
                <b id={gid}>{g.label}</b>
                <span>· {on} of {g.parts.length} ticked ·</span>
                <button type="button" className="rp-linkbtn" aria-label={`Tick all in ${g.label}`} onClick={() => setParts([...def.parts, ...tickable(keys)])}>Tick all</button>
                <span>·</span>
                <button type="button" className="rp-linkbtn" aria-label={`Untick all in ${g.label}`} onClick={() => setParts(def.parts.filter((k) => !keys.includes(k)))}>Untick all</button>
              </p>
              {g.parts.map((p) => {
                const pid = `rp-part-${p.key}`;
                return (
                  <div key={p.key} className="rp-part" data-locked={p.locked || undefined}>
                    <input id={pid} type="checkbox" checked={def.parts.includes(p.key)} disabled={p.locked}
                      aria-describedby={`${pid}-line${p.locked ? ` ${pid}-lock` : ""}`}
                      onChange={(e) => setParts(e.target.checked ? [...def.parts, p.key] : def.parts.filter((k) => k !== p.key))} />
                    <div className="min-w-0">
                      <label htmlFor={pid} className="text-sm font-medium">{p.label}</label>
                      <p id={`${pid}-line`} className="text-[0.8125rem] leading-5 text-muted-foreground">
                        {company ? p.company_line || p.line : p.line}
                        {someonePicked && <> · {p.per_person ? "Follows the people you ticked." : "Counts the whole company, whoever is ticked."}</>}
                      </p>
                      {p.locked && (
                        <p id={`${pid}-lock`} className="mt-0.5 flex items-start gap-1.5 text-[0.8125rem] leading-5 text-foreground">
                          <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-faint" aria-hidden />
                          {p.locked_reason ?? "Only the super admin can tick this part."}
                        </p>
                      )}
                    </div>
                    <InfoTip label={`Where ${p.label} comes from`}>
                      <dl>
                        <dt>Where it comes from</dt><dd>{p.source}</dd>
                        <dt>One row is</dt><dd>{p.one_row}</dd>
                        <dt>How it is counted</dt><dd>{p.measured}</dd>
                      </dl>
                    </InfoTip>
                  </div>
                );
              })}
            </div>
          );
        })}
        <FieldError id="rp-parts-err" text={errors.parts} />
      </div>

      {/* C. Extra Excel sheets (optional) */}
      <div id="rp-sheets" tabIndex={-1}>
        <p className="rp-q">C. Extra Excel sheets <span className="font-normal text-muted-foreground">(optional)</span></p>
        <p className="mb-3 text-[0.8125rem] leading-5 text-muted-foreground">Each one adds a sheet to the Excel file only. The email and the PDF do not change.</p>
        <div className="space-y-2">
          {options.sheets.map((s) => {
            const sid = `rp-sheet-${s.key}`;
            const blocked = s.company_only && !company;
            const on = def.sheets.includes(s.key);
            return (
              <Fragment key={s.key}>
                <div className="rp-card" data-on={on} data-disabled={blocked || undefined}>
                  <input id={sid} type="checkbox" checked={on && !blocked} disabled={blocked} onChange={(e) => onSheet(s.key, e.target.checked)}
                    aria-describedby={`${sid}-line${blocked ? ` ${sid}-why` : ""}`} />
                  <span className="min-w-0">
                    <label htmlFor={sid} className={blocked ? "text-sm font-medium" : "cursor-pointer text-sm font-medium"}>
                      {s.label}{s.personal && <span className="rp-tag">names</span>}
                    </label>
                    <span id={`${sid}-line`} className="block text-[0.8125rem] leading-5 text-muted-foreground">{s.line}</span>
                    {blocked && (
                      <span id={`${sid}-why`} className="mt-1 block text-[0.8125rem] leading-5 text-foreground">
                        Only for a report about chosen companies.{" "}
                        <button type="button" className="rp-linkbtn" onClick={() => onMode("companies")}>Choose companies in A</button>
                      </span>
                    )}
                  </span>
                </div>
                {s.key === "login_history" && on && company && (
                  <LoginFilter def={def} update={update} options={options} nextSendAt={nextSendAt} errors={errors} />
                )}
              </Fragment>
            );
          })}
        </div>
        <FieldError id="rp-sheets-err" text={errors.sheets} />
        {excelNote && <Note live>{excelNote}</Note>}
      </div>
    </>
  );
}
