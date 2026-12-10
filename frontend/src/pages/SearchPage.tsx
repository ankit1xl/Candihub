/* featureos:global-header@1.0.0 */
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ArrowRight, Filter, Lock, Search, SearchX, X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { roleLabel, useAuth } from "@/lib/auth";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { firstMatch, type FacetValue, type SearchPageResponse } from "@/lib/searchUtil";
import { cn } from "@/lib/utils";
import { Badge, Button, EmptyState, Input, Label, PageHeader, Select } from "@/components/ui";
import { Highlight, MODULE_ICON } from "@/components/SearchPalette";

const FACETS = [
  { key: "module", title: "Module" },
  { key: "type", title: "Type" },
  { key: "status", title: "Status" },
] as const;
type FacetKey = (typeof FACETS)[number]["key"];

const DATE_OPTIONS = [
  { value: "", label: "Any time" },
  { value: "7", label: "Last 7 days" },
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
  { value: "custom", label: "Custom…" },
] as const;
type DateRange = (typeof DATE_OPTIONS)[number]["value"];

const SORT_OPTIONS = [
  { value: "relevance", label: "Most relevant" },
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
] as const;
type Sort = (typeof SORT_OPTIONS)[number]["value"];

const STATUS_TONE: Record<string, "neutral" | "primary" | "success" | "warning" | "danger"> = {
  Active: "success", Ready: "success", Archived: "neutral", Deactivated: "neutral", Failed: "danger", "Needs review": "warning",
  Draft: "neutral", "Extracting requirements": "primary", "Preparing search": "primary",
};

const today = () => new Date().toISOString().slice(0, 10);

