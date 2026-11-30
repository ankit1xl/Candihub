/* featureos:global-header@1.0.0 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Search, SearchX, X } from "lucide-react";
import { PAGE_SIZES } from "@/lib/listState";
import { prefersReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";
import { Button, EmptyState, Input, Select } from "./ui";

/* ---------------------------------------------------------------- Pagination */
/** Page numbers to show: the first, the last, and the current one with its neighbours; null = a gap. */
export function pageWindow(page: number, pages: number): (number | null)[] {
  if (pages <= 7) return Array.from({ length: pages }, (_, i) => i + 1);
  const start = Math.max(2, Math.min(page - 1, pages - 4));
  const end = Math.min(pages - 1, Math.max(page + 1, 5));
  const out: (number | null)[] = [1];
  // A gap of a single page shows that page instead of "…".
  if (start > 3) out.push(null);
  else if (start === 3) out.push(2);
  for (let p = start; p <= end; p++) out.push(p);
  if (end < pages - 2) out.push(null);
  else if (end === pages - 2) out.push(pages - 1);
  out.push(pages);
  return out;
}

const SIZE_OPTIONS = PAGE_SIZES.map((n) => ({ value: String(n), label: String(n) }));

/**
 * The one pagination bar used under every list: range, rows per page and page buttons. Shown whenever
 * the list has rows, also when they fit on one page (the buttons are then disabled). A page past the end
 * (e.g. after deleting the last rows) moves back to the last page that has rows.
 */
