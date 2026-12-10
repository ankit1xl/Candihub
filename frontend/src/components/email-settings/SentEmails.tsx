/* featureos:mail-summary@1.0.0 */
// Sent emails: filters, the table (cards on phones), paging. A row opens the details panel at /email-settings/sent/:id;
// the filters live in the address, so closing the panel or going back keeps them.
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Inbox, Search } from "lucide-react";
import { Button, Card, EmptyState, Input, Select, Skeleton, type SelectOption } from "@/components/ui";
import { cn } from "@/lib/utils";
import { EMAIL_KEYS, emailSettingsApi, type DeliveryStatus, type DeliveryType, type SentEmail, type SentFilters } from "@/lib/emailSettings";
import {
  filtersToSearch, formatAt, formatCovers, fromLine, hasFilters, pageCount, parseFilters, showingText, STATUS_WORD, TYPE_LABEL,
} from "@/lib/emailSettingsForm";
import { LoadError } from "./EmailForm";
import { SentDetails } from "./SentDetails";
import { StatusBadge, TypeBadge } from "./parts";

const ANY = "any";
const TYPE_OPTIONS: SelectOption[] = [{ value: ANY, label: "All types" }, ...(["IMMEDIATE", "CONSOLIDATED"] as DeliveryType[]).map((t) => ({ value: t, label: TYPE_LABEL[t] }))];
const STATUS_OPTIONS: SelectOption[] = [
  { value: ANY, label: "All statuses" },
  ...(["PENDING", "SENT", "RETRYING", "FAILED", "SKIPPED"] as DeliveryStatus[]).map((s) => ({ value: s, label: STATUS_WORD[s] })),
];
const PERSON_OPTIONS: SelectOption<"me" | "all">[] = [{ value: "me", label: "Sent to me" }, { value: "all", label: "Sent to everyone" }];

export const SENT_PATH = "/email-settings/sent";
const rowLinkId = (id: number) => `es-sent-${id}`;

