import { useId, useRef, useState, type DragEvent, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Building2, ImageUp, Trash2, Upload } from "lucide-react";
import { api } from "@/lib/api";
import type { Company, CompanyProfile, Region } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button, Input, Label, Select } from "./ui";

/* ---------------------------------------------------------------- values */
export const LOGO_MAX_BYTES = 2 * 1024 * 1024;
const LOGO_TYPES: Record<string, string> = { "image/png": "PNG", "image/jpeg": "JPG", "image/webp": "WebP", "image/svg+xml": "SVG" };
const LOGO_EXT = /\.(png|jpe?g|webp|svg)$/i;
export const DEFAULT_REGION = "AE";

export type ProfileForm = { name: string } & { [K in keyof CompanyProfile]: string };
/** keep: leave the logo as it is; set: a new one (a data: URL); remove: take it away. */
export type LogoChoice = { mode: "keep" } | { mode: "set"; dataUrl: string; fileName: string } | { mode: "remove" };

export const emptyProfile = (): ProfileForm => ({
  name: "", region: DEFAULT_REGION, legal_name: "", website: "", support_email: "", support_phone: "",
  office_address: "", vat_number: "", brand_color: "", tagline: "",
});

export const profileOf = (c: Company): ProfileForm => ({
  name: c.name, region: c.region, legal_name: c.legal_name ?? "", website: c.website ?? "",
  support_email: c.support_email ?? "", support_phone: c.support_phone ?? "", office_address: c.office_address ?? "",
  vat_number: c.vat_number ?? "", brand_color: c.brand_color ?? "", tagline: c.tagline ?? "",
});

/** The form as the API takes it: whitespace trimmed, an empty field clears the value. */
export function profileBody(f: ProfileForm) {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(f)) out[k] = v.trim();
  return out as ProfileForm;
}

export const HEX = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i;
export function normalHex(v: string): string | null {
  const m = HEX.exec(v.trim());
  if (!m) return null;
  const h = m[1].toLowerCase();
  return "#" + (h.length === 3 ? h.split("").map((c) => c + c).join("") : h);
}
export const emailLooksValid = (v: string) => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v.trim());

/** What is wrong with the profile as typed, if anything obvious (the server checks everything again). */
export function profileProblem(f: ProfileForm): string | null {
  const name = f.name.trim().split(/\s+/).join(" ");
  if (name.length < 2) return "Enter the company's name (at least 2 characters)";
  if (name.length > 120) return "The company name is at most 120 characters long";
  if (f.support_email.trim() && !emailLooksValid(f.support_email)) return "Enter a valid support e-mail address";
  if (f.brand_color.trim() && !normalHex(f.brand_color)) return "Enter the brand colour as a hex code such as #1a3330";
  if (f.website.trim() && /\s/.test(f.website.trim())) return "A website address has no spaces";
  return null;
}

export function passwordProblem(pw: string): string | null {
  if (pw.length < 10) return "The password needs at least 10 characters";
  if (/^[A-Za-z]+$/.test(pw) || /^\d+$/.test(pw)) return "The password must mix letters with numbers or symbols";
  return null;
}

export function useRegions() {
  return useQuery({
    queryKey: ["companies", "regions"],
    queryFn: () => api.get<{ items: Region[]; default: string }>("/companies/regions"),
    staleTime: Infinity,
  });
}

/* ---------------------------------------------------------------- layout helpers */
export function FormSection({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <section className="space-y-4 border-t border-border pt-5 first:border-t-0 first:pt-0">
      <div>
        <h3 className="text-[0.875rem] font-medium">{title}</h3>
        {description && <p className="mt-0.5 text-[0.8125rem] leading-5 text-muted-foreground">{description}</p>}
      </div>
      {children}
    </section>
  );
}

function Field({ id, label, hint, children, className }: { id: string; label: string; hint?: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn("min-w-0", className)}>
      <Label htmlFor={id} hint={hint}>{label}</Label>
      {children}
    </div>
  );
}

