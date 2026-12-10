/* featureos:multi-smtp@1.0.0 */
// Add or edit a mail server. Saving checks the server first (connect, encrypt, sign in) on the API.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, Eye, EyeOff, Info, Send } from "lucide-react";
import { Button, Dialog, Input, Select, Switch } from "@/components/ui";
import { cn } from "@/lib/utils";
import {
  apiErrors, applyProvider, applyRegion, emptyForm, ENCRYPTION_LABEL, formChanged, formOf, mailApi, mismatchHost,
  payloadOf, portAdvice, validateForm, CLASS_LINE,
  type Encryption, type Failure, type FormErrors, type MailServer, type Provider, type ServerForm,
} from "@/lib/outgoingMail";
import { Field, fieldAria } from "./parts";

const ORDER: (keyof ServerForm)[] = ["name", "provider", "host", "port", "encryption", "username", "password", "fromName", "fromEmail"];

export function ServerFormDialog({ open, editing, providers, development, onClose, onSaved, onTest }: {
  open: boolean;
  editing: MailServer | null;
  providers: Provider[];
  development: boolean;
  onClose: () => void;
  onSaved: (server: MailServer, created: boolean) => void;
  /** Open the test email dialog with these (unsaved) settings. */
  onTest: (form: ServerForm) => void;
}) {
  const initial = useMemo(() => (editing ? formOf(editing, providers) : emptyForm()), [editing, providers]);
  const [form, setForm] = useState<ServerForm>(initial);
  const [touched, setTouched] = useState<Partial<Record<keyof ServerForm, boolean>>>({});
  const [submitted, setSubmitted] = useState(false);
  const [serverErrors, setServerErrors] = useState<FormErrors>({});
  const [summary, setSummary] = useState<string | null>(null);
  const [check, setCheck] = useState<Failure | null>(null);
  const [showPassword, setShowPassword] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);

  useEffect(() => {
    if (!open) return;
    setForm(initial);
    setTouched({});
    setSubmitted(false);
    setServerErrors({});
    setSummary(null);
    setCheck(null);
    setShowPassword(false);
  }, [open, initial]);

  const provider = providers.find((p) => p.id === form.provider);
  const rules = validateForm(form, { editing, development });
  const shown: FormErrors = {};
  for (const k of ORDER) {
    const e = serverErrors[k] ?? ((submitted || touched[k]) ? rules[k] : undefined);
    if (e) shown[k] = e;
  }
  const dirty = formChanged(form, initial);
  // The warning is only rebuilt when its text changes, so pressing its button is never lost to a re-render.
  const suggest = mismatchHost(provider, form.host, form.region);
  const advice = portAdvice(form.port.trim(), form.encryption);

  const save = useMutation({
    mutationFn: () => editing ? mailApi.update(editing.id, payloadOf(form, editing)) : mailApi.create(payloadOf(form)),
    onSuccess: (s) => onSaved(s, !editing),
    onError: (err) => {
      const { fields, summary: sum, check: c } = apiErrors(err);
      setServerErrors(fields);
      setSummary(sum);
      setCheck(c);
      const first = ORDER.find((k) => fields[k]);
      if (first) requestAnimationFrame(() => document.getElementById(`smtp-${first}`)?.focus());
    },
  });

  const set = (patch: Partial<ServerForm>) => {
    setForm((f) => ({ ...f, ...patch }));
    setServerErrors((e) => {
      const next = { ...e };
      for (const k of Object.keys(patch)) delete next[k as keyof ServerForm];
      return next;
    });
    setSummary(null);
    setCheck(null);
  };
  const blur = (k: keyof ServerForm) => () => setTouched((t) => ({ ...t, [k]: true }));

  const submit = () => {
    if (save.isPending) return;
    setSubmitted(true);
    const errs = validateForm(form, { editing, development });
    const first = ORDER.find((k) => errs[k]);
    if (first) {
      const n = Object.keys(errs).length;
      setSummary(n > 1 ? `${n} fields need attention before this server can be saved.` : null);
      requestAnimationFrame(() => document.getElementById(`smtp-${first}`)?.focus());
      return;
    }
    save.mutate();
  };

  const tryClose = () => {
    if (save.isPending) return;
    if (dirty) setConfirmDiscard(true);
    else onClose();
  };

  const encryptionOptions = (["STARTTLS", "SSL_TLS", "NONE"] as Encryption[])
    .filter((e) => e !== "NONE" || development || form.encryption === "NONE")
    .map((value) => ({ value, label: ENCRYPTION_LABEL[value] }));
  const passwordHelp = editing?.hasPassword && form.username.trim() === (editing.username ?? "") && form.host.trim().toLowerCase() === editing.host
    ? "A password is stored. Leave blank to keep it." : undefined;

  return (
    <>
      <Dialog open={open} onClose={tryClose} medium
        title={editing ? `Edit ${editing.name}` : "Add SMTP server"}
        description="Saving connects to the server and signs in first; no email is sent. The password is stored encrypted and never shown again."
        footer={<>
          <Button variant="ghost" className="mr-auto max-sm:w-full" disabled={save.isPending} onClick={() => {
            // A test sends one real email with what is in the form; it cannot use a stored password.
            const errs = validateForm(form, { editing, development, forTest: true });
            const first = ORDER.find((k) => errs[k]);
            if (first) {
              setServerErrors(errs);
              setSummary(Object.keys(errs).length > 1 ? `${Object.keys(errs).length} fields need attention before these settings can be tested.` : null);
              requestAnimationFrame(() => document.getElementById(`smtp-${first}`)?.focus());
              return;
            }
            onTest(form);
          }}><Send className="h-4 w-4" /> Test these settings</Button>
          <Button variant="outline" disabled={save.isPending} onClick={tryClose}>Cancel</Button>
          <Button onClick={submit} disabled={save.isPending} aria-busy={save.isPending}>
            {save.isPending ? "Saving…" : editing ? "Save changes" : "Add server"}
          </Button>
        </>}>
        <form className="space-y-6 text-sm" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          {(summary || check) && (
            <div role="alert" className="rounded-lg bg-destructive-soft px-3.5 py-2.5 text-[0.8125rem] leading-5 text-destructive">
              <p className="flex items-start gap-2 font-medium"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                {check ? "The server could not be checked, so nothing was saved" : summary}</p>
              {check && <p className="mt-1 pl-6 text-foreground [overflow-wrap:anywhere]">{check.reason} <span className="text-muted-foreground">{CLASS_LINE[check.classification]}</span></p>}
            </div>
          )}

          <Section title="The basics">
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
              <Field id="smtp-name" label="Name" error={shown.name} help="Only you see this, e.g. Main relay or Backup">
                <Input autoFocus={!editing} {...fieldAria("smtp-name", shown.name, true)} value={form.name} maxLength={120} autoComplete="off"
                  onChange={(e) => set({ name: e.target.value })} onBlur={blur("name")} />
              </Field>
              <div className="flex h-9 items-center gap-2.5 sm:mb-5.5">
                <Switch checked={form.enabled} onChange={(v) => set({ enabled: v })} label={`Use ${form.name.trim() || "this server"} for sending`} />
                <span className="text-[0.8125rem]">{form.enabled ? "Active" : "Inactive"}</span>
              </div>
            </div>
            {!editing && form.enabled && <p className="-mt-2 text-xs text-faint">A new active server joins the end of the sending order.</p>}
          </Section>

          <Section title="Provider">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="smtp-provider" label="Provider" error={shown.provider}>
                <Select id="smtp-provider" value={form.provider} options={providers.map((p) => ({ value: p.id, label: p.label }))}
                  onChange={(v) => set(applyProvider(form, v, providers))} />
              </Field>
              {provider?.regions?.length ? (
                <Field id="smtp-region" label="Region">
                  <Select id="smtp-region" value={form.region} placeholder="Choose a region"
                    options={provider.regions.map((r) => ({ value: r.value, label: r.label, description: r.host }))}
                    onChange={(v) => set(applyRegion(form, v, providers))} />
                </Field>
              ) : null}
            </div>
            {provider?.notice && (
              <p className="flex items-start gap-2 rounded-lg bg-primary-soft px-3.5 py-2.5 text-[0.8125rem] leading-5 text-foreground">
                <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden /> <span>{provider.notice}</span>
              </p>
            )}
          </Section>

          <Section title="Connection">
            <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_7.5rem]">
              <Field id="smtp-host" label="Host" error={shown.host}>
                <Input {...fieldAria("smtp-host", shown.host)} value={form.host} placeholder="smtp.example.com" spellCheck={false}
                  autoComplete="off" autoCapitalize="none" onChange={(e) => set({ host: e.target.value })} onBlur={blur("host")} />
              </Field>
              <Field id="smtp-port" label="Port" error={shown.port}>
                <Input {...fieldAria("smtp-port", shown.port)} inputMode="numeric" value={form.port}
                  onChange={(e) => set({ port: e.target.value.replace(/\D/g, "").slice(0, 5) })} onBlur={blur("port")} />
              </Field>
            </div>
            {suggest && <Mismatch key={`${provider?.label}|${suggest}`} provider={provider?.label ?? ""} expected={suggest}
              onUse={() => set({ host: suggest })} />}
            {advice && !shown.port && (
              <p className="-mt-2 flex items-center gap-1.5 text-xs text-warning"><AlertTriangle className="h-3.5 w-3.5" aria-hidden /> {advice}</p>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="smtp-encryption" label="Encryption" error={shown.encryption}>
                <Select id="smtp-encryption" value={form.encryption} options={encryptionOptions} onChange={(v) => set({ encryption: v })} />
              </Field>
              <div>
                <p className="mb-1.5 text-[0.8125rem] font-medium">Sign-in method</p>
                <p className="flex h-9 items-center rounded-lg bg-sunken px-3 text-[0.8125rem] text-muted-foreground">Username and password</p>
              </div>
            </div>
          </Section>

          <Section title="Sign-in">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="smtp-username" label="Username" error={shown.username} help={provider?.usernameHint ?? "Leave empty for a relay that needs no sign-in"}>
                <Input {...fieldAria("smtp-username", shown.username, true)} value={form.username} spellCheck={false} autoComplete="off"
                  autoCapitalize="none" onChange={(e) => set({ username: e.target.value })} onBlur={blur("username")} />
              </Field>
              <Field id="smtp-password" label="Password" error={shown.password} help={passwordHelp}>
                <div className="relative">
                  <Input {...fieldAria("smtp-password", shown.password, !!passwordHelp)} type={showPassword ? "text" : "password"}
                    value={form.password} autoComplete="new-password" className="pr-10"
                    placeholder={passwordHelp ? "Stored (not shown)" : ""}
                    onChange={(e) => set({ password: e.target.value })} onBlur={blur("password")} />
                  <Button variant="ghost" size="icon" className="absolute right-0.5 top-0.5 h-8 w-8 text-faint hover:text-foreground"
                    aria-label={showPassword ? "Hide the password" : "Show the password"} aria-pressed={showPassword}
                    disabled={!form.password} onClick={() => setShowPassword((v) => !v)}>
                    {showPassword ? <EyeOff /> : <Eye />}
                  </Button>
                </div>
              </Field>
            </div>
          </Section>

          <Section title="Sender">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="smtp-fromName" label="Sender name" error={shown.fromName}>
                <Input {...fieldAria("smtp-fromName", shown.fromName)} value={form.fromName} maxLength={120}
                  onChange={(e) => set({ fromName: e.target.value })} onBlur={blur("fromName")} />
              </Field>
              <Field id="smtp-fromEmail" label="Sender email" error={shown.fromEmail}>
                <Input {...fieldAria("smtp-fromEmail", shown.fromEmail)} type="email" value={form.fromEmail} spellCheck={false}
                  placeholder="no-reply@yourcompany.com" autoCapitalize="none"
                  onChange={(e) => set({ fromEmail: e.target.value })} onBlur={blur("fromEmail")} />
              </Field>
            </div>
          </Section>
          <button type="submit" hidden aria-hidden tabIndex={-1} />
        </form>
      </Dialog>

      <Dialog open={confirmDiscard} onClose={() => setConfirmDiscard(false)} title="Discard your changes?"
        description="What you typed in this form is not saved."
        footer={<>
          <Button variant="outline" onClick={() => setConfirmDiscard(false)}>Keep editing</Button>
          <Button variant="destructive" onClick={() => { setConfirmDiscard(false); onClose(); }}>Discard</Button>
        </>}>
        <p className="text-sm text-muted-foreground">{editing ? `${editing.name} stays as it was.` : "No server is added."}</p>
      </Dialog>
    </>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <fieldset className="space-y-4">
      <legend className="mb-3 text-[0.8125rem] font-medium text-muted-foreground">{title}</legend>
      {children}
    </fieldset>
  );
}

function Mismatch({ provider, expected, onUse }: { provider: string; expected: string; onUse: () => void }) {
  return (
    <div className={cn("-mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg bg-warning-soft px-3.5 py-2.5 text-[0.8125rem] leading-5")}>
      <p className="min-w-0 flex-[1_1_16rem]">
        {provider} sends through <b className="font-medium">{expected}</b>. This host is something else — the sign-in details below would go to the wrong server.
      </p>
      <Button size="sm" variant="outline" onClick={onUse}>Use {expected}</Button>
    </div>
  );
}