/** The full results page: filters, sort and paging live in the URL, so a filtered search can be shared. */
export default function SearchPage() {
  const [params, setParams] = useSearchParams();
  const { user } = useAuth();
  const [sheet, setSheet] = useState(false);
  const q = (params.get("q") ?? "").trim().slice(0, 200);
  const selected: Record<FacetKey, string[]> = { module: params.getAll("module"), type: params.getAll("type"), status: params.getAll("status") };
  const date = (DATE_OPTIONS.some((o) => o.value === params.get("date")) ? params.get("date") : "") as DateRange;
  const from = params.get("from") ?? "";
  const to = params.get("to") ?? "";
  const sort = (SORT_OPTIONS.some((o) => o.value === params.get("sort")) ? params.get("sort") : "relevance") as Sort;
  const pagesWanted = Math.max(1, Math.min(50, parseInt(params.get("page") ?? "1", 10) || 1));
  const customReady = date !== "custom" || (!!from && !!to);

  const base = useMemo(() => {
    const p = new URLSearchParams({ q });
    for (const f of FACETS) for (const v of selected[f.key]) p.append(f.key, v);
    if (date && customReady) p.set("date", date);
    if (date === "custom" && customReady) {
      p.set("from", from);
      p.set("to", to);
    }
    if (sort !== "relevance") p.set("sort", sort);
    return p.toString();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params]);

  const results = useInfiniteQuery({
    queryKey: ["search-page", base],
    queryFn: ({ pageParam }) => api.get<SearchPageResponse>(`/search?${base}&page=${pageParam}`),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page * last.pageSize < last.total ? last.page + 1 : undefined),
    enabled: !!q,
    retry: false,
  });
  const pages = results.data?.pages ?? [];
  const first = pages[0];
  const items = pages.flatMap((p) => p.items);
  const err = results.error;
  // While a search is loading or has failed, the filter rail keeps the last lists it showed, so a filter can still
  // be unticked.
  const lastFacets = useRef<SearchPageResponse["facets"] | null>(null);
  if (first) lastFacets.current = first.facets;
  const facets = first?.facets ?? lastFacets.current;

  // A shared link may say page=3: load that many pages.
  useEffect(() => {
    if (results.hasNextPage && !results.isFetchingNextPage && pages.length > 0 && pages.length < pagesWanted) results.fetchNextPage();
  }, [results, pages.length, pagesWanted]);

  // Bad values are dropped and the page reloads with the rest.
  useEffect(() => {
    if (!(err instanceof ApiError) || err.status !== 422 || !q) return;
    const next = new URLSearchParams(params);
    ["date", "from", "to", "sort", "page"].forEach((k) => next.delete(k));
    if (next.toString() !== params.toString()) setParams(next, { replace: true });
  }, [err, params, q, setParams]);

  const change = (mutate: (p: URLSearchParams) => void) => {
    const next = new URLSearchParams(params);
    mutate(next);
    next.delete("page"); // a new filter starts from the first page
    setParams(next, { replace: true });
  };
  const toggle = (key: FacetKey, value: string) =>
    change((p) => {
      const cur = p.getAll(key);
      p.delete(key);
      for (const v of cur.includes(value) ? cur.filter((x) => x !== value) : [...cur, value]) p.append(key, v);
    });
  const clearAll = () => change((p) => ["module", "type", "status", "date", "from", "to"].forEach((k) => p.delete(k)));
  const activeCount = FACETS.reduce((n, f) => n + selected[f.key].length, 0) + (date ? 1 : 0);
  const moduleLabel = (v: string) => facets?.module.find((f) => f.value === v)?.label ?? v;

  if (!q) {
    return (
      <>
        <PageHeader title="Search results" description="Search candidates, jobs and pages from the search button at the top of every page" />
        <EmptyState icon={<Search />} title="Type something to search for" description="Press Ctrl K, or /, to search from anywhere." />
      </>
    );
  }

  const filters = (
    <div className="flex flex-col gap-6">
      {FACETS.map((f) => {
        const known: FacetValue[] = facets?.[f.key] ?? [];
        // A ticked value always stays listed, even before the counts arrive
        const values: FacetValue[] = [...known, ...selected[f.key].filter((v) => !known.some((k) => k.value === v)).map((v) => ({ value: v, count: 0 }))];
        return (
          <div key={f.key}>
            <h3 id={`f-${f.key}`} className="mb-2 text-xs text-faint">{f.title}</h3>
            {values.length === 0 ? (
              <p className="text-xs text-faint">{facets ? "Nothing to filter" : "Loading…"}</p>
            ) : (
              <ul aria-labelledby={`f-${f.key}`} className="flex flex-col gap-0.5">
                {values.map((v) => {
                  const on = selected[f.key].includes(v.value);
                  return (
                    <li key={v.value}>
                      <label className="flex min-h-8 cursor-pointer items-center gap-2.5 rounded-lg px-2 text-[0.8125rem] transition-colors hover:bg-hover pointer-coarse:min-h-10">
                        <input type="checkbox" name={f.key} value={v.value} checked={on} onChange={() => toggle(f.key, v.value)} />
                        <span className={cn("min-w-0 flex-1 truncate", on ? "text-foreground" : "text-muted-foreground")}>{v.label ?? v.value}</span>
                        {first && <span className="tabular text-xs text-faint">{v.count}</span>}
                      </label>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        );
      })}
      <div>
        <h3 className="mb-2 text-xs text-faint">Updated</h3>
        <Select
          className="w-full"
          value={date}
          onChange={(v) => change((p) => {
            if (v) p.set("date", v);
            else p.delete("date");
            if (v !== "custom") {
              p.delete("from");
              p.delete("to");
            }
          })}
          options={DATE_OPTIONS}
          aria-label="Date range"
        />
        {date === "custom" && (
          <div className="mt-3 grid gap-3">
            <div>
              <Label htmlFor="facet-from">From</Label>
              <Input id="facet-from" type="date" name="from" max={to || today()} value={from} onChange={(e) => change((p) => (e.target.value ? p.set("from", e.target.value) : p.delete("from")))} />
            </div>
            <div>
              <Label htmlFor="facet-to">To</Label>
              <Input id="facet-to" type="date" name="to" min={from || undefined} max={today()} value={to} onChange={(e) => change((p) => (e.target.value ? p.set("to", e.target.value) : p.delete("to")))} />
            </div>
            {from && to && to < from && <p className="text-xs text-destructive">The To date cannot be before the From date</p>}
          </div>
        )}
      </div>
      <Button variant="outline" size="sm" className="w-full" onClick={clearAll} disabled={activeCount === 0}>Clear all filters</Button>
    </div>
  );

  const limited = err instanceof ApiError && err.status === 429;
  const failed = !!err && !limited && !(err instanceof ApiError && err.status === 422);
  const loading = results.isPending && !!q;
  const total = first?.total ?? 0;

  return (
    <>
      <PageHeader
        title="Search results"
        description={<>Showing everything matching <b className="font-medium text-foreground">{q}</b> across every module you can see.</>}
      />
      <div className="grid gap-8 min-[900px]:grid-cols-[14.5rem_minmax(0,1fr)]">
        <aside aria-label="Filter results" className="hidden min-[900px]:block">{filters}</aside>

        <div className="min-w-0">
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <Button variant="outline" size="sm" className="min-[900px]:hidden" onClick={() => setSheet(true)}>
              <Filter /> Filters ({activeCount})
            </Button>
            <p className="order-first w-full text-[0.8125rem] text-muted-foreground min-[900px]:order-none min-[900px]:w-auto min-[900px]:min-w-0 min-[900px]:flex-1" aria-live="polite">
              {first ? <><b className="tabular font-medium text-foreground">{total.toLocaleString()}</b> result{total === 1 ? "" : "s"} for “{q}”</> : loading ? "Searching…" : null}
            </p>
            <Select className="ml-auto w-40" size="sm" value={sort} onChange={(v) => change((p) => (v === "relevance" ? p.delete("sort") : p.set("sort", v)))} options={SORT_OPTIONS} aria-label="Sort results" />
          </div>

          {activeCount > 0 && (
            <div className="mb-3 flex flex-wrap gap-1.5">
              {FACETS.flatMap((f) => selected[f.key].map((v) => (
                <span key={`${f.key}:${v}`} className="inline-flex h-7 items-center gap-1 rounded-full bg-[var(--acc-soft)] pl-3 pr-1 text-xs text-[var(--acc-ink)] shadow-[inset_0_0_0_1px_var(--acc-line)]">
                  {f.title}: {f.key === "module" ? moduleLabel(v) : v}
                  <button type="button" aria-label={`Remove filter ${f.title} is ${f.key === "module" ? moduleLabel(v) : v}`} onClick={() => toggle(f.key, v)} className="grid h-5 w-5 place-items-center rounded-full hover:bg-[var(--acc-line)]">
                    <X className="h-3 w-3" />
                  </button>
                </span>
              )))}
              {date && (
                <span className="inline-flex h-7 items-center gap-1 rounded-full bg-[var(--acc-soft)] pl-3 pr-1 text-xs text-[var(--acc-ink)] shadow-[inset_0_0_0_1px_var(--acc-line)]">
                  Updated: {date === "custom" ? `${from || "…"} to ${to || "…"}` : DATE_OPTIONS.find((o) => o.value === date)?.label}
                  <button type="button" aria-label="Remove filter Updated" onClick={() => change((p) => ["date", "from", "to"].forEach((k) => p.delete(k)))} className="grid h-5 w-5 place-items-center rounded-full hover:bg-[var(--acc-line)]">
                    <X className="h-3 w-3" />
                  </button>
                </span>
              )}
            </div>
          )}

          {first && first.withheld > 0 && (
            <div role="status" className="mb-3 flex items-start gap-2.5 rounded-xl bg-sunken px-3.5 py-2.5 text-[0.8125rem] text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
              <Lock className="mt-0.5 h-4 w-4 shrink-0 text-faint" />
              <span>
                {first.withheld} more record{first.withheld === 1 ? " matches" : "s match"} but {first.withheld === 1 ? "is" : "are"} hidden by your role ({roleLabel(user?.role)}). Ask your company's developer if you need {first.withheld === 1 ? "it" : "them"}.
              </span>
            </div>
          )}

          {limited && <p role="status" className="mb-3 text-[0.8125rem] text-warning">Too many searches. Try again in a few seconds.</p>}

          {loading ? (
            <ul aria-hidden className="divide-y divide-border">
              {[0, 1, 2, 3].map((i) => (
                <li key={i} className="flex gap-3 py-3.5">
                  <span className="skeleton h-9 w-9 shrink-0 rounded-[10px]" />
                  <span className="flex flex-1 flex-col gap-2">
                    <span className="skeleton h-3.5 w-1/3 rounded" />
                    <span className="skeleton h-3 w-2/3 rounded" />
                    <span className="skeleton h-3 w-1/4 rounded" />
                  </span>
                </li>
              ))}
            </ul>
          ) : failed ? (
            <EmptyState
              icon={<SearchX />}
              title="Search is unavailable"
              description="The search service did not answer. Your data is safe: only search is affected."
              action={<Button onClick={() => results.refetch()}>Try again</Button>}
            />
          ) : first && items.length === 0 ? (
            <div className="flex flex-col items-center px-6 py-12 text-center">
              <div className="mb-4 grid h-11 w-11 place-items-center rounded-xl bg-panel text-muted-foreground shadow-raise"><Search className="h-5 w-5" /></div>
              <h3 className="text-[0.9375rem] font-medium">Nothing matches “{q}”</h3>
              <p className="mt-1 max-w-md text-[0.8125rem] text-muted-foreground">Search looks at names, references, email addresses and titles, not at the contents of CVs or files.</p>
              <ul className="mt-4 list-disc space-y-1 pl-5 text-left text-[0.8125rem] text-muted-foreground">
                <li>Check the spelling, or try fewer words.</li>
                <li>Clear a filter: filters narrow the search further.</li>
                <li>References work in full, for example <span className="font-mono">#1042</span>.</li>
              </ul>
              {activeCount > 0 && <Button variant="outline" size="sm" className="mt-5" onClick={clearAll}>Clear all filters</Button>}
            </div>
          ) : (
            <>
              <ul className="divide-y divide-border">
                {items.map((it, i) => {
                  const Icon = MODULE_ICON[it.module] ?? ArrowRight;
                  return (
                    <li key={`${it.module}:${it.id}`} className="rise flex items-start gap-3 py-3.5" style={{ ["--i" as string]: i % 8 }}>
                      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-muted text-muted-foreground"><Icon className="h-4 w-4" /></span>
                      <span className="min-w-0 flex-1">
                        <Link to={it.href} className="block truncate text-sm font-medium text-foreground hover:text-primary hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
                          <Highlight text={it.title} q={q} />
                        </Link>
                        {it.sub && <span className="mt-0.5 block truncate text-xs text-muted-foreground">{firstMatch(it.sub, q) ? <Highlight text={it.sub} q={q} /> : it.sub}</span>}
                        <span className="mt-1 block text-xs text-faint">{moduleLabel(it.module)} · {it.type} · <span className="font-mono">{it.id}</span></span>
                      </span>
                      <span className="flex shrink-0 flex-col items-end gap-1.5">
                        {it.status && <Badge tone={STATUS_TONE[it.status] ?? "neutral"}>{it.status}</Badge>}
                        <time dateTime={it.date} className="text-xs text-faint">{new Date(it.date).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}</time>
                      </span>
                    </li>
                  );
                })}
              </ul>
              {results.hasNextPage && (
                <div className="mt-4 flex justify-center">
                  <Button
                    variant="outline"
                    size="sm"
                    loading={results.isFetchingNextPage}
                    onClick={() => {
                      results.fetchNextPage();
                      const next = new URLSearchParams(params);
                      next.set("page", String(pages.length + 1));
                      setParams(next, { replace: true });
                    }}
                  >
                    Show {Math.min(first!.pageSize, total - items.length)} more of {total.toLocaleString()}
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {sheet && <FilterSheet onClose={() => setSheet(false)} count={activeCount}>{filters}</FilterSheet>}
    </>
  );
}

function FilterSheet({ onClose, count, children }: { onClose: () => void; count: number; children: React.ReactNode }) {
  useEscape(true, ESC_RANK.dialog, onClose);
  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);
  return (
    <div className="fixed inset-0 z-[55] min-[900px]:hidden">
      <div className="anim-fade absolute inset-0 bg-[var(--scrim)] backdrop-blur-[2px]" onClick={onClose} aria-hidden />
      <div role="dialog" aria-modal="true" aria-label="Filters" className="gh-sheet absolute inset-x-0 bottom-0 flex max-h-[85vh] flex-col rounded-t-2xl bg-panel shadow-pop">
        <div className="flex items-center justify-between border-b border-border px-5 py-3">
          <p className="text-base font-medium">Filters{count ? ` (${count})` : ""}</p>
          <button type="button" onClick={onClose} aria-label="Close filters" className="grid h-10 w-10 place-items-center rounded-lg text-faint hover:bg-hover hover:text-foreground">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="overflow-y-auto px-5 py-4">{children}</div>
        <div className="border-t border-border px-5 py-3">
          <Button className="w-full" onClick={onClose}>Show results</Button>
        </div>
      </div>
    </div>
  );
}