/* ---------------------------------------------------------------- the company's own fields */
export function CompanyBasics({ form, set, autoFocus }: { form: ProfileForm; set: (patch: Partial<ProfileForm>) => void; autoFocus?: boolean }) {
  const id = useId();
  const regions = useRegions();
  const options = (regions.data?.items ?? [{ code: DEFAULT_REGION, country: "United Arab Emirates", currency: "AED" }])
    .map((r) => ({ value: r.code, label: `${r.country} · ${r.currency}` }));
  return (
    <div className="grid gap-4">
      <Field id={`${id}-name`} label="Company name" hint="(2 to 120 characters)">
        <Input id={`${id}-name`} value={form.name} maxLength={120} autoFocus={autoFocus} autoComplete="off"
          placeholder="Acme Engineering" onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <Field id={`${id}-region`} label="Region / Currency">
        <Select id={`${id}-region`} value={form.region} options={options} onChange={(region) => set({ region })}
          disabled={regions.isLoading} />
      </Field>
    </div>
  );
}

export function ProfileFields({ form, set }: { form: ProfileForm; set: (patch: Partial<ProfileForm>) => void }) {
  const id = useId();
  const swatch = normalHex(form.brand_color);
  const input = (key: keyof ProfileForm, label: string, props: { placeholder?: string; maxLength: number; type?: string; inputMode?: "email" | "tel" | "url"; className?: string; autoComplete?: string }) => (
    <Field id={`${id}-${key}`} label={label} className={props.className}>
      <Input id={`${id}-${key}`} value={form[key]} maxLength={props.maxLength} type={props.type ?? "text"} inputMode={props.inputMode}
        placeholder={props.placeholder} autoComplete={props.autoComplete ?? "off"} onChange={(e) => set({ [key]: e.target.value })} />
    </Field>
  );
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {input("legal_name", "Legal name", { placeholder: "Acme Engineering LLC", maxLength: 200 })}
      {input("website", "Website", { placeholder: "https://acme.example.com", maxLength: 300, inputMode: "url" })}
      {input("support_email", "Support e-mail", { placeholder: "support@acme.example.com", maxLength: 200, type: "email", inputMode: "email" })}
      {input("support_phone", "Support phone", { placeholder: "+971 4 555 0100", maxLength: 40, type: "tel", inputMode: "tel" })}
      {input("office_address", "Office address", { placeholder: "Business Bay, Dubai, UAE", maxLength: 300, className: "sm:col-span-2" })}
      {input("vat_number", "VAT / TRN", { placeholder: "100123456700003", maxLength: 40 })}
      <Field id={`${id}-colour`} label="Brand colour">
        <div className="flex gap-2">
          <label className="relative h-9 w-11 shrink-0 cursor-pointer overflow-hidden rounded-lg border border-input shadow-[inset_0_0_0_1px_var(--border)] focus-within:ring-[3px] focus-within:ring-ring"
            title="Pick a colour" style={{ background: swatch ?? undefined }}>
            {!swatch && <span aria-hidden className="absolute inset-0 bg-[linear-gradient(135deg,transparent_46%,var(--border)_46%,var(--border)_54%,transparent_54%)]" />}
            <input type="color" aria-label="Pick the brand colour" value={swatch ?? "#1a3330"} onChange={(e) => set({ brand_color: e.target.value })}
              className="absolute inset-0 h-full w-full cursor-pointer opacity-0" />
          </label>
          <Input id={`${id}-colour`} value={form.brand_color} maxLength={7} placeholder="#1a3330" autoComplete="off" spellCheck={false}
            aria-invalid={!!form.brand_color.trim() && !swatch} onChange={(e) => set({ brand_color: e.target.value })} />
        </div>
      </Field>
      {input("tagline", "Tagline", { placeholder: "Engineering that lasts", maxLength: 160, className: "sm:col-span-2" })}
    </div>
  );
}

/* ---------------------------------------------------------------- logo */
function readLogo(file: File): Promise<{ dataUrl: string; fileName: string }> {
  return new Promise((resolve, reject) => {
    const known = LOGO_TYPES[file.type] || LOGO_EXT.test(file.name);
    if (!known) return reject(new Error("Choose a PNG, JPG, WebP or SVG image"));
    if (file.size === 0) return reject(new Error("The file is empty"));
    if (file.size > LOGO_MAX_BYTES) return reject(new Error("The logo is larger than 2 MB"));
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("The file could not be read"));
    reader.onload = () => {
      let url = String(reader.result ?? "");
      // Some systems report no type for .svg files; the server reads the real type from the bytes anyway.
      if (url.startsWith("data:application/octet-stream;") || url.startsWith("data:;")) url = url.replace(/^data:[^;]*;/, "data:image/svg+xml;");
      resolve({ dataUrl: url, fileName: file.name });
    };
    reader.readAsDataURL(file);
  });
}

