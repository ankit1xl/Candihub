/* featureos:page-performance@1.2.0 */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { PERF_KEY, scopeQuery, type Scope } from "@/lib/perf";

export const LIVE_MS = 30_000;

/** A read of the console. Refreshed every 30 seconds while the tab is visible, and at once when it comes back. */
export function usePerf<T>(path: string, scope: Scope | null, extra: Record<string, string | number | boolean | null | undefined> = {},
  enabled = true) {
  const qs = scope ? scopeQuery(scope, extra) : new URLSearchParams(
    Object.entries(extra).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => [k, String(v)])).toString();
  return useQuery({
    queryKey: [...PERF_KEY, path, qs],
    queryFn: () => api.get<T>(`/page-performance/${path}${qs ? `?${qs}` : ""}`),
    refetchInterval: LIVE_MS,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    placeholderData: keepPreviousData,
    enabled,
  });
}
