/* featureos:global-header@1.0.0 */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { api } from "./api";

export interface NotificationPart {
  text: string;
  bold?: boolean;
  /** A date (ISO), or the start of a range ending at ``until``, shown in the reader's own time zone instead of ``text``. */
  date?: string;
  until?: string;
}

export interface AppNotification {
  id: number;
  kind: "cvs_received" | "cv_failed" | "possible_duplicate" | "inbox_attention" | "inbox_fetch" | "rejection_failed" | string;
  parts: NotificationPart[];
  href: string;
  createdAt: string;
  readAt: string | null;
}

export interface NotificationPage {
  items: AppNotification[];
  nextCursor: string | null;
  unread: number;
}

export type NotificationFilter = "all" | "unread";

const UNREAD_KEY = ["notifications", "unread-count"] as const;

/** The badge: fetched on load, every 60 seconds while the tab is visible, and when the tab regains focus. */
export function useUnreadCount(enabled = true) {
  return useQuery({
    queryKey: UNREAD_KEY,
    queryFn: () => api.get<{ count: number }>("/notifications/unread-count"),
    enabled,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    staleTime: 10_000,
    retry: 1,
  });
}

export function useNotificationList(filter: NotificationFilter, enabled = true, limit = 20) {
  return useInfiniteQuery({
    queryKey: ["notifications", "list", filter, limit],
    queryFn: ({ pageParam }) =>
      api.get<NotificationPage>(`/notifications?${new URLSearchParams({ filter, limit: String(limit), ...(pageParam ? { cursor: pageParam } : {}) })}`),
    initialPageParam: "" as string,
    getNextPageParam: (last) => last.nextCursor ?? undefined,
    enabled,
    staleTime: 5_000,
  });
}

function markInCache(qc: ReturnType<typeof useQueryClient>, ids: number[] | "all") {
  const now = new Date().toISOString();
  qc.setQueriesData<InfiniteData<NotificationPage>>({ queryKey: ["notifications", "list"] }, (data) =>
    data && {
      ...data,
      pages: data.pages.map((p) => ({
        ...p,
        items: p.items.map((n) => (!n.readAt && (ids === "all" || ids.includes(n.id)) ? { ...n, readAt: now } : n)),
      })),
    },
  );
}

/** Clicking a row marks it read. The list updates at once; the server is told in the background. */
export function useMarkRead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api.post(`/notifications/${id}/read`),
    onMutate: (id) => {
      markInCache(qc, [id]);
      qc.setQueryData<{ count: number }>(UNREAD_KEY, (d) => (d ? { count: Math.max(0, d.count - 1) } : d));
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: UNREAD_KEY });
      qc.invalidateQueries({ queryKey: ["notifications", "list"] });
    },
  });
}

export function useMarkAllRead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ updated: number }>("/notifications/read-all"),
    onMutate: () => {
      markInCache(qc, "all");
      qc.setQueryData(UNREAD_KEY, { count: 0 });
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: UNREAD_KEY });
      qc.invalidateQueries({ queryKey: ["notifications", "list"] });
    },
  });
}

/** "Just now", "5 min ago", "3 hours ago", "Yesterday", "4 days ago", then the date. */
export function relativeTime(iso: string, now = Date.now()): string {
  const t = new Date(iso).getTime();
  if (!Number.isFinite(t)) return "";
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return "Just now";
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.floor(m / 60);
  const today = new Date(now);
  const day = new Date(t);
  const startOfToday = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime();
  const daysAgo = Math.ceil((startOfToday - new Date(day.getFullYear(), day.getMonth(), day.getDate()).getTime()) / 86_400_000);
  if (daysAgo <= 0) return `${h} hour${h === 1 ? "" : "s"} ago`;
  if (daysAgo === 1) return "Yesterday";
  if (daysAgo < 7) return `${daysAgo} days ago`;
  return day.toLocaleDateString(undefined, { day: "numeric", month: "short", year: day.getFullYear() === today.getFullYear() ? undefined : "numeric" });
}