/** Pick, drop, preview, replace or remove a logo. `current` is the saved logo's address, if any. */
export function LogoField({ value, onChange, current }: { value: LogoChoice; onChange: (v: LogoChoice) => void; current?: string | null }) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const preview = value.mode === "set" ? value.dataUrl : value.mode === "keep" ? current ?? null : null;
  const take = (file: File | undefined) => {
    if (!file) return;
    setError(null);
    readLogo(file).then((r) => onChange({ mode: "set", ...r }), (e: Error) => setError(e.message));
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    take(e.dataTransfer.files?.[0]);
  };
  return (
    <div onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={onDrop}
      className={cn("rounded-xl border border-dashed border-border p-4 transition-colors", over && "border-primary bg-primary-soft")}>
      <div className="flex items-center gap-4">
        <div className="grid h-16 w-16 shrink-0 place-items-center overflow-hidden rounded-xl bg-sunken shadow-[inset_0_0_0_1px_var(--border)]">
          {preview
            ? <img src={preview} alt="Logo preview" className="h-full w-full object-contain p-1.5" />
            : <Building2 className="h-6 w-6 text-faint" aria-hidden />}
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[0.875rem] font-medium">Company logo</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button type="button" variant="outline" size="sm" onClick={() => input.current?.click()}>
              <Upload className="h-3.5 w-3.5" /> {preview ? "Replace logo" : "Upload logo"}
            </Button>
            {preview && (
              <Button type="button" variant="ghost" size="sm" className="text-destructive"
                onClick={() => { setError(null); onChange(current ? { mode: "remove" } : { mode: "keep" }); }}>
                <Trash2 className="h-3.5 w-3.5" /> Remove
              </Button>
            )}
            {value.mode !== "keep" && current && (
              <Button type="button" variant="ghost" size="sm" onClick={() => { setError(null); onChange({ mode: "keep" }); }}>
                Keep the saved logo
              </Button>
            )}
          </div>
          <p className="mt-2 text-xs leading-5 text-faint">
            PNG, JPG, WebP or SVG, up to 2 MB. A transparent background works best: the logo shows next to the company's name in the app.
          </p>
        </div>
      </div>
      <input ref={input} type="file" className="sr-only" tabIndex={-1} aria-hidden
        accept="image/png,image/jpeg,image/webp,image/svg+xml,.png,.jpg,.jpeg,.webp,.svg"
        onChange={(e) => { take(e.target.files?.[0]); e.target.value = ""; }} />
      <button type="button" onClick={() => input.current?.click()}
        className="mt-3 flex w-full items-center gap-2 border-t border-border pt-3 text-left text-xs text-muted-foreground hover:text-foreground">
        <ImageUp className="h-3.5 w-3.5" aria-hidden />
        {value.mode === "set" ? `${value.fileName}: saved with the company` : value.mode === "remove" ? "The logo will be removed when you save" : "Drag and drop a logo here, or click to browse"}
      </button>
      {error && <p role="alert" className="mt-2 text-xs text-destructive">{error}</p>}
    </div>
  );
}

/** The company's logo, or a plain building tile when it has none. */
export function CompanyLogo({ url, name, className }: { url: string | null | undefined; name: string; className?: string }) {
  const [broken, setBroken] = useState<string | null>(null);
  return (
    <span className={cn("grid h-7 w-7 shrink-0 place-items-center overflow-hidden rounded-lg bg-sunken text-faint shadow-[inset_0_0_0_1px_var(--border)]", className)}>
      {url && broken !== url
        ? <img src={url} alt={`${name} logo`} className="h-full w-full object-contain p-0.5" onError={() => setBroken(url)} />
        : <Building2 className="h-[45%] w-[45%]" aria-hidden />}
    </span>
  );
}
