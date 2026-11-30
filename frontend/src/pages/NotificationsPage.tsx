/* featureos:global-header@1.0.0 */
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMarkAllRead, useMarkRead, useNotificationList, useUnreadCount, type AppNotification, type NotificationFilter } from "@/lib/notifications";
import { NotificationRow, NotificationsEmpty, NotificationTabs } from "@/components/NotificationsPanel";
import { Button, Card, PageHeader, Skeleton } from "@/components/ui";

/** "See all" from the bell: the same list, 20 at a time, newest first, with the same All / Unread tabs. */
export default function NotificationsPage() {
  const [filter, setFilter] = useState<NotificationFilter>("all");
  const list = useNotificationList(filter);
  const unread = useUnreadCount().data?.count ?? 0;
  const markRead = useMarkRead();
  const markAll = useMarkAllRead();
  const navigate = useNavigate();
  const items = list.data?.pages.flatMap((p) => p.items) ?? [];

  const open = (n: AppNotification) => {
    if (!n.readAt) markRead.mutate(n.id);
    navigate(n.href);
  };

  return (
    <>
      <PageHeader
        title="Notifications"
        description={unread > 0 ? `${unread} unread. Opening one marks it read` : "All caught up"}
        actions={unread > 0 ? <Button variant="outline" size="sm" onClick={() => markAll.mutate()}>Mark all as read</Button> : undefined}
      />
      <div className="mb-3">
        <NotificationTabs value={filter} onChange={setFilter} unread={unread} />
      </div>
      <Card className="mx-auto max-w-[45rem] p-1.5 lg:mx-0">
        {list.isError && !list.data ? (
          <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
            <p className="text-[0.8125rem] text-muted-foreground">Notifications could not load.</p>
            <Button size="sm" variant="outline" onClick={() => list.refetch()}>Try again</Button>
          </div>
        ) : !list.data ? (
          <div className="space-y-2 p-2" aria-hidden>
            {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-12" />)}
          </div>
        ) : items.length === 0 ? (
          <NotificationsEmpty filter={filter} />
        ) : (
          <ul key={filter} className="gh-stagger flex flex-col">
            {items.map((n, i) => <NotificationRow key={n.id} n={n} onOpen={open} index={i % 20} />)}
          </ul>
        )}
      </Card>
      {list.hasNextPage && (
        <div className="mt-4 flex max-w-[45rem] justify-center">
          <Button variant="outline" size="sm" loading={list.isFetchingNextPage} onClick={() => list.fetchNextPage()}>Show 20 more</Button>
        </div>
      )}
    </>
  );
}
