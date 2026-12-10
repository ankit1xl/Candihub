/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Users } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { listQuery, useListState } from "@/lib/listState";
import type { CandidateListItem, Paged } from "@/lib/types";
import { cn, formatMonths, relativeTime } from "@/lib/utils";
import { chipsThatFit } from "@/lib/chipFit";
import { Avatar, Badge, Button, Card, EmptyState, ErrorState, PageHeader, Select, Skeleton, Table, Tabs, Td, Th } from "@/components/ui";
import { FilterBar, NoMatches, Pagination, SearchInput } from "@/components/ListControls";
import { DocStatusBadge } from "@/components/domain";
import { describeFilters, ExportButton, exportParams } from "@/components/export/ExportDialog";

interface Brief { id: number; full_name: string | null; email: string | null; phone: string | null; current_title: string | null; location: string | null; created_at: string }
interface IdentityMatchItem { id: number; reason: string; created_at: string; candidate: Brief | null; possible_match: Brief | null }

export default function CandidatesPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as "all" | "duplicates") || "all";
  return (
    <>
      <PageHeader
        title="Candidate database"
        description="Every processed CV, searchable by name, skill, title or experience"
        actions={<Tabs value={tab} onChange={(v) => setParams(v === "all" ? {} : { tab: v })} items={[{ value: "all", label: "All candidates" }, { value: "duplicates", label: "Possible duplicates" }]} />}
      />
      {tab === "all" ? <CandidateTable /> : <DuplicateReview />}
    </>
  );
}

const EXPERIENCE_OPTIONS = [
  { value: "", label: "Any experience" },
  ...[1, 2, 3, 5, 8, 10].map((y) => ({ value: String(y), label: `${y}+ years` })),
];
const SORT_OPTIONS = [
  { value: "recent", label: "Newest first" },
  { value: "name", label: "Name" },
  { value: "experience", label: "Most experience" },
];
const STATUS_OPTIONS = [
  { value: "active", label: "Active" },
  { value: "archived", label: "Archived" },
  { value: "all", label: "All statuses" },
];