export function SentEmails({ isTopAdmin, openId }: { isTopAdmin: boolean; openId: number | null }) {
  const { search, pathname } = useLocation();
  const navigate = useNavigate();
  const filters = useMemo(() => parseFilters(new URLSearchParams(search), isTopAdmin), [search, isTopAdmin]);
  const everyone = filters.person === "all";

  // The filters change the address in place (no history entry each time); the panel keeps them.
  const setFilters = (next: SentFilters) => navigate(`${pathname}${filtersToSearch(next)}`, { replace: true });

  // Search waits until typing pauses
  const [text, setText] = useState(filters.q);
  const pushed = useRef(filters.q);
  useEffect(() => {
    if (filters.q !== pushed.current) { pushed.current = filters.q; setText(filters.q); } // changed from outside (Back)
  }, [filters.q]);
  useEffect(() => {
    if (text.trim() === pushed.current.trim()) return;
    const t = window.setTimeout(() => { pushed.current = text; setFilters({ ...filters, q: text, page: 1 }); }, 300);
    return () => clearTimeout(t);
  }, [text, filters]);

  const q = useQuery({
    queryKey: EMAIL_KEYS.sent(filters),
    queryFn: () => emailSettingsApi.sent(filters),
    placeholderData: keepPreviousData,
    // Rows on their way change by themselves: Pending is checked every few seconds, Retrying every half minute.
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some((i) => i.status === "PENDING") ? 5000 : items.some((i) => i.status === "RETRYING") ? 30000 : false;
    },
  });
  const data = q.data;
  const pages = data ? pageCount(data.total, data.pageSize) : 1;

  // A page past the end (rows went away meanwhile): back to the last page
  useEffect(() => {
    if (data && !q.isPlaceholderData && data.items.length === 0 && filters.page > 1 && data.total > 0) setFilters({ ...filters, page: pages });
  });

  // Focus returns to the row whose panel closed
  const lastOpen = useRef<number | null>(openId);
  useEffect(() => {
    const was = lastOpen.current;
    lastOpen.current = openId;
    if (was !== null && openId === null) requestAnimationFrame(() => document.getElementById(rowLinkId(was))?.focus({ preventScroll: false }));
  }, [openId]);

  const open = (id: number) => navigate(`${SENT_PATH}/${id}${search}`);
  const filtered = hasFilters(filters);

  return (
    <div className="space-y-4">
      <div role="search" aria-label="Filter sent emails" className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
        <div className="relative col-span-2 sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-faint" aria-hidden />
          <Input
            type="search"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={everyone ? "Search subject, email or address" : "Search subject or email"}
            aria-label="Search sent emails"
            maxLength={200}
            className="es-target pl-9"
          />
        </div>
        <Select aria-label="Type" value={filters.type || ANY} options={TYPE_OPTIONS} className="es-target sm:w-36"
          onChange={(v) => setFilters({ ...filters, type: v === ANY ? "" : (v as DeliveryType), page: 1 })} />
        <Select aria-label="Status" value={filters.status || ANY} options={STATUS_OPTIONS} className="es-target sm:w-40"
          onChange={(v) => setFilters({ ...filters, status: v === ANY ? "" : (v as DeliveryStatus), page: 1 })} />
        {isTopAdmin && (
          <Select aria-label="Person" value={filters.person} options={PERSON_OPTIONS} className="es-target col-span-2 sm:w-44"
            onChange={(v) => setFilters({ ...filters, person: v, page: 1 })} />
        )}
      </div>

      <Card className="overflow-hidden">
        {q.isError && !data ? (
          <div className="p-5"><LoadError text="Could not load sent emails." onRetry={() => q.refetch()} /></div>
        ) : !data ? (
          <div className="space-y-2 p-4" aria-busy="true" aria-label="Loading sent emails">
            {Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-12" />)}
          </div>
        ) : data.items.length === 0 ? (
          filtered
            ? <EmptyState icon={<Search />} title="No emails found." description="Try another filter." />
            : <EmptyState icon={<Inbox />} title="No emails yet." description="Emails will appear here after they are sent." />
        ) : (
          <div className={cn("relative overflow-x-auto transition-opacity duration-150", q.isPlaceholderData && "opacity-60")} aria-busy={q.isPlaceholderData}>
            <table className="es-table w-full border-separate border-spacing-0 text-sm">
              <caption className="sr-only">Sent emails</caption>
              <thead>
                <tr>
                  {["Email", "Type", "Covers", "Events", "Status", "Sent", "To"].map((h) => (
                    <th key={h} scope="col" className="h-9 whitespace-nowrap border-b border-border px-4 text-left text-[0.78125rem] font-normal text-faint first:pl-5 last:pr-5">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.items.map((r) => <Row key={r.id} r={r} everyone={everyone} search={search} onOpen={() => open(r.id)} />)}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {data && data.total > 0 && (
        <nav aria-label="Pages of sent emails" className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-[0.8125rem] text-muted-foreground" aria-live="polite">{showingText(data.page, data.pageSize, data.items.length, data.total)}</p>
          {pages > 1 && (
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" className="es-target" disabled={filters.page <= 1}
                onClick={() => setFilters({ ...filters, page: filters.page - 1 })}>
                <ChevronLeft aria-hidden /> Previous
              </Button>
              <span className="tabular text-[0.8125rem] text-muted-foreground">Page {Math.min(filters.page, pages)} of {pages}</span>
              <Button variant="outline" size="sm" className="es-target" disabled={filters.page >= pages}
                onClick={() => setFilters({ ...filters, page: filters.page + 1 })}>
                Next <ChevronRight aria-hidden />
              </Button>
            </div>
          )}
        </nav>
      )}

      {openId !== null && <SentDetails key={openId} id={openId} onClose={() => navigate(`${SENT_PATH}${search}`)} />}
    </div>
  );
}

function Row({ r, everyone, search, onOpen }: { r: SentEmail; everyone: boolean; search: string; onOpen: () => void }) {
  const cell = "border-b border-border px-4 py-3 align-top first:pl-5 last:pr-5";
  const from = fromLine(r);
  // The whole row opens the panel; the link in the first cell is how the keyboard gets there.
  return (
    <tr className="es-click" onClick={onOpen}>
      <td className={cn(cell, "min-w-44 max-w-[26rem]")} data-label="Email">
        <span className="block min-w-0">
          <Link id={rowLinkId(r.id)} to={`${SENT_PATH}/${r.id}${search}`} onClick={(e) => e.stopPropagation()}
            className="rounded-sm font-medium text-foreground underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {r.kindName}
          </Link>
          <span className="mt-0.5 block text-[0.8125rem] leading-5 text-muted-foreground">{r.subject}</span>
        </span>
      </td>
      <td className={cn(cell, "whitespace-nowrap")} data-label="Type"><span><TypeBadge type={r.type} /></span></td>
      <td className={cn(cell, "min-w-36 text-[0.8125rem] leading-5 text-muted-foreground")} data-label="Covers">
        <span>{r.type === "CONSOLIDATED" ? formatCovers(r.periodStart, r.periodEnd, r.timeZone) : "—"}</span>
      </td>
      <td className={cn(cell, "whitespace-nowrap")} data-label="Events">
        <span>
          <span className="tabular">{r.eventCount.toLocaleString("en-US")}</span>
          {from && <span className="block text-xs leading-4 text-muted-foreground">{from}</span>}
        </span>
      </td>
      <td className={cn(cell, "whitespace-nowrap")} data-label="Status"><span><StatusBadge s={r} /></span></td>
      <td className={cn(cell, "min-w-32 text-[0.8125rem] leading-5 text-muted-foreground")} data-label="Sent">
        <span>{r.sentAt ? formatAt(r.sentAt, r.timeZone) : "—"}</span>
      </td>
      <td className={cn(cell, "min-w-36 max-w-64 text-[0.8125rem] leading-5")} data-label="To">
        <span className="min-w-0">
          {everyone && r.person && <span className="block font-medium">{r.person.name}</span>}
          <span className={cn("block", everyone && r.person && "text-muted-foreground")}>{r.to}</span>
        </span>
      </td>
    </tr>
  );
}
