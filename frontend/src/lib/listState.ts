import { useCallback, useMemo, useRef } from "react";
import { useSearchParams } from "react-router-dom";

export const PAGE_SIZES = [10, 25, 50, 100] as const;

type Filters = Record<string, string>;

interface Options<F extends Filters> {
  /** Filters and their "no filter" values. Values equal to the default are left out of the address. */
  filters: F;
  /** Page size used until the person picks another one. */
  pageSize?: number;
  /** Keeps several lists on one page apart in the address, e.g. "users-" → ?users-q=…&users-page=2. */
  prefix?: string;
}

export interface ListState<F extends Filters> {
  filters: F;
  /** Change filters. Any filter change goes back to page 1. */
  setFilters: (patch: Partial<F>) => void;
  setFilter: <K extends keyof F>(key: K, value: F[K]) => void;
  /** Remove every filter (the page size is kept). */
  clear: () => void;
  /** True when at least one filter differs from its default. */
  isFiltered: boolean;
  page: number;
  setPage: (page: number) => void;
  pageSize: number;
  setPageSize: (size: number) => void;
  offset: number;
}

/**
 * Filters, page and page size of a list, kept in the page address so a refresh, the Back button
 * and a shared link all show the same list.
 */
export function useListState<F extends Filters>({ filters: defaults, pageSize: defaultSize = 25, prefix = "" }: Options<F>): ListState<F> {
  const [params, setParams] = useSearchParams();
  // Callers usually pass a fresh object literal; only its contents matter.
  const signature = JSON.stringify(defaults);
  const defaultsRef = useRef(defaults);
  if (JSON.stringify(defaultsRef.current) !== signature) defaultsRef.current = defaults;
  const base = defaultsRef.current;

  const k = useCallback((name: string) => `${prefix}${name}`, [prefix]);

  const filters = useMemo(() => {
    const out: Filters = {};
    for (const name of Object.keys(base)) out[name] = params.get(k(name)) ?? base[name]!;
    return out as F;
  }, [params, base, k]);

  const rawPage = Number.parseInt(params.get(k("page")) ?? "", 10);
  const page = Number.isFinite(rawPage) && rawPage >= 1 ? rawPage : 1;
  const rawSize = Number.parseInt(params.get(k("size")) ?? "", 10);
  const pageSize = (PAGE_SIZES as readonly number[]).includes(rawSize) ? rawSize : defaultSize;

  const update = useCallback((patch: Record<string, string | number | null>, resetPage: boolean) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      for (const [name, value] of Object.entries(patch)) {
        const isDefault = value === null || value === "" ||
          (name in base ? value === base[name] : (name === "page" && value === 1) || (name === "size" && value === defaultSize));
        if (isDefault) next.delete(k(name));
        else next.set(k(name), String(value));
      }
      if (resetPage) next.delete(k("page"));
      return next;
    }, { replace: true });
  }, [setParams, base, k, defaultSize]);

  const setFilters = useCallback((patch: Partial<F>) => update(patch as Record<string, string>, true), [update]);
  const setFilter = useCallback(<K extends keyof F>(key: K, value: F[K]) => update({ [key as string]: value }, true), [update]);
  const clear = useCallback(() => update(Object.fromEntries(Object.keys(base).map((n) => [n, null])), true), [update, base]);
  const setPage = useCallback((p: number) => update({ page: Math.max(1, Math.floor(p)) }, false), [update]);
  const setPageSize = useCallback((s: number) => update({ size: s }, true), [update]);

  const isFiltered = Object.keys(base).some((n) => filters[n] !== base[n]);

  return { filters, setFilters, setFilter, clear, isFiltered, page, setPage, pageSize, setPageSize, offset: (page - 1) * pageSize };
}

/** Query string for a list endpoint: the page, plus every filter that has a value. */
export function listQuery(state: { offset: number; pageSize: number }, params: Record<string, string | number | boolean | null | undefined>): string {
  const qs = new URLSearchParams({ limit: String(state.pageSize), offset: String(state.offset) });
  for (const [name, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") qs.set(name, String(value));
  }
  return qs.toString();
}