function CandidateTable() {
  const list = useListState({ filters: { q: "", skill: "", years: "", sort: "recent", status: "active" } });
  const { q, skill, years, sort, status } = list.filters;
  // Sorting is not filtering: changing only the order keeps "Clear filters" hidden.
  const filtered = Boolean(q || skill || years || status !== "active");

  const qs = listQuery(list, {
    sort, status, q, skill,
    min_experience_months: years && Number(years) > 0 ? Number(years) * 12 : null,
  });
  const res = useQuery({
    queryKey: ["candidates", qs],
    queryFn: () => api.get<Paged<CandidateListItem>>(`/candidates?${qs}`),
    placeholderData: keepPreviousData,
  });
  const clear = () => list.setFilters({ q: "", skill: "", years: "", status: "active" });

  return (
    <Card data-list>
      <FilterBar isFiltered={filtered} onClear={clear} className="border-b border-border">
        <SearchInput className="min-w-55 flex-1" value={q} onChange={(v) => list.setFilter("q", v)} placeholder="Search name, email, title or keywords" label="Search candidates" />
        <SearchInput className="w-56" value={skill} onChange={(v) => list.setFilter("skill", v)} placeholder="Skills, comma separated" label="Filter by skills" />
        <Select className="w-40" value={years} onChange={(v) => list.setFilter("years", v)} options={EXPERIENCE_OPTIONS} aria-label="Minimum experience" />
        <Select className="w-36" value={status} onChange={(v) => list.setFilter("status", v)} options={STATUS_OPTIONS} aria-label="Status" />
        <Select className="w-44" value={sort} onChange={(v) => list.setFilter("sort", v)} options={SORT_OPTIONS} aria-label="Sort" />
        <ExportButton className="ml-auto" request={{ source: "candidates", params: exportParams(qs),
          filters: describeFilters([["Search", q], ["Skills", skill], ["Minimum experience", years, EXPERIENCE_OPTIONS], ["Status", status, STATUS_OPTIONS]]) }} />
      </FilterBar>
      {res.isError ? (
        <div className="p-4"><ErrorState error={res.error} onRetry={() => res.refetch()} /></div>
      ) : res.isLoading ? (
        <div className="space-y-2 p-4">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-12" />)}</div>
      ) : !res.data?.items.length ? (
        filtered ? <NoMatches noun="candidates" onClear={clear} />
          : <EmptyState icon={<Users className="h-5 w-5" />} title="No candidates yet" description="Upload CVs to build the candidate database" />
      ) : (
        <>
          <Table className={cn("transition-opacity duration-150", res.isPlaceholderData && "opacity-60")}>
            <thead>
              {/* Name, role and skills share the room by these shares; the other columns take what their text needs. */}
              <tr><Th className="w-[27%]">Candidate</Th><Th className="w-[19%]">Current role</Th><Th>Experience</Th><Th className="w-[30%]">Skills</Th><Th>Uploaded</Th><Th>Status</Th><Th /></tr>
            </thead>
            <tbody>
              {res.data.items.map((c) => {
                const name = c.full_name || `Candidate #${c.id}`;
                const contact = [c.email, c.location].filter(Boolean).join(" · ");
                return (
                  <tr key={c.id} className="transition-colors hover:bg-hover">
                    <Td className="py-2">
                      <Fluid min="min-w-[11rem]" className="flex items-center gap-3">
                        <Avatar name={c.full_name} />
                        <div className="min-w-0">
                          <Link to={`/candidates/${c.id}`} title={name} className="block truncate font-medium hover:underline">{name}</Link>
                          <p title={contact || undefined} className="truncate text-[0.78125rem] text-faint">{contact || "No contact details"}</p>
                        </div>
                      </Fluid>
                    </Td>
                    <Td className="py-2">
                      <Fluid min="min-w-[7.5rem]">
                        {c.current_title
                          ? <p title={c.current_title} className="line-clamp-2 [overflow-wrap:anywhere]">{c.current_title}</p>
                          : <span className="text-muted-foreground">No title</span>}
                      </Fluid>
                    </Td>
                    <Td className="whitespace-nowrap py-2 tabular">{formatMonths(c.total_experience_months)}</Td>
                    <Td className="py-2"><SkillLine skills={c.skills} total={c.skill_count ?? c.skills.length} /></Td>
                    <Td className="whitespace-nowrap py-2 text-xs text-muted-foreground">{relativeTime(c.uploaded_at ?? c.created_at)}</Td>
                    <Td className="py-2">
                      <div className="flex flex-col items-start gap-1">
                        {c.processing_status ? <DocStatusBadge status={c.processing_status} /> : <span className="text-xs text-muted-foreground">Not processed</span>}
                        {c.status === "archived" && <Badge>Archived</Badge>}
                      </div>
                    </Td>
                    <Td className="py-2 pl-0 text-right"><Link to={`/candidates/${c.id}`}><Button variant="ghost" size="sm">View profile</Button></Link></Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
          <Pagination noun="candidates" page={list.page} pageSize={list.pageSize} total={res.data.total} onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
        </>
      )}
    </Card>
  );
}

/** How many skills a list row shows before "+N". */
/** A table cell's content that takes the column's width instead of setting it: the column is never narrower than
 *  `min` and otherwise follows its share of the table, so long text shortens (ellipsis, line clamp) rather than
 *  widening the table. (The inner box is 0 wide to the table's sizing and stretches to the cell once laid out.) */
function Fluid({ min, className, children }: { min: string; className?: string; children: ReactNode }) {
  return (
    <div className={min}>
      <div className={cn("w-0 min-w-full", className)}>{children}</div>
    </div>
  );
}

/** A candidate's top skills on one line: as many whole chips as the column has room for, then "+N" for the rest
 *  (listed on hover). Chips are measured on an invisible ruler, again whenever the column or the text size changes.
 *  The line is drawn out of flow, so it never widens its column: the column's width decides what is shown. */
function SkillLine({ skills, total }: { skills: string[]; total: number }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const rulerRef = useRef<HTMLDivElement>(null);
  const count = Math.max(total, skills.length);
  const [fit, setFit] = useState(Math.min(3, skills.length));
  const key = skills.join("\n");

  useLayoutEffect(() => {
    const box = boxRef.current;
    const ruler = rulerRef.current;
    if (!box || !ruler) return;
    const measure = () => {
      const items = [...ruler.children] as HTMLElement[];
      const plus = items.pop(); // the ruler ends with the widest "+N"
      if (!plus) return;
      const gap = parseFloat(getComputedStyle(ruler).columnGap) || 0;
      const widths = items.map((el) => el.getBoundingClientRect().width);
      setFit(chipsThatFit(widths, count, plus.getBoundingClientRect().width, gap, box.clientWidth));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(box); // the column narrows or widens
    ro.observe(ruler); // the text size or the font changes
    return () => ro.disconnect();
  }, [key, count]);

  if (!skills.length) return <span className="text-xs text-muted-foreground">No skills found</span>;
  const shown = skills.slice(0, fit);
  const rest = skills.slice(fit);
  const more = count - shown.length;
  const unlisted = count - skills.length; // skills beyond the ones the list sent
  const moreTitle = [rest.join(", "), unlisted > 0 ? `and ${unlisted} more` : ""].filter(Boolean).join(" ");
  return (
    <div ref={boxRef} className="relative h-5.5 min-w-[7rem] overflow-hidden">
      {/* w-max: the ruler is as wide as its chips, never capped by the column, so a font or text size change resizes
          it and the observer measures again */}
      <div ref={rulerRef} aria-hidden className="invisible absolute left-0 top-0 flex w-max gap-1">
        {skills.map((s) => <Badge key={s}>{s}</Badge>)}
        <Badge className="tabular">+{Math.max(count - 1, 0)}</Badge>
      </div>
      <div className="absolute inset-0 flex items-center gap-1">
        {shown.map((s) => (
          <Badge key={s} title={s} className="min-w-0 max-w-max shrink"><span className="truncate">{s}</span></Badge>
        ))}
        {more > 0 && (
          <Badge title={moreTitle} className="shrink-0 tabular">+{more}<span className="sr-only"> more skills</span></Badge>
        )}
      </div>
    </div>
  );
}

function DuplicateReview() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const list = useListState({ filters: {}, pageSize: 10 });
  const qs = listQuery(list, {});
  const res = useQuery({
    queryKey: ["identity-matches", qs],
    queryFn: () => api.get<Paged<IdentityMatchItem>>(`/identity-matches?${qs}`),
    placeholderData: keepPreviousData,
  });
  const merge = useMutation({
    mutationFn: ({ id, keep }: { id: number; keep: number }) => api.post(`/identity-matches/${id}/merge`, { keep_candidate_id: keep }),
    onSuccess: () => {
      toast.success("Candidates merged. The most recent CV is now the active profile.");
      qc.invalidateQueries();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Merge failed"),
  });
  const dismiss = useMutation({
    mutationFn: (id: number) => api.post(`/identity-matches/${id}/dismiss`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["identity-matches"] }),
  });

  if (res.isLoading) return <Skeleton className="h-40" />;
  if (res.isError) return <ErrorState error={res.error} />;
  if (!res.data?.total)
    return <Card><EmptyState icon={<Users className="h-5 w-5" />} title="No possible duplicates" description="When a new CV shares a phone number or exact name with an existing candidate, it appears here for review. Matching e-mail addresses are linked automatically as new CV versions." /></Card>;

  const row = (b: Brief | null) =>
    b && (
      <div className="min-w-0 flex-1 rounded-lg border border-border p-3">
        <Link to={`/candidates/${b.id}`} className="font-medium hover:underline">{b.full_name || `Candidate #${b.id}`}</Link>
        <p className="text-xs text-muted-foreground">{b.current_title || "No title"}</p>
        <p className="mt-1 text-xs text-muted-foreground">{[b.email, b.phone, b.location].filter(Boolean).join(" · ") || "No contact details"}</p>
        <p className="text-xs text-muted-foreground">Added {relativeTime(b.created_at)}</p>
      </div>
    );

  return (
    <div className="space-y-4" data-list>
      {res.data.items.map((m) => (
        <Card key={m.id} className="p-4">
          <div className="mb-3 flex items-center justify-between">
            <Badge tone="warning">{m.reason}</Badge>
            <span className="text-xs text-muted-foreground">{relativeTime(m.created_at)}</span>
          </div>
          <div className="flex flex-col gap-3 md:flex-row">{row(m.candidate)}{row(m.possible_match)}</div>
          {can("recruiter") && m.candidate && m.possible_match && (
            <div className="mt-3 flex flex-wrap justify-end gap-2">
              <Button variant="ghost" size="sm" onClick={() => dismiss.mutate(m.id)}>Different people</Button>
              <Button variant="outline" size="sm" loading={merge.isPending} onClick={() => merge.mutate({ id: m.id, keep: m.possible_match!.id })}>
                Same person: merge into older record
              </Button>
            </div>
          )}
        </Card>
      ))}
      {res.data.total > 0 && <Card>
        <Pagination className="border-t-0" noun="possible duplicates" page={list.page} pageSize={list.pageSize} total={res.data.total} onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
      </Card>}
    </div>
  );
}
