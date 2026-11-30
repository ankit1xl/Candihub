/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { Fragment, useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowLeft, Columns3, ExternalLink, FileSearch, Loader2, Star, Users, X } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { JobDetail, MatchPage, MatchResultItem } from "@/lib/types";
import { cn, formatMonths, relativeTime } from "@/lib/utils";
import { Avatar, Badge, Button, Card, CardBody, CardHeader, EmptyState, ErrorState, PageHeader, Select, Skeleton, Table, Tabs, Td, Th } from "@/components/ui";
import { FilterBar, NoMatches, Pagination, SearchInput } from "@/components/ListControls";
import { listQuery, useListState } from "@/lib/listState";
import { CriterionBar, DocumentPreview, MandatoryBadge, ScoreDial, mandatoryItemLabel } from "@/components/domain";
import { BandBadge, CRITERIA, GROUP_LEGEND, GroupChip, ScoringModelCard } from "@/components/ScoringModel";
import { describeFilters, ExportButton, exportParams } from "@/components/export/ExportDialog";

const MANDATORY_OPTIONS = [
  { value: "", label: "All mandatory statuses" },
  { value: "met,none", label: "Mandatory met" },
  { value: "met,none,requires_verification", label: "Met or needs verification" },
  { value: "not_met,missing_evidence", label: "Not met or missing" },
];

