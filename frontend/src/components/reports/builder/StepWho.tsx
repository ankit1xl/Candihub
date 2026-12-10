/* featureos:scheduled-reports-module@1.0.10 */
// Step 2, Who gets it (part 10): addresses typed, pasted in bulk and removed; team members one press away. A typed
// address left behind is still added when the box loses focus (Validation → Recipients); text without an @ is a search
// of the team, not an address.
import { useRef, useState, type ClipboardEvent, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { LIMITS, reportKeys, reportsApi, type ReportDefinition, type ReportOptions } from "@/lib/reports";
import { addAddresses, addMessages, outsideWarning } from "@/lib/reportsForm";
import { FieldError, Note, useDebounced } from "../common";

export function StepWho({ def, update, options, errors }: {
  def: ReportDefinition;
  update: (fn: (d: ReportDefinition) => ReportDefinition) => void;
  options: ReportOptions;
  errors: Record<string, string>;
}) {
  const [text, setText] = useState("");
  const [messages, setMessages] = useState<string[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const q = useDebounced(text.trim(), 250);
  const team = useQuery({ queryKey: reportKeys.recipients(q), queryFn: () => reportsApi.recipients(q), staleTime: 30_000 });
  const known = team.data?.items ?? [];
  const have = new Set(def.recipients.map((r) => r.address));
  const suggestions = known.filter((k) => !have.has(k.address.toLowerCase())).slice(0, 8);

  const add = (raw: string) => {
    if (!raw.trim()) return;
    const r = addAddresses(def.recipients, raw, known);
    if (r.added.length) update((d) => ({ ...d, recipients: r.recipients }));
    setMessages(addMessages(r));
    // What could not be added stays in the box to be corrected; the rest is cleared.
    setText(r.bad.join(" "));
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" || e.key === "," || e.key === ";") {
      e.preventDefault();
      add(text);
    } else if (e.key === "Backspace" && !text && def.recipients.length) {
      const last = def.recipients[def.recipients.length - 1]!;
      update((d) => ({ ...d, recipients: d.recipients.slice(0, -1) }));
      setMessages([`Removed <${last.address}>.`]);
    }
  };
  const onPaste = (e: ClipboardEvent<HTMLInputElement>) => {
    const pasted = e.clipboardData.getData("text");
    if (/[\s,;]/.test(pasted.trim())) {
      e.preventDefault();
      add(`${text} ${pasted}`);
    }
  };
  const remove = (address: string) => {
    update((d) => ({ ...d, recipients: d.recipients.filter((r) => r.address !== address) }));
    setMessages([]);
    input.current?.focus();
  };

  const listError = errors.recipients ?? Object.entries(errors).find(([k]) => k.startsWith("recipients."))?.[1];
  const warning = outsideWarning(def, options);
  return (
    <>
      <div>
        <label htmlFor="rp-recipients" className="mb-2 block text-[0.8125rem] font-medium">Email addresses</label>
        <div className="rp-chipbox" aria-invalid={!!listError} onClick={() => input.current?.focus()}>
          {def.recipients.map((r, i) => (
            <span key={r.address} className="rp-chip" data-outside={r.user_id === null || undefined} data-bad={!!errors[`recipients.${i}`] || undefined}
              title={r.user_id === null ? "Not an account of this workspace" : r.name ?? undefined}>
              <span>{r.name ? `${r.name} · ${r.address}` : r.address}</span>
              <button type="button" aria-label={`Remove ${r.address}`} onClick={(e) => { e.stopPropagation(); remove(r.address); }}>
                <X className="h-3.5 w-3.5" aria-hidden />
              </button>
            </span>
          ))}
          <input
            ref={input}
            id="rp-recipients"
            type="text"
            inputMode="email"
            autoComplete="off"
            spellCheck={false}
            value={text}
            placeholder={def.recipients.length ? "Add another address" : "name@company.com, or paste a list"}
            aria-describedby="rp-rcp-hint rp-rcp-err rp-rcp-msg"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKeyDown}
            onPaste={onPaste}
            onBlur={() => text.includes("@") && add(text)}
          />
        </div>
        <p id="rp-rcp-hint" className="mt-1.5 text-[0.8125rem] leading-5 text-muted-foreground">
          {def.recipients.length} of at most {LIMITS.recipients} addresses. Press Enter or a comma to add one; paste a list to add many.
          Anyone can get it, with or without an account; each email has its own stop link.
        </p>
        <div id="rp-rcp-msg" aria-live="polite">
          {messages.map((m) => <FieldError key={m} text={m} />)}
        </div>
        <FieldError id="rp-rcp-err" text={listError} />
      </div>

      <div>
        <p className="mb-2 text-[0.8125rem] font-medium">Add from your team</p>
        {team.isError && !team.data ? (
          <p className="text-[0.8125rem] text-muted-foreground">
            Could not load your team. <button type="button" className="rp-linkbtn" onClick={() => team.refetch()}>Try again</button>
          </p>
        ) : suggestions.length === 0 ? (
          <p className="text-[0.8125rem] text-muted-foreground">
            {team.isPending ? "Loading your team…" : q ? `Nobody on your team matches “${q}”.` : "Everyone on your team is on the list."}
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {suggestions.map((k) => (
              <button key={k.user_id} type="button"
                className="rp-target inline-flex max-w-full items-center gap-1.5 rounded-full px-3 py-1 text-[0.8125rem] shadow-raise transition-colors hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                aria-label={`Add ${k.name}, ${k.address}`}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => { add(k.address); setText(""); }}>
                <Plus className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden />
                <span className="truncate">{k.name}</span>
              </button>
            ))}
          </div>
        )}
        <p className="mt-1.5 text-[0.8125rem] leading-5 text-muted-foreground">Typing in the box above also searches your team.</p>
      </div>

      {warning && <Note tone="warning">{warning}</Note>}
    </>
  );
}
