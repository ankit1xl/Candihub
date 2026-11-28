import { useEffect, useMemo, useRef, useState, type ComponentType } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Briefcase, CornerDownLeft, Loader2, Search } from "lucide-react";
import { api } from "@/lib/api";
import type { CandidateListItem, Job, Paged } from "@/lib/types";
import { cn, formatMonths } from "@/lib/utils";
import { Avatar, Kbd } from "./ui";

export interface PaletteNavItem {
  to: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
}

interface Item {
  key: string;
  group: "Pages" | "Candidates" | "Jobs";
  label: string;
  hint?: string;
  to: string;
  avatar?: string | null;
  icon?: ComponentType<{ className?: string }>;
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** Ctrl/⌘ K: jump to any page, candidate or job. */
export function CommandPalette({ open, onClose, pages }: { open: boolean; onClose: () => void; pages: PaletteNavItem[] }) {
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [sel, setSel] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const q = query.trim();
  const dq = useDebounced(q, 180);

  const candidates = useQuery({
    queryKey: ["palette-candidates", dq],
    queryFn: () => api.get<{ items: CandidateListItem[]; total: number }>(
      `/candidates?${new URLSearchParams({ limit: "6", sort: "recent", ...(dq ? { q: dq } : {}) })}`,
    ),
    enabled: open,
    staleTime: 10_000,
  });
  const jobs = useQuery({
    queryKey: ["palette-jobs", dq],
    queryFn: () => api.get<Paged<Job>>(`/jobs?${new URLSearchParams({ limit: "5", sort: "updated", ...(dq ? { q: dq } : {}) })}`),
    enabled: open,
    staleTime: 10_000,
  });

  const items = useMemo<Item[]>(() => {
    const needle = q.toLowerCase();
    const out: Item[] = pages
      .filter((p) => !needle || p.label.toLowerCase().includes(needle))
      .map((p) => ({ key: `p:${p.to}`, group: "Pages", label: p.label, to: p.to, icon: p.icon }));
    for (const c of candidates.data?.items ?? []) {
      out.push({
        key: `c:${c.id}`, group: "Candidates", label: c.full_name || `Candidate #${c.id}`, to: `/candidates/${c.id}`, avatar: c.full_name,
        hint: [c.current_title, c.experience_known ? formatMonths(c.total_experience_months) : null].filter(Boolean).join(" · "),
      });
    }
    for (const j of jobs.data?.items ?? []) {
      out.push({
        key: `j:${j.id}`, group: "Jobs", label: j.title, icon: Briefcase,
        to: j.status === "ready" ? `/jobs/${j.id}/match` : `/jobs/${j.id}`,
        hint: j.status === "ready" ? "Open for scoring" : j.status.replace(/_/g, " "),
      });
    }
    return out;
  }, [pages, candidates.data, jobs.data, q]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setSel(0);
      const t = window.setTimeout(() => input.current?.focus(), 10);
      return () => clearTimeout(t);
    }
  }, [open]);
  useEffect(() => setSel(0), [q]);
  useEffect(() => {
    if (sel >= items.length) setSel(Math.max(0, items.length - 1));
  }, [items.length, sel]);
  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-idx="${sel}"]`)?.scrollIntoView({ block: "nearest" });
  }, [sel]);

  if (!open) return null;

  const go = (it: Item | undefined) => {
    if (!it) return;
    onClose();
    navigate(it.to);
  };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSel((s) => Math.min(items.length - 1, s + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSel((s) => Math.max(0, s - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      go(items[sel]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  };
  const loading = (candidates.isFetching && !candidates.data) || dq !== q;

  let lastGroup = "";
  return createPortal(
    <div className="fixed inset-0 z-[60]" onKeyDown={onKey}>
      <div className="anim-fade absolute inset-0 bg-black/25" onClick={onClose} />
      <div role="dialog" aria-modal="true" aria-label="Search"
        className="anim-pop-in absolute left-1/2 top-[12vh] w-[min(640px,calc(100vw-32px))] -translate-x-1/2 overflow-hidden rounded-2xl bg-panel shadow-pop">
        <div className="flex h-[52px] items-center gap-3 border-b border-border px-4 text-faint">
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
          <input
            ref={input}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search candidates, jobs and pages"
            aria-label="Search candidates, jobs and pages"
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-list"
            aria-activedescendant={items[sel] ? `palette-${items[sel]!.key}` : undefined}
            className="h-full flex-1 bg-transparent text-[15px] text-foreground outline-none placeholder:text-faint"
          />
          <Kbd>Esc</Kbd>
        </div>
        <div ref={list} id="palette-list" role="listbox" className="max-h-[min(420px,60vh)] overflow-y-auto p-1.5">
          {items.length === 0 ? (
            <p className="px-3 py-8 text-center text-[13px] text-faint">{loading ? "Searching…" : `No results for “${q}”`}</p>
          ) : (
            items.map((it, i) => {
              const header = it.group !== lastGroup ? it.group : null;
              lastGroup = it.group;
              const Icon = it.icon ?? ArrowRight;
              return (
                <div key={it.key}>
                  {header && <p className="px-2.5 pb-1 pt-2.5 text-xs text-faint">{header}</p>}
                  <div
                    id={`palette-${it.key}`}
                    role="option"
                    aria-selected={i === sel}
                    data-idx={i}
                    onMouseMove={() => i !== sel && setSel(i)}
                    onClick={() => go(it)}
                    className={cn(
                      "flex min-h-10 cursor-pointer items-center gap-3 rounded-lg px-2.5 py-2 text-sm",
                      i === sel ? "bg-hover text-foreground" : "text-muted-foreground",
                    )}
                  >
                    {it.group === "Candidates" ? <Avatar name={it.avatar} size={22} /> : <Icon className="h-4 w-4 shrink-0" />}
                    <span className="[overflow-wrap:anywhere]">{it.label}</span>
                    {it.hint && <span className="ml-auto max-w-[45%] shrink-0 pl-4 text-right text-xs text-faint [overflow-wrap:anywhere]">{it.hint}</span>}
                    {i === sel && <CornerDownLeft className={cn("h-3.5 w-3.5 shrink-0 text-faint", !it.hint && "ml-auto")} />}
                  </div>
                </div>
              );
            })
          )}
        </div>
        <div className="flex gap-4 border-t border-border px-4 py-2.5 text-xs text-faint">
          <span className="inline-flex items-center gap-1.5"><Kbd>↑</Kbd><Kbd>↓</Kbd> to move</span>
          <span className="inline-flex items-center gap-1.5"><Kbd>Enter</Kbd> to open</span>
        </div>
      </div>
    </div>,
    document.body,
  );
}