export default function MatchingPage() {
  const { id } = useParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const { can } = useAuth();

  const job = useQuery({ queryKey: ["job", id], queryFn: () => api.get<JobDetail>(`/jobs/${id}`) });

  const list = useListState({ filters: { q: "", mandatory: "", min: "" }, pageSize: 50 });
  const { q, mandatory, min: minScore } = list.filters;
  const [selected, setSelected] = useState<number[]>([]);
  const [detail, setDetail] = useState<MatchResultItem | null>(null);

  const filterQs = listQuery(list, { q, mandatory, min_score: minScore });

  // Every candidate is scored automatically when their CV is processed or the job is confirmed.
  const data = useQuery({
    queryKey: ["job-scores", id, filterQs],
    queryFn: () => api.get<MatchPage>(`/jobs/${id}/scores?${filterQs}`),
    enabled: job.data?.status === "ready",
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.updating ? 3000 : 30000),
  });

  const shortlist = useMutation({
    mutationFn: (r: MatchResultItem) =>
      r.shortlisted ? api.del(`/jobs/${id}/shortlist/${r.candidate_id}`) : api.post(`/jobs/${id}/shortlist`, { candidate_id: r.candidate_id, match_score: r.documented_match_score }),
    onSuccess: (_d, r) => {
      toast.success(r.shortlisted ? "Removed from shortlist" : "Added to shortlist");
      qc.invalidateQueries({ queryKey: ["job-scores", id] });
      qc.invalidateQueries({ queryKey: ["shortlist", id] });
      if (detail?.candidate_id === r.candidate_id) setDetail({ ...detail, shortlisted: !r.shortlisted });
    },
  });

  const shortlistQ = useQuery({ queryKey: ["shortlist", id], queryFn: () => api.get<{ items: { candidate_id: number; candidate_name: string | null; current_role: string | null; match_score: number | null }[] }>(`/jobs/${id}/shortlist`) });

  if (job.isError) return <ErrorState error={job.error} />;
  if (!job.data) return <Skeleton className="h-96" />;
  const j = job.data;

  if (j.status !== "ready") {
    return (
      <Card>
        <EmptyState icon={<FileSearch className="h-5 w-5" />} title="Confirm the job requirements first"
          description="Candidate matching uses the confirmed requirements of the job description"
          action={<Link to={`/jobs/${id}`}><Button>Review requirements</Button></Link>} />
      </Card>
    );
  }

  const page = data.data;
  const results = page?.results ?? [];
  const total = page?.total ?? 0;
  const toggleSelect = (cid: number) => setSelected((s) => (s.includes(cid) ? s.filter((x) => x !== cid) : s.length >= 4 ? s : [...s, cid]));
  const groups = (kind: string) => j.requirements.filter((r) => r.kind === kind);

  return (
    <>
      <PageHeader
        eyebrow={<Link to={`/jobs/${id}`} className="group inline-flex items-center gap-1 transition-colors hover:text-foreground"><ArrowLeft className="h-3.5 w-3.5 transition-transform group-hover:-translate-x-0.5" /> Matching workspace</Link>}
        title={j.title}
        actions={selected.length >= 2 && (
          <Button className="anim-enter" onClick={() => nav(`/compare?job=${id}&ids=${selected.join(",")}`)}><Columns3 /> Compare {selected.length}</Button>
        )}
      />
      <div className="rise -mt-4 mb-6 flex flex-wrap items-center gap-2" style={{ ["--i" as string]: 1 }}>
        <Pill><span className="h-1.5 w-1.5 rounded-full bg-success" /> Open for scoring</Pill>
        {j.min_experience_months ? <Pill>{formatMonths(j.min_experience_months)} minimum experience</Pill> : null}
        {groups("required_skill").length > 0 && <Pill>{groups("required_skill").length} required skill groups</Pill>}
        {page && (
          <Pill>
            {page.updating
              ? <><Loader2 className="h-3 w-3 animate-spin text-primary" /> updating scores…</>
              : <span><span className="tabular">{page.run.pool_size}</span> candidates scored{page.run.created_at && <> · updated {relativeTime(page.run.created_at)}</>}</span>}
          </Pill>
        )}
      </div>

      <div className="grid grid-cols-1 gap-3 2xl:grid-cols-[minmax(0,1fr)_300px]">
        <Card data-list className="rise min-w-0" style={{ ["--i" as string]: 2 }}>
          <FilterBar isFiltered={list.isFiltered} onClear={list.clear} className="py-3.5">
            <Tabs value={(["", "50", "65", "80"].includes(minScore) ? minScore : "") as ScoreFilter} onChange={(v) => list.setFilter("min", v)}
              items={[{ value: "", label: "All" }, { value: "50", label: "Partial 50+" }, { value: "65", label: "Good 65+" }, { value: "80", label: "Strong 80+" }]} />
            <SearchInput className="min-w-45 flex-1" value={q} onChange={(v) => list.setFilter("q", v)} placeholder="Search candidates" />
            <Select size="sm" className="w-auto min-w-55" value={mandatory} onChange={(v) => list.setFilter("mandatory", v)}
              options={MANDATORY_OPTIONS} aria-label="Mandatory status filter" />
            <ExportButton className="ml-auto" request={{ source: "job-scores", params: { job_id: String(id), ...exportParams(filterQs) }, selection: selected,
              filters: describeFilters([["Search", q], ["Mandatory requirements", mandatory, MANDATORY_OPTIONS], ["Minimum score", minScore]]) }} />
          </FilterBar>

          {data.isError ? (
            <div className="px-5 pb-5"><ErrorState error={data.error} /></div>
          ) : !page ? (
            <div className="space-y-2 px-5 pb-5">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-16" />)}</div>
          ) : results.length === 0 ? (
            page.run.pool_size === 0 ? (
              <EmptyState icon={page.updating ? <Loader2 className="animate-spin" /> : <Users />}
                title={page.updating ? "Scoring candidates…" : "No candidates yet"}
                description={page.updating ? "Every candidate is being scored against this job. Results appear here automatically."
                  : "Upload CVs or connect the Gmail pipeline. Every new CV is scored against this job automatically."} />
            ) : <NoMatches noun="candidates" onClear={list.clear} />
          ) : (
            <>
              <Table className={cn("tbl-wide transition-opacity duration-150", data.isPlaceholderData && "opacity-60")}>
                <thead>
                  <tr>
                    <Th className="w-10 pr-0"><span className="sr-only">Select</span></Th>
                    <Th className="w-10 pl-2">#</Th>
                    <Th>Candidate</Th>
                    <Th>Score</Th>
                    <Th className="min-w-45">Breakdown</Th>
                    <Th>Skill groups</Th>
                    <Th className="w-12 px-2"><span className="sr-only">Shortlist</span></Th>
                  </tr>
                </thead>
                <tbody>
                  {results.map((r, i) => (
                    <tr key={`${list.offset}-${r.candidate_id}`} onClick={() => setDetail(r)}
                      className={cn("cursor-pointer transition-colors", detail?.candidate_id === r.candidate_id ? "bg-primary-soft" : "hover:bg-hover")}>
                      <Td className="pr-0">
                        <input type="checkbox" aria-label="Select for comparison" checked={selected.includes(r.candidate_id)} onClick={(e) => e.stopPropagation()} onChange={() => toggleSelect(r.candidate_id)} />
                      </Td>
                      <Td className="tabular pl-2 text-faint">{r.rank}</Td>
                      <Td>
                        <div className="flex min-w-0 items-center gap-3">
                          <Avatar name={r.candidate_name} size={34} />
                          <div className="min-w-0">
                            <p className="[overflow-wrap:anywhere] font-medium">{r.candidate_name || `Candidate #${r.candidate_id}`}</p>
                            <p className="max-w-[13.75rem] [overflow-wrap:anywhere] text-[0.78125rem] text-faint">{r.current_role || "No role listed"} · {formatMonths(r.relevant_experience_months)} relevant</p>
                            <div className="mt-1"><MandatoryBadge status={r.mandatory_requirement_status} /></div>
                          </div>
                        </div>
                      </Td>
                      <Td>
                        <div className="flex items-center gap-3">
                          <ScoreDial score={r.documented_match_score} upper={r.score_upper_bound} size={46} delay={150 + Math.min(i, 8) * 60} />
                          <BandBadge band={r.band} label={r.band_label.replace(/ match$/i, "")} />
                        </div>
                      </Td>
                      <Td>
                        <div className="grid w-45 grid-cols-[44px_1fr_22px] items-center gap-x-2 gap-y-1 text-[0.71875rem]">
                          {CRITERIA.filter((c) => r.criteria[c.key]?.applicable).map((c) => (
                            <Fragment key={c.key}>
                              <span className="[overflow-wrap:anywhere] text-faint">{c.short}</span>
                              <span className="h-1 overflow-hidden rounded-full bg-muted">
                                <span className="anim-grow-x block h-full rounded-full bg-foreground/35" style={{ width: `${r.criteria[c.key].score}%`, ["--i" as string]: Math.min(i, 8) }} />
                              </span>
                              <span className="tabular text-right text-muted-foreground">{Math.round(r.criteria[c.key].score)}</span>
                            </Fragment>
                          ))}
                        </div>
                      </Td>
                      <Td>
                        <div className="flex max-w-[15.625rem] flex-wrap gap-1">
                          {r.required_groups.filter((g) => g.credit >= 25).sort((a, b) => b.credit - a.credit).slice(0, 4).map((g) => <GroupChip key={g.id} name={g.name} status={g.status} />)}
                          {r.missing_skills.length > 0 && <span className="w-full text-xs text-faint">{r.missing_skills.length} of {r.required_groups.length} without evidence</span>}
                        </div>
                      </Td>
                      <Td className="px-2">
                        {can("recruiter") && <StarButton on={r.shortlisted} onClick={() => shortlist.mutate(r)} />}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
              <Pagination noun="candidates" page={list.page} pageSize={list.pageSize} total={total} onPageChange={list.setPage} onPageSizeChange={list.setPageSize} />
            </>
          )}
        </Card>

        <div className="grid content-start gap-3 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-1">
          <Card className="rise" style={{ ["--i" as string]: 3 }}>
            <CardHeader title={`Shortlist (${shortlistQ.data?.items.length ?? 0})`} />
            {shortlistQ.data?.items.length ? (
              <ul className="px-2 pb-2">
                {shortlistQ.data.items.map((s) => (
                  <li key={s.candidate_id}>
                    <Link to={`/candidates/${s.candidate_id}`} className="flex items-center gap-3 rounded-[10px] px-3 py-2 text-sm transition-colors hover:bg-hover">
                      <Avatar name={s.candidate_name} size={26} />
                      <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{s.candidate_name || `Candidate #${s.candidate_id}`}</span>
                      <span className="tabular text-xs text-faint">{s.match_score !== null ? Math.round(s.match_score) : "Not scored"}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : <CardBody><p className="text-[0.8125rem] text-faint">Star candidates in the ranking to shortlist them</p></CardBody>}
          </Card>
          <Card className="rise" style={{ ["--i" as string]: 4 }}>
            <CardHeader title="Requirements" />
            <CardBody className="space-y-4 text-[0.8125rem]">
              <ReqGroups title="Required skill groups" items={groups("required_skill")} />
              <ReqGroups title="Preferred skill groups" items={groups("preferred_skill")} />
              {groups("responsibility").length > 0 && (
                <div>
                  <p className="mb-2 text-xs text-faint">Responsibilities</p>
                  <ul className="space-y-1.5">{groups("responsibility").map((r) => <li key={r.id} className="flex gap-2.5 leading-5"><span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-faint" />{r.text}</li>)}</ul>
                </div>
              )}
            </CardBody>
          </Card>
          <div className="rise" style={{ ["--i" as string]: 5 }}><ScoringModelCard compact /></div>
        </div>
      </div>

      {detail && <ResultDrawer r={detail} onClose={() => setDetail(null)} onShortlist={() => shortlist.mutate(detail)} canEdit={can("recruiter")} />}
    </>
  );
}

type ScoreFilter = "" | "50" | "65" | "80";

function Pill({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex min-h-6 max-w-full items-center gap-1.5 rounded-[7px] bg-sunken px-2.5 py-0.5 text-[0.78125rem] leading-[1.125rem] [overflow-wrap:anywhere] text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
      {children}
    </span>
  );
}

function StarButton({ on, onClick, label = true }: { on: boolean; onClick: () => void; label?: boolean }) {
  const [pop, setPop] = useState(0);
  return (
    <Button variant="ghost" size="icon" aria-label={on ? "Remove from shortlist" : "Add to shortlist"} aria-pressed={on}
      title={label ? (on ? "Remove from shortlist" : "Add to shortlist") : undefined}
      onClick={(e) => { e.stopPropagation(); setPop((p) => p + 1); onClick(); }}
      className={cn(on ? "text-warning" : "text-faint hover:text-foreground")}>
      <Star key={pop} className={cn(on && "fill-current", pop > 0 && "anim-pop")} />
    </Button>
  );
}

function ReqGroups({ title, items }: { title: string; items: JobDetail["requirements"] }) {
  if (!items.length) return null;
  return (
    <div>
      <p className="mb-2 text-xs text-faint">{title}</p>
      <ul className="space-y-2">
        {items.map((g) => (
          <li key={g.id}>
            <span className="font-medium">{g.text}</span>
            {g.is_core && <Badge tone="primary" className="ml-1.5">Core</Badge>}
            {g.is_mandatory && <Badge tone="warning" className="ml-1">Mandatory</Badge>}
            {g.items.length > 1 && <p className="text-xs leading-5 text-faint">{g.items.map((i) => i.name).join(" · ")}</p>}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ResultDrawer({ r, onClose, onShortlist, canEdit }: { r: MatchResultItem; onClose: () => void; onShortlist: () => void; canEdit: boolean }) {
  const [preview, setPreview] = useState<{ text?: string } | null>(null);
  const [leaving, setLeaving] = useState(false);
  const close = useCallback(() => {
    setLeaving(true);
    window.setTimeout(onClose, 260);
  }, [onClose]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !preview && close();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [close, preview]);

  return (
    <>
      <div className={cn("anim-fade fixed inset-0 z-30 bg-black/25 transition-opacity duration-300", leaving && "opacity-0")} onClick={close} />
      <aside
        className={cn(
          "anim-slide-in fixed bottom-2 right-2 top-2 z-40 flex w-[min(576px,calc(100vw-16px))] flex-col overflow-hidden rounded-2xl bg-panel shadow-pop transition-[translate,opacity] duration-[260ms] ease-drawer",
          leaving && "translate-x-[calc(100%+16px)]",
        )}
        aria-label="Candidate match details"
      >
        <div className="flex items-center gap-4 border-b border-border px-6 py-5">
          <ScoreDial key={`dial-${r.candidate_id}`} score={r.documented_match_score} upper={r.score_upper_bound} size={72} delay={200} />
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2"><span className="tabular text-xs text-faint">Rank #{r.rank}</span><BandBadge band={r.band} label={r.band_label} /></div>
            <h2 className="[overflow-wrap:anywhere] text-xl font-medium leading-7 tracking-[-0.01em]">{r.candidate_name || `Candidate #${r.candidate_id}`}</h2>
            <p className="[overflow-wrap:anywhere] text-[0.8125rem] text-faint">{r.current_role || "No role listed"}{r.location ? ` · ${r.location}` : ""}</p>
          </div>
          <Button variant="ghost" size="icon" onClick={close} aria-label="Close" className="text-faint hover:text-foreground"><X /></Button>
        </div>
        <div key={r.candidate_id} className="anim-fade flex-1 space-y-7 overflow-y-auto px-6 py-6">
          <div className="flex flex-wrap gap-2">
            <Link to={`/candidates/${r.candidate_id}`}><Button variant="outline" size="sm"><ExternalLink /> Full profile</Button></Link>
            {r.active_document_id && <Button variant="outline" size="sm" onClick={() => setPreview({})}><FileSearch /> View CV</Button>}
            {canEdit && <Button size="sm" variant={r.shortlisted ? "secondary" : "primary"} onClick={onShortlist}><Star className={cn(r.shortlisted && "fill-warning text-warning")} /> {r.shortlisted ? "Shortlisted" : "Shortlist"}</Button>}
          </div>

          <section>
            <h3 className="mb-3 text-[0.8125rem] font-medium text-muted-foreground">Why this score</h3>
            <ul className="space-y-2 text-sm leading-6">{r.summary.map((s, i) => <li key={i} className="flex gap-3"><span className="mt-2.75 h-1 w-1 shrink-0 rounded-full bg-faint" />{s}</li>)}</ul>
            <p className="mt-2 text-xs leading-5 text-faint">The score measures documented alignment with the job requirements, not the probability of success in the role.</p>
          </section>

          <section className="space-y-3.5">
            <h3 className="text-[0.8125rem] font-medium text-muted-foreground">Criterion breakdown</h3>
            {CRITERIA.map((c) => {
              const cr = r.criteria[c.key];
              return cr ? <CriterionBar key={c.key} label={c.label} score={cr.score} upper={cr.upper} applicable={cr.applicable} weight={cr.weight} /> : null;
            })}
          </section>

          {r.mandatory_items.length > 0 && (
            <section>
              <h3 className="mb-3 text-[0.8125rem] font-medium text-muted-foreground">Mandatory requirements</h3>
              <ul className="space-y-2">
                {r.mandatory_items.map((m) => (
                  <li key={m.requirement} className="flex items-center justify-between gap-2 text-sm">
                    <span>{m.requirement}</span>
                    <MandatoryBadge status={m.status} />
                  </li>
                ))}
              </ul>
              {r.mandatory_items.some((m) => m.status === "missing_evidence") && (
                <p className="mt-2 text-xs text-faint">"{mandatoryItemLabel("missing_evidence")}" means the CV does not mention it. That is not a confirmed mismatch.</p>
              )}
            </section>
          )}

          <section className="space-y-3">
            <h3 className="text-[0.8125rem] font-medium text-muted-foreground">Skill groups</h3>
            <GroupList groups={r.required_groups} />
            {r.preferred_groups.length > 0 && (
              <>
                <p className="pt-1 text-xs text-faint">Preferred</p>
                <GroupList groups={r.preferred_groups} />
              </>
            )}
            <p className="text-xs leading-5 text-faint">{GROUP_LEGEND}</p>
          </section>

          <section>
            <h3 className="mb-3 text-[0.8125rem] font-medium text-muted-foreground">Supporting evidence from the CV</h3>
            {r.supporting_evidence.length === 0 ? <p className="text-sm text-faint">No direct evidence quotes available</p> : (
              <ul className="space-y-2.5">
                {r.supporting_evidence.map((e, i) => (
                  <li key={i} className="rounded-xl bg-sunken p-4 shadow-[inset_0_0_0_1px_var(--border)]">
                    <div className="mb-2 flex items-center justify-between gap-2 text-xs">
                      <span className="text-faint">{e.requirement}</span>
                      <span className="tabular font-medium">
                        {e.kind === "responsibility" ? `${Math.round(e.normalized_score ?? 0)} / 100` : `${e.credit ?? 0}%`}
                      </span>
                    </div>
                    {e.matched_items && e.matched_items.length > 0 && <p className="mb-1 text-xs text-faint">Matched: {e.matched_items.join(", ")}</p>}
                    <p className="text-[0.84375rem] leading-[1.375rem] text-muted-foreground">“<span className="evidence-mark">{e.cv_text}</span>”</p>
                    {r.active_document_id && (
                      <button type="button" className="mt-2 text-xs text-primary hover:underline" onClick={() => setPreview({ text: e.cv_text.replace(/^…|…$/g, "").slice(0, 80) })}>Find in CV</button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </aside>
      <DocumentPreview documentId={r.active_document_id} open={!!preview} onClose={() => setPreview(null)} highlight={preview?.text} />
    </>
  );
}

function GroupList({ groups }: { groups: MatchResultItem["required_groups"] }) {
  return (
    <ul className="space-y-2">
      {groups.map((g, i) => (
        <li key={g.id} className="flex items-center justify-between gap-3">
          <GroupChip name={g.name} status={g.status} matched={g.matched_items} credit={g.credit} />
          <div className="flex w-28 shrink-0 items-center gap-2">
            <div className="h-1 flex-1 overflow-hidden rounded-full bg-muted">
              <div className="anim-grow-x h-full rounded-full bg-foreground/35" style={{ width: `${g.credit}%`, ["--i" as string]: i }} />
            </div>
            <span className="tabular w-9 text-right text-xs text-faint">{g.credit}%</span>
          </div>
        </li>
      ))}
    </ul>
  );
}
