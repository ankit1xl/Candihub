/* featureos:mail-summary@1.0.0 */
// One Email settings form (My emails, or Default for everyone): what is stored, what is being edited, and saving.
// The page holds both, so switching to Sent emails and back keeps unsaved changes.
import { useCallback, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ApiError } from "@/lib/api";
import {
  EMAIL_KEYS, emailSettingsApi, type DefaultSettings, type EmailKind, type EmailSettings, type ImportantKind,
} from "@/lib/emailSettings";
import { browserZone } from "@/lib/emailSchedule";
import { formFrom, isDirty, toSave, type FormState } from "@/lib/emailSettingsForm";

export type Scope = "me" | "default";

export interface EmailFormController {
  scope: Scope;
  /** True until the first answer (or while retrying after an error). */
  loading: boolean;
  error: unknown;
  retry: () => void;
  /** The kinds' names, descriptions, groups and rules, as the server sent them. */
  metas: EmailKind[];
  important: ImportantKind[];
  email: string;
  product: string | null;
  peopleOnDefault: number;
  form: FormState | null;
  update: (fn: (f: FormState) => FormState) => void;
  dirty: boolean;
  discard: () => void;
  save: () => void;
  saving: boolean;
  saveError: string | null;
}

type Data = EmailSettings | DefaultSettings;
interface Held { data: Data; base: FormState; form: FormState }

const zoneOf = (data: Data, scope: Scope) => data.timeZone ?? (scope === "me" ? browserZone() : "UTC");
const formOf = (data: Data, scope: Scope) => formFrom(data.kinds, zoneOf(data, scope));

export function useEmailForm(scope: Scope, enabled: boolean): EmailFormController {
  const qc = useQueryClient();
  const key = scope === "me" ? EMAIL_KEYS.settings : EMAIL_KEYS.defaults;
  const query = useQuery<Data>({
    queryKey: key,
    queryFn: scope === "me" ? emailSettingsApi.get : emailSettingsApi.getDefault,
    enabled,
    // A refetch never replaces what someone is editing (see below), so it may run as usual.
    refetchOnWindowFocus: false,
  });
  const [held, setHeld] = useState<Held | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  // New data from the server replaces the form only while nothing is being edited (adjusting state while rendering).
  if (query.data && held?.data !== query.data && (!held || !isDirty(held.base, held.form))) {
    const f = formOf(query.data, scope);
    setHeld({ data: query.data, base: f, form: f });
  }

  const update = useCallback((fn: (f: FormState) => FormState) => {
    setSaveError(null);
    setHeld((h) => (h ? { ...h, form: fn(h.form) } : h));
  }, []);

  const discard = useCallback(() => {
    setSaveError(null);
    setHeld((h) => (h ? { ...h, form: h.base } : h));
  }, []);

  const mutation = useMutation({
    mutationFn: (f: FormState) => (scope === "me" ? emailSettingsApi.save(toSave(f)) : emailSettingsApi.saveDefault(toSave(f))),
    onSuccess: (saved: Data) => {
      // Show what is stored now (last save wins when another tab saved meanwhile).
      const f = formOf(saved, scope);
      setHeld({ data: saved, base: f, form: f });
      qc.setQueryData(key, saved);
      setSaveError(null);
      toast.success("Saved. Used from the next email.");
    },
    onError: (e) => {
      const known = e instanceof ApiError && (e.status === 409 || e.status === 422) && e.message;
      setSaveError(known ? `Could not save. ${e.message}` : "Could not save. Try again.");
    },
  });

  const dirty = !!held && isDirty(held.base, held.form);
  const save = useCallback(() => {
    if (held && !mutation.isPending) mutation.mutate(held.form);
  }, [held, mutation]);

  const data = held?.data ?? query.data;
  return {
    scope,
    loading: !held && (query.isPending || query.isFetching),
    error: held ? null : query.error,
    retry: () => void query.refetch(),
    metas: data?.kinds ?? [],
    important: data && "important" in data ? data.important : [],
    email: data && "email" in data ? data.email : "",
    product: data?.product ?? null,
    peopleOnDefault: data && "peopleOnDefault" in data ? data.peopleOnDefault : 0,
    form: held?.form ?? null,
    update,
    dirty,
    discard,
    save,
    saving: mutation.isPending,
    saveError,
  };
}
