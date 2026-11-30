/* featureos:global-header@1.0.0 */
import { useEffect, useMemo, useRef, useState, type ComponentType, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Briefcase, Clock, Loader2, LogOut, Moon, PanelLeft, Search, SearchX, Sun, UserCog, Users, X, type LucideIcon } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import { clearRecentSearches, loadRecentSearches, pushRecentSearch } from "@/lib/display";
import { useDisplay } from "@/lib/displayContext";
import { ESC_RANK, useEscape } from "@/lib/escape";
import type { NavItem } from "@/lib/routes";
import { firstMatch, MAX_QUERY, score, type PaletteResponse, type SearchModule } from "@/lib/searchUtil";
import { Kbd } from "./ui";

export const MODULE_ICON: Record<string, LucideIcon> = { candidates: Users, jobs: Briefcase, people: UserCog };

interface Row {
  key: string;
  title: string;
  sub: string;
  icon: ComponentType<{ className?: string }>;
  run: () => void;
}

interface Group {
  key: string;
  label: string;
  total: number;
  best: number;
  rows: Row[];
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** Wraps the first match in <mark>, ignoring case and accents. */
export function Highlight({ text, q }: { text: string; q: string }): ReactNode {
  const m = firstMatch(text, q);
  if (!m) return text;
  return (
    <>
      {m[0]}
      <mark className="gh-mark">{m[1]}</mark>
      {m[2]}
    </>
  );
}

const PAGES_SCOPE = { module: "pages", label: "Pages" };
const ACTIONS_SCOPE = { module: "actions", label: "Actions" };

/** Ctrl/⌘ K, "/" or the header's search button: pages, people, candidates and jobs, mounted once at the app root. */
export function SearchPalette({ open, onClose, pages, onToggleSidebar, onSignOut }: {
  open: boolean;
  onClose: () => void;
  pages: NavItem[];
  onToggleSidebar: () => void;
  onSignOut: () => void;
}) {
  const navigate = useNavigate();
  const { display, update } = useDisplay();
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState<{ module: string; label: string } | null>(null);
  const [sel, setSel] = useState(0);
  const [recent, setRecent] = useState<string[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const lastGood = useRef<PaletteResponse | null>(null);
  const q = query.trim();
  const dq = useDebounced(q, 150);
  const serverScope = scope && scope.module !== "pages" && scope.module !== "actions" ? scope.module : null;
  const localOnly = !!scope && !serverScope;

  const modules = useQuery({
    queryKey: ["search-modules"],
    queryFn: () => api.get<SearchModule[]>("/search/modules"),
    enabled: open,
    staleTime: 5 * 60_000,
  });

  const results = useQuery({
    queryKey: ["search-palette", dq, serverScope],
    queryFn: () =>
      api.get<PaletteResponse>(`/search/palette?${new URLSearchParams({ q: dq, ...(serverScope ? { module: serverScope, perGroup: "8" } : {}) })}`),
    enabled: open && !!dq && !localOnly,
    staleTime: 10_000,
    retry: false,
  });
  if (results.data) lastGood.current = results.data;
  const limited = results.error instanceof ApiError && results.error.status === 429;
  // Rate limited: keep showing the last results rather than emptying the list.
  const server = !dq || localOnly ? null : results.data ?? (limited ? lastGood.current : null);
  const failed = !!dq && !localOnly && results.isError && !limited;
  const waiting = !!q && !localOnly && (dq !== q || (results.isFetching && !results.data));

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setScope(null);
    setSel(0);
    setRecent(loadRecentSearches());
    const t = window.setTimeout(() => input.current?.focus(), 10);
    return () => clearTimeout(t);
  }, [open]);

  const go = (to: string) => () => navigate(to);

