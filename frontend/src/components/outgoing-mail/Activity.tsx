/* featureos:multi-smtp@1.0.0 */
// The Activity tab: checks, tests, failovers, simulations and settings changes, newest first, 50 at a time.
import { useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ArrowRightLeft, CheckCircle2, FlaskConical, History, Mail, PlugZap, Settings2, XCircle } from "lucide-react";
import { Button, Card, EmptyState, ErrorState, Skeleton } from "@/components/ui";
import { useNow } from "@/lib/motion";
import { cn, formatDate, relativeTime } from "@/lib/utils";
import { eventLabel, FILTERS, KEYS, mailApi, rankLabel, resultLabel, type EventFilter, type MailEvent } from "@/lib/outgoingMail";

const ICON: Record<string, typeof Mail> = {
  CONNECTION_CHECK: PlugZap, TEST_EMAIL: Mail, FAILOVER: ArrowRightLeft, DELIVERED: CheckCircle2, DELIVERY_FAILED: XCircle,
  SIMULATION: FlaskConical, SETTINGS: Settings2,
};
const RESULT_TONE = { Succeeded: "text-success", Failed: "text-destructive", "Moved on": "text-warning", Recorded: "text-muted-foreground" };

export function Activity() {
  const [filter, setFilter] = useState<EventFilter>("all");
  useNow(60_000);
  const q = useInfiniteQuery({
    queryKey: [...KEYS.events, filter],
    queryFn: ({ pageParam }) => mailApi.events(filter, pageParam),
    initialPageParam: null as number | null,
    getNextPageParam: (last) => last.nextCursor,
  });
  const counts = q.data?.pages[0]?.counts;
  const items = q.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className="space-y-4">
      <div role="group" aria-label="Show events" className="flex flex-wrap gap-1.5">
        {FILTERS.map((f) => (
          <button key={f.value} type="button" aria-pressed={filter === f.value} onClick={() => setFilter(f.value)}
            className={cn("inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[0.8125rem] transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              filter === f.value ? "bg-panel text-foreground shadow-raise" : "text-muted-foreground hover:bg-hover hover:text-foreground")}>
            {f.label}
            {counts && <span className="font-mono text-xs text-faint tabular-nums">{counts[f.value]}</span>}
          </button>
        ))}
      </div>
      <Card className="overflow-hidden">
        {q.isError ? <div className="p-5"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
          : !q.data ? <div className="space-y-2 p-5">{Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-11" />)}</div>
          : !items.length ? <EmptyState icon={<History />} title="Nothing here yet"
            description={filter === "all" ? "Checks, test emails, failovers and changes to the servers appear here." : undefined} />
          : (
            <div className="relative overflow-x-auto">
              <table className="smtp-activity w-full border-separate border-spacing-0 text-sm">
                <thead>
                  <tr>
                    {["Time", "Server", "Event", "Result", "Position", "Recipient", "Details"].map((h) => (
                      <th key={h} className="h-9 whitespace-nowrap border-b border-border px-4 text-left text-[0.78125rem] font-normal text-faint first:pl-5 last:pr-5">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>{items.map((e) => <Row key={e.id} e={e} />)}</tbody>
              </table>
            </div>
          )}
      </Card>
      {q.hasNextPage && (
        <div className="flex justify-center">
          <Button variant="outline" loading={q.isFetchingNextPage} onClick={() => q.fetchNextPage()}>Load more</Button>
        </div>
      )}
    </div>
  );
}

function Row({ e }: { e: MailEvent }) {
  const Icon = ICON[e.type] ?? History;
  const result = resultLabel(e);
  const cell = "border-b border-border px-4 py-3 align-top first:pl-5 last:pr-5";
  return (
    <tr>
      <td className={cn(cell, "whitespace-nowrap")} data-label="Time">
        <span className="block">
          <time dateTime={e.createdAt}>{relativeTime(e.createdAt)}</time>
          <span className="block text-xs text-faint">{formatDate(e.createdAt, true)}</span>
        </span>
      </td>
      <td className={cn(cell, "max-w-48")} data-label="Server"><span className="block truncate" title={e.serverName}>{e.serverName}</span></td>
      <td className={cn(cell, "whitespace-nowrap")} data-label="Event">
        <span className="inline-flex items-center gap-2"><Icon className="h-4 w-4 text-muted-foreground" aria-hidden /> {eventLabel(e.type)}</span>
      </td>
      <td className={cn(cell, "whitespace-nowrap font-medium", RESULT_TONE[result])} data-label="Result">{result}</td>
      <td className={cn(cell, "whitespace-nowrap text-muted-foreground")} data-label="Position">{e.position ? rankLabel(e.position) : "—"}</td>
      <td className={cn(cell, "max-w-52")} data-label="Recipient"><span className="block truncate" title={e.recipient ?? undefined}>{e.recipient ?? "—"}</span></td>
      <td className={cn(cell, "min-w-60 text-[0.8125rem] leading-5 text-muted-foreground [overflow-wrap:anywhere]")} data-label="Details">{e.detail}</td>
    </tr>
  );
}
