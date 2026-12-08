/* featureos:global-header@1.0.0 */
import { useState, type ComponentType } from "react";
import { Link, useNavigate } from "react-router-dom";
import { CircleCheck, Copy, FileWarning, History, MailPlus, MailWarning, MailX, Bell } from "lucide-react";
import { cn, formatDateRange } from "@/lib/utils";
import { relativeTime, useMarkAllRead, useMarkRead, useNotificationList, type AppNotification, type NotificationFilter } from "@/lib/notifications";
import { Button, Skeleton } from "./ui";

const KIND_ICON: Record<string, ComponentType<{ className?: string }>> = {
  cvs_received: MailPlus,
  cv_failed: FileWarning,
  possible_duplicate: Copy,
  inbox_attention: MailWarning,
  inbox_fetch: History,
  rejection_failed: MailX,
};

/** Bold parts are <b>; everything else is plain text (React escapes it). Never HTML from the server. */
export function NotificationText({ n }: { n: AppNotification }) {
  return (
    <>
      {n.parts.map((p, i) => {
        const text = p.date ? formatDateRange(p.date, p.until) : p.text;
        return p.bold ? <b key={i} className="font-medium text-foreground">{text}</b> : <span key={i}>{text}</span>;
      })}
    </>
  );
}

export function NotificationRow({ n, onOpen, index = 0 }: { n: AppNotification; onOpen: (n: AppNotification) => void; index?: number }) {
  const Icon = KIND_ICON[n.kind] ?? Bell;
  const unread = !n.readAt;
  return (
    <li style={{ ["--i" as string]: index }}>
      <button
        type="button"
        onClick={() => onOpen(n)}
        className="group flex w-full items-start gap-3 rounded-[10px] px-2.5 py-2.5 text-left transition-colors hover:bg-hover focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary"
      >
        <span className={cn("grid h-8 w-8 shrink-0 place-items-center rounded-[9px] transition-colors", unread ? "bg-[var(--acc-soft)] text-[var(--acc-ink)]" : "bg-muted text-faint")}>
          <Icon className="h-4 w-4" />
        </span>
        <span className="min-w-0 flex-1">
          <span className={cn("block text-[0.8125rem] leading-5 [overflow-wrap:anywhere]", unread ? "text-foreground" : "text-muted-foreground")}>
            <NotificationText n={n} />
          </span>
          <time dateTime={n.createdAt} className="mt-0.5 block text-xs text-faint" title={new Date(n.createdAt).toLocaleString()}>
            {relativeTime(n.createdAt)}
          </time>
        </span>
        <span className="mt-1.5 flex w-2 shrink-0 justify-center" aria-label={unread ? "Unread" : undefined}>
          <span className="gh-dot" data-read={!unread} />
        </span>
      </button>
    </li>
  );
}

export function NotificationsEmpty({ filter }: { filter: NotificationFilter }) {
  return (
    <div className="flex flex-col items-center gap-2 px-6 py-10 text-center">
      <CircleCheck className="h-6 w-6 text-success" />
      <p className="text-[0.8125rem] text-muted-foreground">You are all caught up.</p>
      {filter === "all" && <p className="text-xs text-faint">New CVs, failed CVs, possible duplicates and inbox problems show up here.</p>}
    </div>
  );
}

export function NotificationTabs({ value, onChange, unread }: { value: NotificationFilter; onChange: (v: NotificationFilter) => void; unread: number }) {
  return (
    <div role="tablist" aria-label="Show" className="flex gap-1">
      {(["all", "unread"] as const).map((t) => (
        <button
          key={t}
          type="button"
          role="tab"
          aria-selected={value === t}
          onClick={() => onChange(t)}
          className={cn(
            "inline-flex h-7 items-center gap-1.5 rounded-full px-3 text-[0.8125rem] transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
            value === t ? "bg-[var(--acc-soft)] text-[var(--acc-ink)] shadow-[inset_0_0_0_1px_var(--acc-line)]" : "text-muted-foreground hover:bg-hover hover:text-foreground",
          )}
        >
          {t === "all" ? "All" : "Unread"}
          {t === "unread" && unread > 0 && <span className="tabular rounded-full bg-muted px-1.5 text-[0.6875rem] leading-4 text-muted-foreground">{unread > 99 ? "99+" : unread}</span>}
        </button>
      ))}
    </div>
  );
}

/** The bell's panel: newest 20, All / Unread. Opening it marks nothing read. */
export function NotificationsPanel({ unread, onClose }: { unread: number; onClose: () => void }) {
  const [filter, setFilter] = useState<NotificationFilter>("all");
  const list = useNotificationList(filter);
  const markRead = useMarkRead();
  const markAll = useMarkAllRead();
  const navigate = useNavigate();
  const items = list.data?.pages[0]?.items ?? [];

  const open = (n: AppNotification) => {
    if (!n.readAt) markRead.mutate(n.id);
    onClose();
    navigate(n.href);
  };

  return (
    <>
      <div className="flex items-start justify-between gap-3 px-4 pb-3 pt-4">
        <div>
          <h2 className="text-base font-medium leading-6">Notifications</h2>
          <p className="text-xs text-faint">{unread > 0 ? `${unread} unread` : "All caught up"}</p>
        </div>
        {unread > 0 && (
          <button type="button" onClick={() => markAll.mutate()} className="mt-0.5 text-[0.8125rem] font-medium text-primary hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
            Mark all as read
          </button>
        )}
      </div>
      <div className="px-4 pb-2">
        <NotificationTabs value={filter} onChange={setFilter} unread={unread} />
      </div>
      <div className="gh-pop-body px-1.5 pb-1.5">
        {list.isError && !list.data ? (
          <div className="flex flex-col items-center gap-3 px-6 py-8 text-center">
            <p className="text-[0.8125rem] text-muted-foreground">Notifications could not load.</p>
            <Button size="sm" variant="outline" onClick={() => list.refetch()}>Try again</Button>
          </div>
        ) : !list.data ? (
          <div className="space-y-2 p-2" aria-hidden>
            {[0, 1, 2].map((i) => <Skeleton key={i} className="h-12" />)}
          </div>
        ) : items.length === 0 ? (
          <NotificationsEmpty filter={filter} />
        ) : (
          <ul key={filter} className="gh-stagger flex flex-col">
            {items.map((n, i) => <NotificationRow key={n.id} n={n} onOpen={open} index={i} />)}
          </ul>
        )}
      </div>
      <div className="flex items-center justify-between gap-3 border-t border-border px-4 py-2.5 text-xs text-faint">
        <span>Click one to open it</span>
        <Link to="/notifications" onClick={onClose} className="font-medium text-primary hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
          See all
        </Link>
      </div>
    </>
  );
}
