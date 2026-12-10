/* featureos:scheduled-reports-module@1.0.10 */
// Step 4, Format & delivery (parts 12, 167, 56-57, 64): the report name directly above the subject, "People will see"
// from the server's subject function, a short note, the formats and which files are attached. No Next here (part 52).
import { useId } from "react";
import { FileSpreadsheet, FileText } from "lucide-react";
import { Input, Switch, Textarea } from "@/components/ui";
import { LIMITS, type PreviewOut, type ReportDefinition } from "@/lib/reports";
import { FieldError, Note } from "../common";

/** The subject as it will arrive, with what is added to the typed words set apart (part 64). */
export function PeopleWillSee({ text, base }: { text: string; base: string }) {
  const at = base ? text.indexOf(base) : -1;
  if (at < 0) return <span>{text}</span>;
  const before = text.slice(0, at), after = text.slice(at + base.length);
  return (
    <span>
      {before && <mark>{before.trimEnd()}</mark>}{before && " "}
      <span className="text-foreground">{base}</span>
      {after && " "}{after && <mark>{after.trimStart()}</mark>}
    </span>
  );
}

export function StepFormat({ def, update, errors, preview, excelNote }: {
  def: ReportDefinition;
  update: (fn: (d: ReportDefinition) => ReportDefinition) => void;
  errors: Record<string, string>;
  preview: PreviewOut | null;
  excelNote: string | null;
}) {
  const id = useId();
  const f = def.formats;
  const setFormats = (patch: Partial<ReportDefinition["formats"]>) => update((d) => ({ ...d, formats: { ...d.formats, ...patch } }));
  const base = (def.subject.trim() || def.name.trim());
  return (
    <>
      <div>
        <label htmlFor="rp-name" className="mb-2 flex items-baseline justify-between gap-2 text-[0.8125rem] font-medium">
          Report name <span className="tabular font-normal text-faint">{def.name.length}/{LIMITS.name}</span>
        </label>
        <Input id="rp-name" value={def.name} maxLength={LIMITS.name + 20} placeholder="For example: Weekly hiring summary" className="rp-target"
          aria-invalid={!!errors.name} aria-describedby={errors.name ? "rp-name-err" : undefined}
          onChange={(e) => update((d) => ({ ...d, name: e.target.value }))} />
        <FieldError id="rp-name-err" text={errors.name} />
      </div>

      <div>
        <label htmlFor="rp-subject" className="mb-2 flex items-baseline justify-between gap-2 text-[0.8125rem] font-medium">
          Email subject <span className="tabular font-normal text-faint">{def.subject.length}/{LIMITS.subject}</span>
        </label>
        <Input id="rp-subject" value={def.subject} maxLength={LIMITS.subject + 20} placeholder={def.name.trim() || "Leave empty to use the report name"} className="rp-target"
          aria-invalid={!!errors.subject} aria-describedby={`${id}-subj-hint${errors.subject ? " rp-subject-err" : ""} ${id}-pws`}
          onChange={(e) => update((d) => ({ ...d, subject: e.target.value }))} />
        <p id={`${id}-subj-hint`} className="mt-1.5 text-[0.8125rem] leading-5 text-muted-foreground">
          Words only. Leave it empty to use the report name. The dates it covers and the time it is sent are added by themselves.
        </p>
        <p id={`${id}-pws`} className="rp-pws" aria-live="polite">
          <span className="font-medium text-foreground">People will see: </span>
          {preview ? <PeopleWillSee text={preview.people_will_see} base={base} /> : <span>…</span>}
        </p>
        {preview?.subject_notes.map((n) => <p key={n} className="mt-1 text-[0.8125rem] leading-5 text-muted-foreground">{n}</p>)}
        <FieldError id="rp-subject-err" text={errors.subject} />
      </div>

      <div>
        <label htmlFor="rp-note" className="mb-2 flex items-baseline justify-between gap-2 text-[0.8125rem] font-medium">
          <span>Message <span className="font-normal text-muted-foreground">(optional)</span></span>
          <span className="tabular font-normal text-faint">{def.note.length}/{LIMITS.note}</span>
        </label>
        <Textarea id="rp-note" rows={3} value={def.note} maxLength={LIMITS.note + 20} placeholder="A short line shown at the top of every email. Plain text; no times, they are added for each reader."
          aria-invalid={!!errors.note} aria-describedby={errors.note ? "rp-note-err" : undefined}
          onChange={(e) => update((d) => ({ ...d, note: e.target.value }))} />
        <FieldError id="rp-note-err" text={errors.note} />
      </div>

      <div id="rp-formats" tabIndex={-1}>
        <p className="mb-2 text-[0.8125rem] font-medium">Send as</p>
        <div className="rp-cards">
          <label className="rp-card" data-on={f.pdf}>
            <input type="checkbox" checked={f.pdf} onChange={(e) => setFormats({ pdf: e.target.checked })} aria-describedby={errors.formats ? "rp-formats-err" : undefined} />
            <FileText className="mt-0.5 h-5 w-5 shrink-0 text-destructive" aria-hidden />
            <span className="min-w-0"><b className="block text-sm font-medium">PDF</b>
              <span className="block text-[0.8125rem] leading-5 text-muted-foreground">The summary and the parts you chose. Easy to read and print.</span></span>
          </label>
          <label className="rp-card" data-on={f.xlsx}>
            <input type="checkbox" checked={f.xlsx} onChange={(e) => setFormats({ xlsx: e.target.checked })} aria-describedby={errors.formats ? "rp-formats-err" : undefined} />
            <FileSpreadsheet className="mt-0.5 h-5 w-5 shrink-0 text-success" aria-hidden />
            <span className="min-w-0"><b className="block text-sm font-medium">Excel workbook</b>
              <span className="block text-[0.8125rem] leading-5 text-muted-foreground">A Summary sheet, a sheet per part, then the extra sheets you ticked.</span></span>
          </label>
        </div>
        <FieldError id="rp-formats-err" text={errors.formats} />
        {excelNote && !errors.formats && <Note>{excelNote}</Note>}
      </div>

      <div className="divide-y divide-border rounded-xl shadow-raise">
        <Toggle label="Attach the files to the email" hint={`If a file is bigger than ${LIMITS.attachBytes / 1024 / 1024} MB, the email has a download link for it instead. Links work for ${LIMITS.linkWindowDays} days.`}
          checked={f.attach} onChange={(v) => setFormats({ attach: v })} />
        <Toggle label="Compare with the period before" hint="Shows whether numbers went up or down, like “28 CVs ↑ 12%”. Only where an earlier figure of 10 or more exists."
          checked={def.compare} onChange={(v) => update((d) => ({ ...d, compare: v }))} />
        <Toggle label="Don't send when nothing happened" hint="No email if every part is empty. It still shows in Sent history, as skipped."
          checked={def.skip_empty} onChange={(v) => update((d) => ({ ...d, skip_empty: v }))} />
      </div>
      {preview && !preview.attach_ok && f.attach && (
        <Note>These files are likely to be over {LIMITS.attachBytes / 1024 / 1024} MB, so the email will carry download links instead of attachments.</Note>
      )}
      {preview?.warnings.map((w) => <Note key={w} tone="warning">{w}</Note>)}

      <p className="text-[0.8125rem] leading-5 text-muted-foreground">
        <span className="font-medium text-foreground">In the list it will read: </span>
        {preview ? preview.summary_line : "…"}
      </p>
    </>
  );
}

function Toggle({ label, hint, checked, onChange }: { label: string; hint: string; checked: boolean; onChange: (v: boolean) => void }) {
  const id = useId();
  return (
    <div className="flex items-start justify-between gap-4 px-4 py-3">
      <div className="min-w-0">
        <p id={`${id}-l`} className="text-sm font-medium">{label}</p>
        <p id={`${id}-h`} className="text-[0.8125rem] leading-5 text-muted-foreground">{hint}</p>
      </div>
      <span className="pt-0.5"><Switch checked={checked} onChange={onChange} label={label} /></span>
    </div>
  );
}
