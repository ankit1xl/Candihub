/* featureos:scheduled-reports-module@1.0.10 */
// Step 1, question A, "Chosen companies" (part 155): the chosen companies, and per company All people (live) or ticked
// people (a fixed list). The super admin picks from every company; a developer's report is its own company.
import { useEffect, useMemo, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Building2, Search, Trash2, Users } from "lucide-react";
import { Badge, Button, Dialog, Input, Skeleton } from "@/components/ui";
import { LIMITS, reportKeys, reportsApi, type CompanyChoice as Choice, type CompanyPick, type ReportOptions } from "@/lib/reports";
import { pickedPeople } from "@/lib/reportsForm";
import { roleLabel } from "@/lib/auth";
import { formatDate } from "@/lib/utils";
import { FieldError, useDebounced } from "../common";

export function CompanyChoices({ companies, onChange, options, errors }: {
  companies: Choice[];
  onChange: (c: Choice[]) => void;
  options: ReportOptions;
  errors: { companies?: string; people?: string };
}) {
  const developer = options.role === "developer";
  // Names for the chosen ids: the whole list the person can choose from (a developer: its own company).
  const all = useQuery({ queryKey: reportKeys.companies("*all"), queryFn: () => reportsApi.companies("", 500), staleTime: 60_000 });
  const byId = useMemo(() => new Map((all.data?.items ?? []).map((c) => [c.id, c])), [all.data]);
  const complete = !!all.data && all.data.items.length >= all.data.total;
  const [picking, setPicking] = useState(false);
  const [people, setPeople] = useState<number | null>(null);

  const nameOf = (id: number) => {
    if (developer && options.own_company?.id === id) return options.own_company.name;
    const c = byId.get(id);
    if (c) return c.name;
    return complete ? "A company that no longer exists (left out when sent)" : "…";
  };
  const picked = pickedPeople(companies);

  return (
    <div id="rp-companies" className="space-y-3" tabIndex={-1}>
      {companies.length > 0 && (
        <ul className="divide-y divide-border overflow-hidden rounded-xl shadow-raise" aria-label="Chosen companies">
          {companies.map((c) => {
            const info = byId.get(c.id);
            return (
              <li key={c.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5">
                <Building2 className="h-4 w-4 shrink-0 text-faint" aria-hidden />
                <span className="min-w-0 flex-[1_1_10rem]">
                  <span className="block text-sm font-medium [overflow-wrap:anywhere]">{nameOf(c.id)}</span>
                  <span className="block text-[0.8125rem] leading-5 text-muted-foreground">
                    {c.people === "all"
                      ? `All people${info ? ` (${info.people.toLocaleString("en-US")} now)` : ""}, and anyone who joins later`
                      : `${c.people.length} ${c.people.length === 1 ? "person" : "people"} ticked, a fixed list`}
                  </span>
                </span>
                <Button variant="outline" size="sm" className="rp-target" onClick={() => setPeople(c.id)} aria-label={`Choose people at ${nameOf(c.id)}`}>
                  <Users aria-hidden /> Choose people…
                </Button>
                {!developer && (
                  <Button variant="ghost" size="sm" className="rp-target text-muted-foreground" onClick={() => onChange(companies.filter((x) => x.id !== c.id))} aria-label={`Remove ${nameOf(c.id)}`}>
                    <Trash2 aria-hidden /> Remove
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        {!developer && (
          <Button variant="outline" className="rp-target" onClick={() => setPicking(true)}>
            <Building2 aria-hidden /> {companies.length ? "Add or remove companies…" : "Choose companies…"}
          </Button>
        )}
        <span className="text-[0.8125rem] text-muted-foreground">
          {developer
            ? `A report you make covers ${options.own_company?.name ?? "your company"} only.`
            : `${companies.length} of at most ${LIMITS.companies} companies`}
          {picked > 0 && ` · ${picked} of at most ${LIMITS.pickedPeople} people ticked`}
        </span>
      </div>
      <FieldError id="rp-companies-err" text={errors.companies} />
      <FieldError id="rp-people-err" text={errors.people} />

      <CompaniesDialog open={picking} chosen={companies} onClose={() => setPicking(false)} onApply={(next) => { onChange(next); setPicking(false); }} />
      {people !== null && (
        <PeopleDialog
          companyId={people}
          companyName={nameOf(people)}
          value={companies.find((c) => c.id === people)?.people ?? "all"}
          othersPicked={picked - pickedAt(companies, people)}
          onClose={() => setPeople(null)}
          onApply={(v) => {
            onChange(companies.map((c) => (c.id === people ? { ...c, people: v } : c)));
            setPeople(null);
          }}
        />
      )}
    </div>
  );
}

const pickedAt = (companies: Choice[], id: number) => {
  const c = companies.find((x) => x.id === id);
  return c && c.people !== "all" ? c.people.length : 0;
};

/** A searchable list of companies with tick boxes: name, code, people, products (part 155). */
function CompaniesDialog({ open, chosen, onClose, onApply }: { open: boolean; chosen: Choice[]; onClose: () => void; onApply: (c: Choice[]) => void }) {
  const [text, setText] = useState("");
  const q = useDebounced(text.trim(), 250);
  const [ticked, setTicked] = useState<Choice[]>(chosen);
  useEffect(() => {
    if (open) {
      setTicked(chosen);
      setText("");
    }
    // Opening starts from what is chosen now; typing in the dialog does not reset it.
  }, [open]);
  const list = useQuery({ queryKey: reportKeys.companies(q), queryFn: () => reportsApi.companies(q, 50), enabled: open, placeholderData: keepPreviousData });
  const has = (id: number) => ticked.some((c) => c.id === id);
  const over = ticked.length > LIMITS.companies;
  const flip = (c: CompanyPick) => setTicked((t) => (has(c.id) ? t.filter((x) => x.id !== c.id) : [...t, { id: c.id, people: "all" }]));
  return (
    <Dialog
      open={open}
      onClose={onClose}
      medium
      title="Choose companies"
      description="The report counts only the companies you tick."
      footer={
        <>
          <span className="mr-auto self-center text-[0.8125rem] text-muted-foreground" aria-live="polite">{ticked.length} of at most {LIMITS.companies} chosen</span>
          <Button variant="outline" className="rp-target" onClick={onClose}>Cancel</Button>
          <Button className="rp-target" onClick={() => !over && onApply(ticked)} aria-describedby={over ? "rp-co-over" : undefined}>Done</Button>
        </>
      }
    >
      <div className="relative mb-3">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden />
        <Input type="search" autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder="Search by name or code" aria-label="Search companies" className="rp-target pl-9" />
      </div>
      {over && <FieldError id="rp-co-over" text={`A report covers at most ${LIMITS.companies} companies. Untick ${ticked.length - LIMITS.companies} to go on.`} />}
      {list.isError && !list.data ? (
        <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
          Could not load the companies. <Button variant="outline" size="sm" className="rp-target ml-2" onClick={() => list.refetch()}>Try again</Button>
        </div>
      ) : !list.data ? (
        <div className="space-y-2" aria-busy="true" aria-label="Loading companies">{Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-12" />)}</div>
      ) : list.data.items.length === 0 ? (
        <p className="py-6 text-center text-[0.8125rem] text-muted-foreground">No company matches “{q}”.</p>
      ) : (
        <ul className="divide-y divide-border" aria-label="Companies">
          {list.data.items.map((c) => (
            <li key={c.id}>
              <label className="flex cursor-pointer items-start gap-3 px-1 py-2.5">
                <input type="checkbox" className="mt-0.5" checked={has(c.id)} onChange={() => flip(c)} />
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-center gap-2 text-sm font-medium">
                    <span className="[overflow-wrap:anywhere]">{c.name}</span>
                    {!c.active && <Badge tone="neutral">Switched off</Badge>}
                  </span>
                  <span className="block text-[0.8125rem] leading-5 text-muted-foreground">
                    Code {c.slug} · {c.people.toLocaleString("en-US")} {c.people === 1 ? "person" : "people"} · uses {c.products.join(", ") || "no product yet"}
                  </span>
                </span>
              </label>
            </li>
          ))}
          {list.data.total > list.data.items.length && (
            <li className="py-2.5 text-[0.8125rem] text-muted-foreground">
              Showing {list.data.items.length} of {list.data.total.toLocaleString("en-US")}. Search to find the others.
            </li>
          )}
        </ul>
      )}
    </Dialog>
  );
}

/** All people (stays live) or ticked people (an exact, fixed list), with search, people who left, Tick all shown, Clear. */
function PeopleDialog({ companyId, companyName, value, othersPicked, onClose, onApply }: {
  companyId: number;
  companyName: string;
  value: "all" | number[];
  othersPicked: number;
  onClose: () => void;
  onApply: (v: "all" | number[]) => void;
}) {
  const [mode, setMode] = useState<"all" | "some">(value === "all" ? "all" : "some");
  const [ticked, setTicked] = useState<number[]>(value === "all" ? [] : value);
  const [text, setText] = useState("");
  const [left, setLeft] = useState(false);
  const q = useDebounced(text.trim(), 250);
  const list = useQuery({ queryKey: reportKeys.people(companyId, q, left), queryFn: () => reportsApi.people(companyId, q, left), placeholderData: keepPreviousData });
  const shown = list.data?.items ?? [];
  const total = othersPicked + (mode === "some" ? ticked.length : 0);
  const over = total > LIMITS.pickedPeople;
  const none = mode === "some" && ticked.length === 0;
  const flip = (id: number) => setTicked((t) => (t.includes(id) ? t.filter((x) => x !== id) : [...t, id]));
  return (
    <Dialog
      open
      onClose={onClose}
      medium
      title={`People at ${companyName}`}
      description="Counts that belong to a person follow this choice. The company's own counts, such as CVs received, stay the whole company's."
      footer={
        <>
          <span className="mr-auto self-center text-[0.8125rem] text-muted-foreground" aria-live="polite">
            {mode === "all" ? "Everyone, now and later" : `${ticked.length} ticked`}
          </span>
          <Button variant="outline" className="rp-target" onClick={onClose}>Cancel</Button>
          <Button className="rp-target" onClick={() => !over && !none && onApply(mode === "all" ? "all" : [...ticked].sort((a, b) => a - b))}
            aria-describedby={over || none ? "rp-pp-why" : undefined}>Done</Button>
        </>
      }
    >
      <div className="rp-cards mb-4" role="radiogroup" aria-label="Who is counted">
        <label className="rp-card" data-on={mode === "all"}>
          <input type="radio" name={`pp-${companyId}`} checked={mode === "all"} onChange={() => setMode("all")} />
          <span><b className="block text-sm font-medium">All people</b><span className="block text-[0.8125rem] leading-5 text-muted-foreground">Stays live: someone who joins later is counted too.</span></span>
        </label>
        <label className="rp-card" data-on={mode === "some"}>
          <input type="radio" name={`pp-${companyId}`} checked={mode === "some"} onChange={() => setMode("some")} />
          <span><b className="block text-sm font-medium">Only the people I tick</b><span className="block text-[0.8125rem] leading-5 text-muted-foreground">An exact, fixed list. Someone who leaves stays in it, marked as left.</span></span>
        </label>
      </div>
      {over && <FieldError id="rp-pp-why" text={`A report has at most ${LIMITS.pickedPeople} ticked people across its companies. Untick ${total - LIMITS.pickedPeople} to go on.`} />}
      {!over && none && <FieldError id="rp-pp-why" text="Tick at least one person, or choose All people." />}
      {mode === "some" && (
        <>
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <div className="relative min-w-0 flex-[1_1_14rem]">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden />
              <Input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="Search by name" aria-label="Search people" className="rp-target pl-9" />
            </div>
            <label className="flex items-center gap-2 text-[0.8125rem]">
              <input type="checkbox" checked={left} onChange={(e) => setLeft(e.target.checked)} /> Show people who left
            </label>
          </div>
          <div className="mb-2 flex flex-wrap gap-x-3 text-[0.8125rem]">
            <button type="button" className="rp-linkbtn" disabled={!shown.length} onClick={() => setTicked((t) => [...new Set([...t, ...shown.map((p) => p.id)])])}>Tick all shown</button>
            <button type="button" className="rp-linkbtn" onClick={() => setTicked([])}>Clear</button>
          </div>
          {list.isError && !list.data ? (
            <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-sm text-destructive">
              Could not load the people. <Button variant="outline" size="sm" className="rp-target ml-2" onClick={() => list.refetch()}>Try again</Button>
            </div>
          ) : !list.data ? (
            <div className="space-y-2" aria-busy="true" aria-label="Loading people">{Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-11" />)}</div>
          ) : shown.length === 0 ? (
            <p className="py-6 text-center text-[0.8125rem] text-muted-foreground">{q ? `Nobody matches “${q}”.` : "Nobody here yet."}</p>
          ) : (
            <ul className="divide-y divide-border" aria-label="People">
              {shown.map((p) => (
                <li key={p.id}>
                  <label className="flex cursor-pointer items-start gap-3 px-1 py-2">
                    <input type="checkbox" className="mt-0.5" checked={ticked.includes(p.id)} onChange={() => flip(p.id)} />
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-2 text-sm">
                        <span className="font-medium [overflow-wrap:anywhere]">{p.name}</span>
                        {p.status === "switched_off" && <Badge tone="neutral">Left{p.left_at ? ` on ${formatDate(p.left_at)}` : ""}</Badge>}
                      </span>
                      <span className="block text-[0.8125rem] leading-5 text-muted-foreground">{roleLabel(p.role)} · joined {formatDate(p.joined)}</span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Dialog>
  );
}