  const actions: Row[] = useMemo(() => {
    const dark = display.theme === "dark";
    return [
      { key: "a:theme", title: dark ? "Switch to light theme" : "Switch to dark theme", sub: "Display", icon: dark ? Sun : Moon, run: () => update({ theme: dark ? "light" : "dark" }) },
      { key: "a:sidebar", title: "Collapse or expand the sidebar", sub: "Layout", icon: PanelLeft, run: onToggleSidebar },
      { key: "a:signout", title: "Sign out", sub: "Account", icon: LogOut, run: onSignOut },
    ];
  }, [display.theme, update, onToggleSidebar, onSignOut]);

  const pageRows: Row[] = useMemo(
    () => pages.map((p) => ({ key: `p:${p.to}`, title: p.label, sub: p.hint, icon: p.icon, run: () => navigate(p.to) })),
    [pages, navigate],
  );

  const groups: Group[] = useMemo(() => {
    if (!q) return [];
    const out: Group[] = [];
    const local = (key: string, label: string, rows: Row[]) => {
      if (scope && scope.module !== key) return;
      const scored = rows.map((r) => ({ r, s: score(q, r.title, r.sub) })).filter((x) => x.s > 0).sort((a, b) => b.s - a.s);
      if (!scored.length) return;
      const limit = scope ? 8 : 3;
      out.push({ key, label, total: scored.length, best: scored[0]!.s, rows: scored.slice(0, limit).map((x) => x.r) });
    };
    local("pages", "Pages", pageRows);
    local("actions", "Actions", actions);
    for (const g of server?.groups ?? []) {
      const Icon = MODULE_ICON[g.module] ?? ArrowRight;
      const first = g.items[0];
      out.push({
        key: g.module, label: g.label, total: g.total, best: first ? score(q, first.title, first.sub, first.id) : 0,
        rows: g.items.map((it) => ({ key: `${g.module}:${it.id}`, title: it.title, sub: [it.sub, it.status].filter(Boolean).join(" · "), icon: Icon, run: go(it.href) })),
      });
    }
    return out.sort((a, b) => b.best - a.best);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, scope, pageRows, actions, server]);

  // With an empty query: Go to (first four pages) and Quick actions are rows too, so arrows reach them.
  const startGroups: Group[] = useMemo(() => {
    if (q) return [];
    if (scope?.module === "actions") return [{ key: "actions", label: "Quick actions", total: actions.length, best: 0, rows: actions }];
    if (scope?.module === "pages") return [{ key: "pages", label: "Pages", total: pageRows.length, best: 0, rows: pageRows }];
    if (scope) return [];
    return [
      { key: "goto", label: "Go to", total: 4, best: 0, rows: pageRows.slice(0, 4) },
      { key: "quick", label: "Quick actions", total: actions.length, best: 0, rows: actions },
    ];
  }, [q, scope, pageRows, actions]);

  const shown = q ? groups : startGroups;
  const rows = shown.flatMap((g) => g.rows);
  const total = server?.total ?? 0;