export function Pagination({ page, pageSize, total, onPageChange, onPageSizeChange, noun = "results", className }: {
  page: number;
  pageSize: number;
  total: number | undefined;
  onPageChange: (page: number) => void;
  onPageSizeChange?: (size: number) => void;
  /** What is being counted, e.g. "candidates". */
  noun?: string;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const pages = total ? Math.max(1, Math.ceil(total / pageSize)) : 1;

  useEffect(() => {
    if (total !== undefined && total > 0 && page > pages) onPageChange(pages);
  }, [total, page, pages, onPageChange]);

  if (!total) return null;

  const go = (p: number) => {
    if (p === page || p < 1 || p > pages) return;
    onPageChange(p);
    // Bring the top of the list back into view when the bar was used at the bottom of a long page.
    const list = ref.current?.closest<HTMLElement>("[data-list]") ?? ref.current?.parentElement;
    if (list && list.getBoundingClientRect().top < 64) {
      list.style.scrollMarginTop = "72px";
      list.scrollIntoView({ block: "start", behavior: prefersReducedMotion() ? "auto" : "smooth" });
    }
  };

  const from = Math.min(total, (page - 1) * pageSize + 1);
  const to = Math.min(total, page * pageSize);
  const nav = "h-8 w-8 text-muted-foreground hover:text-foreground";

  return (
    <nav ref={ref} aria-label="Pagination"
      className={cn("flex flex-wrap items-center justify-between gap-x-6 gap-y-3 border-t border-border px-5 py-3 text-[0.8125rem] text-muted-foreground", className)}>
      <div className="flex items-center gap-4">
        <span className="tabular" aria-live="polite">
          {from.toLocaleString()}–{to.toLocaleString()} <span className="text-faint">of</span> {total.toLocaleString()} <span className="text-faint">{noun}</span>
        </span>
        {onPageSizeChange && (
          <label className="hidden items-center gap-2 sm:flex">
            <span className="text-faint">Rows</span>
            <Select size="sm" className="w-18" aria-label="Rows per page" value={String(pageSize)}
              options={SIZE_OPTIONS} onChange={(v) => onPageSizeChange(Number(v))} />
          </label>
        )}
      </div>
      <div className="flex items-center gap-1">
          <Button variant="ghost" size="icon" className={cn(nav, "hidden sm:inline-flex")} disabled={page <= 1} onClick={() => go(1)} aria-label="First page"><ChevronsLeft /></Button>
          <Button variant="ghost" size="icon" className={nav} disabled={page <= 1} onClick={() => go(page - 1)} aria-label="Previous page"><ChevronLeft /></Button>
          <ul className="hidden items-center gap-1 sm:flex">
            {pageWindow(page, pages).map((p, i) => (
              <li key={p ?? `gap-${i}`}>
                {p === null ? <span aria-hidden className="inline-grid h-8 w-6 place-items-center text-faint">…</span> : (
                  <button type="button" onClick={() => go(p)} aria-label={`Page ${p}`} aria-current={p === page ? "page" : undefined}
                    className={cn(
                      "tabular inline-grid h-8 min-w-8 place-items-center rounded-lg px-2 text-[0.8125rem] transition-colors duration-150",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      p === page ? "bg-primary-soft font-medium text-primary" : "text-muted-foreground hover:bg-hover hover:text-foreground",
                    )}>
                    {p}
                  </button>
                )}
              </li>
            ))}
          </ul>
          <span className="tabular px-2 sm:hidden">Page {page} of {pages}</span>
          <Button variant="ghost" size="icon" className={nav} disabled={page >= pages} onClick={() => go(page + 1)} aria-label="Next page"><ChevronRight /></Button>
          <Button variant="ghost" size="icon" className={cn(nav, "hidden sm:inline-flex")} disabled={page >= pages} onClick={() => go(pages)} aria-label="Last page"><ChevronsRight /></Button>
      </div>
    </nav>
  );
}

/* ---------------------------------------------------------------- Search */
/** A search box that waits until typing pauses before it changes the list. Escape clears it. */
export function SearchInput({ value, onChange, placeholder = "Search", label, className, delay = 300 }: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  label?: string;
  className?: string;
  delay?: number;
}) {
  const [text, setText] = useState(value);
  const latest = useRef(onChange);
  latest.current = onChange;
  const timer = useRef<number | undefined>(undefined);

  // The value can change from outside (Clear filters, Back button): show it.
  useEffect(() => {
    window.clearTimeout(timer.current);
    setText(value);
  }, [value]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const commit = (next: string, wait: number) => {
    window.clearTimeout(timer.current);
    const send = () => { if (next.trim() !== value.trim()) latest.current(next.trim()); };
    if (wait) timer.current = window.setTimeout(send, wait);
    else send();
  };

  return (
    <div data-search className={cn("relative min-w-0", className)}>
      <Search aria-hidden className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" />
      <Input
        type="search"
        value={text}
        maxLength={200}
        aria-label={label ?? placeholder}
        placeholder={placeholder}
        className="pl-8 pr-8 [&::-webkit-search-cancel-button]:appearance-none"
        onChange={(e) => { setText(e.target.value); commit(e.target.value, delay); }}
        onKeyDown={(e) => {
          if (e.key === "Enter") commit(text, 0);
          if (e.key === "Escape" && text) {
            e.preventDefault();
            e.stopPropagation();
            setText("");
            commit("", 0);
          }
        }}
      />
      {text && (
        <button type="button" aria-label="Clear search" onClick={() => { setText(""); commit("", 0); }}
          className="absolute right-1.5 top-1/2 grid h-6 w-6 -translate-y-1/2 place-items-center rounded-md text-faint transition-colors hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- Filter bar */
/** The row of filters at the top of a list card. */
export function FilterBar({ children, isFiltered, onClear, className }: {
  children: ReactNode;
  isFiltered?: boolean;
  onClear?: () => void;
  className?: string;
}) {
  return (
    <div
      role="search"
      className={cn(
        "flex flex-wrap items-center gap-2 px-5 py-3",
        // Phones: search boxes take a full row, the other filters share rows two by two at equal widths.
        "max-sm:px-4 max-sm:[&>*]:!w-auto max-sm:[&>*]:!min-w-0 max-sm:[&>*]:flex-[1_1_8.5rem] max-sm:[&>[data-search]]:basis-full",
        className,
      )}
    >
      {children}
      {isFiltered && onClear && (
        <Button variant="ghost" size="sm" className="text-muted-foreground hover:text-foreground" onClick={onClear}>
          <X className="h-3.5 w-3.5" /> Clear filters
        </Button>
      )}
    </div>
  );
}

/** Shown instead of "nothing here yet" when filters hide every row. */
export function NoMatches({ onClear, noun = "results" }: { onClear?: () => void; noun?: string }) {
  return (
    <EmptyState icon={<SearchX className="h-5 w-5" />} title={`No ${noun} match these filters`}
      description="Try a different search or clear the filters"
      action={onClear && <Button variant="outline" size="sm" onClick={onClear}>Clear filters</Button>} />
  );
}