  useEffect(() => setSel(0), [q, scope]);
  useEffect(() => {
    if (sel >= rows.length) setSel(Math.max(0, rows.length - 1));
  }, [rows.length, sel]);
  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-idx="${sel}"]`)?.scrollIntoView({ block: "nearest" });
  }, [sel]);

  const close = () => onClose();
  useEscape(open, ESC_RANK.palette, () => {
    if (!query && scope) setScope(null);
    else close();
  });

  if (!open) return null;

  const remember = () => {
    if (q) setRecent(pushRecentSearch(q));
  };
  const openRow = (r: Row | undefined) => {
    if (!r) return;
    remember();
    close();
    r.run();
  };
  const seeAll = () => {
    if (!q) return;
    remember();
    close();
    navigate(`/search?${new URLSearchParams({ q })}`);
  };

  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!rows.length) return;
      const d = e.key === "ArrowDown" ? 1 : -1;
      setSel((s) => (s + d + rows.length) % rows.length); // wraps at both ends
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (rows.length) openRow(rows[sel]);
      else seeAll();
    } else if (e.key === "Backspace" && !query && scope) {
      e.preventDefault();
      setScope(null);
    }
  };

  const chips: { module: string; label: string }[] = [PAGES_SCOPE, ...(modules.data ?? []).map((m) => ({ module: m.module, label: m.label })), ACTIONS_SCOPE];
  let idx = -1;

  return createPortal(
    <div className="fixed inset-0 z-[60]">
      <div className="anim-fade absolute inset-0 bg-[var(--scrim)] backdrop-blur-[2px] max-[620px]:hidden" onClick={close} aria-hidden />
      <div
        id="palette"
        role="dialog"
        aria-modal="true"
        aria-label="Search everything"
        className={cn(
          "anim-pop-in absolute left-1/2 top-[12vh] flex max-h-[76vh] w-[min(40rem,calc(100vw-32px))] -translate-x-1/2 flex-col overflow-hidden rounded-2xl bg-panel shadow-pop",
          "max-[620px]:inset-0 max-[620px]:top-0 max-[620px]:max-h-none max-[620px]:w-full max-[620px]:translate-x-0 max-[620px]:rounded-none",
        )}
      >
        <div className="flex h-13 shrink-0 items-center gap-3 border-b border-border px-4 text-faint">
          {waiting ? <Loader2 className="h-4 w-4 shrink-0 animate-spin" /> : <Search className="h-4 w-4 shrink-0" />}
          <label htmlFor="pal-input" className="sr-only">Search everything</label>
          <input
            id="pal-input"
            ref={input}
            type="search"
            name="q"
            value={query}
            maxLength={MAX_QUERY}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onKey}
            placeholder="Search candidates, jobs, pages…"
            autoComplete="off"
            spellCheck={false}
            role="combobox"
            aria-expanded={rows.length > 0}
            aria-controls="pal-hits"
            aria-autocomplete="list"
            aria-activedescendant={rows[sel] ? `pal-opt-${sel}` : undefined}
            className="h-full min-w-0 flex-1 bg-transparent text-[0.9375rem] text-foreground outline-none placeholder:text-faint [&::-webkit-search-cancel-button]:hidden"
          />
          {scope && (
            <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--acc-soft)] py-0.5 pl-2.5 pr-1 text-xs text-[var(--acc-ink)] shadow-[inset_0_0_0_1px_var(--acc-line)]">
              {scope.label} only
              <button type="button" aria-label="Search everything again" onClick={() => { setScope(null); input.current?.focus(); }} className="grid h-4.5 w-4.5 place-items-center rounded-full hover:bg-[var(--acc-line)]">
                <X className="h-3 w-3" />
              </button>
            </span>
          )}
          <button type="button" onClick={close} aria-label="Close search" className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-faint transition-colors hover:bg-hover hover:text-foreground pointer-coarse:h-10 pointer-coarse:w-10">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div ref={list} className="min-h-0 flex-1 overflow-y-auto p-1.5">
          {!q && !scope && (
            <div className="px-2.5 pb-1 pt-2">
              {recent.length > 0 && (
                <>
                  <div className="flex items-center justify-between pb-1.5">
                    <p className="text-xs text-faint">Recent searches</p>
                    <button type="button" onClick={() => { clearRecentSearches(); setRecent([]); input.current?.focus(); }} className="text-xs font-medium text-primary hover:underline">Clear</button>
                  </div>
                  <div className="flex flex-wrap gap-1.5 pb-3">
                    {recent.map((r) => (
                      <button key={r} type="button" onClick={() => { setQuery(r); input.current?.focus(); }} className="inline-flex h-7 max-w-[16rem] items-center gap-1.5 rounded-full bg-sunken px-2.5 text-xs text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)] transition-colors hover:text-foreground">
                        <Clock className="h-3.5 w-3.5 shrink-0 text-faint" />
                        <span className="truncate">{r}</span>
                      </button>
                    ))}
                  </div>
                </>
              )}
              <p className="pb-1.5 text-xs text-faint">Jump to</p>
              <div className="flex flex-wrap gap-1.5 pb-1">
                {chips.map((c) => (
                  <button key={c.module} type="button" onClick={() => { setScope(c); input.current?.focus(); }} className="inline-flex h-7 items-center rounded-full bg-sunken px-3 text-xs text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)] transition-colors hover:text-foreground">
                    {c.label}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div id="pal-hits" role="listbox" aria-label="Search results">
            {shown.map((g) => (
              <div key={g.key} role="group" aria-label={g.label}>
                <p className="flex items-center justify-between px-2.5 pb-1 pt-2.5 text-xs text-faint">
                  <span>{g.label}</span>
                  {q && g.total > g.rows.length && <span className="tabular">{g.rows.length} of {g.total}</span>}
                </p>
                {g.rows.map((r) => {
                  idx += 1;
                  const i = idx;
                  const on = i === sel;
                  return (
                    <div
                      key={r.key}
                      id={`pal-opt-${i}`}
                      role="option"
                      aria-selected={on}
                      data-idx={i}
                      onMouseMove={() => !on && setSel(i)}
                      onClick={() => openRow(r)}
                      className={cn("flex min-h-11 cursor-pointer items-center gap-3 rounded-[10px] px-2.5 py-1.5", on ? "bg-hover" : "")}
                    >
                      <span className={cn("grid h-7.5 w-7.5 shrink-0 place-items-center rounded-lg transition-colors", on ? "bg-[var(--acc)] text-[var(--acc-fg)]" : "bg-muted text-muted-foreground")}>
                        <r.icon className="h-4 w-4" />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm text-foreground"><Highlight text={r.title} q={q} /></span>
                        {r.sub && <span className="block truncate text-xs text-faint"><Highlight text={r.sub} q={q} /></span>}
                      </span>
                      <ArrowRight className={cn("h-4 w-4 shrink-0 text-faint transition-opacity", on ? "opacity-100" : "opacity-0")} aria-hidden />
                    </div>
                  );
                })}
              </div>
            ))}
          </div>

          {q && !waiting && rows.length === 0 && (
            failed ? (
              <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
                <SearchX className="h-6 w-6 text-faint" />
                <p className="text-[0.8125rem] text-muted-foreground">Search is unavailable. Try again.</p>
                <button type="button" onClick={() => results.refetch()} className="text-[0.8125rem] font-medium text-primary hover:underline">Try again</button>
              </div>
            ) : (
              <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
                <Search className="h-6 w-6 text-faint" />
                <p className="text-[0.8125rem] leading-5 text-muted-foreground">
                  Nothing matches “{q}”.<br />Try fewer words, or open the full results page to search with filters.
                </p>
                <button type="button" onClick={seeAll} aria-controls="search-results" className="inline-flex h-8 items-center rounded-lg bg-panel px-3 text-xs font-medium shadow-raise hover:bg-hover">
                  Open full results
                </button>
              </div>
            )
          )}
          {!q && scope && rows.length === 0 && (
            <p className="px-3 py-8 text-center text-[0.8125rem] text-faint">Type to search {scope.label.toLowerCase()}</p>
          )}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-t border-border px-4 py-2.5 text-xs text-faint">
          <span className="inline-flex items-center gap-1.5"><Kbd>↑</Kbd><Kbd>↓</Kbd> move</span>
          <span className="inline-flex items-center gap-1.5"><Kbd>Enter</Kbd> open</span>
          <span className="inline-flex items-center gap-1.5 max-[420px]:hidden"><Kbd>Esc</Kbd> close</span>
          {q && total > 0 && (
            <button type="button" onClick={seeAll} className="ml-auto inline-flex items-center gap-1 font-medium text-primary hover:underline">
              See all {total} result{total === 1 ? "" : "s"}
            </button>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
