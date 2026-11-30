/* featureos:global-header@1.0.0 */
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, ArrowLeft, Award, Briefcase, CheckCircle2, Eye, FileText, FolderGit2, GraduationCap, Mail, MapPin, Pencil, Phone, ShieldAlert, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { CandidateJobScoreItem, CandidateProfile } from "@/lib/types";
import { formatDate, formatMonthYear, formatMonths, relativeTime } from "@/lib/utils";
import { Avatar, Badge, Button, Card, CardBody, CardHeader, Dialog, ErrorState, Input, Label, Skeleton } from "@/components/ui";
import { DocStatusBadge, DocumentPreview, MandatoryBadge, ScoreDial, SkillChip } from "@/components/domain";
import { BandBadge } from "@/components/ScoringModel";
import { AISummaryButton, AISummaryDialog, useAISummary } from "@/components/AISummary";

export default function CandidateProfilePage() {
  const { id } = useParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const { can } = useAuth();
  const [preview, setPreview] = useState<{ doc: number; page?: number; text?: string } | null>(null);
  const [editing, setEditing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const q = useQuery({ queryKey: ["candidate", id], queryFn: () => api.get<CandidateProfile>(`/candidates/${id}`) });
  const scores = useQuery({
    queryKey: ["candidate-scores", id],
    queryFn: () => api.get<{ items: CandidateJobScoreItem[]; updating: boolean; ready_jobs: number }>(`/candidates/${id}/scores`),
    refetchInterval: (s) => (s.state.data?.updating ? 4000 : false),
  });
  const del = useMutation({
    mutationFn: () => api.del(`/candidates/${id}`),
    onSuccess: () => {
      toast.success("Candidate and all associated data deleted");
      qc.invalidateQueries();
      nav("/candidates");
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Delete failed"),
  });
  const ai = useAISummary(id, can("recruiter"));
  const archive = useMutation({
    mutationFn: (status: string) => api.patch(`/candidates/${id}`, { status }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["candidate", id] });
      qc.invalidateQueries({ queryKey: ["candidate-scores", id] });
      qc.invalidateQueries({ queryKey: ["ai-summary", id] });
    },
  });

  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data) return <div className="space-y-4"><Skeleton className="h-32" /><Skeleton className="h-96" /></div>;
  const c = q.data;
  const documented = c.skills.filter((s) => s.evidence_status === "documented");
  const listed = c.skills.filter((s) => s.evidence_status === "self_reported");
  const activeDoc = c.active_document_id;

  return (
    <>
      <Link to="/candidates" className="group mb-3 inline-flex items-center gap-1 text-[0.8125rem] text-faint transition-colors hover:text-foreground"><ArrowLeft className="h-3.5 w-3.5 transition-transform group-hover:-translate-x-0.5" /> Candidates</Link>

      <Card className="mb-6 p-6">
        {/* Name and title keep their natural width; the buttons sit beside them and move below only when the
            row is too narrow. The contact line uses the full width of the card. */}
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-4">
          <div className="flex min-w-0 flex-[1_1_auto] items-center gap-4">
            <Avatar name={c.full_name} size={56} />
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <h1 className="text-[1.75rem] font-medium leading-9 tracking-[-0.02em] [overflow-wrap:anywhere]">{c.full_name || `Candidate #${c.id}`}</h1>
                {c.status === "archived" && <Badge>Archived</Badge>}
              </div>
              <p className="text-sm text-muted-foreground [overflow-wrap:anywhere]">{c.current_title || "No current title"}</p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <AISummaryButton ai={ai} />
            {activeDoc && <Button variant="outline" onClick={() => setPreview({ doc: activeDoc })}><Eye className="h-4 w-4" /> View CV</Button>}
            {can("recruiter") && <Button variant="outline" onClick={() => setEditing(true)}><Pencil className="h-4 w-4" /> Edit</Button>}
            {can("recruiter") && (
              <Button variant="ghost" onClick={() => archive.mutate(c.status === "archived" ? "active" : "archived")}>
                {c.status === "archived" ? "Restore" : "Archive"}
              </Button>
            )}
            {can("recruiter") && <Button variant="ghost" className="text-destructive" onClick={() => setConfirmDelete(true)}><Trash2 className="h-4 w-4" /> Delete</Button>}
          </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-x-5 gap-y-1.5 text-[0.8125rem] text-muted-foreground sm:pl-18">
          {c.email && <span className="inline-flex min-w-0 items-center gap-1.5 [overflow-wrap:anywhere]"><Mail className="h-3.5 w-3.5 shrink-0" />{c.email}</span>}
          {c.phone && <span className="inline-flex items-center gap-1.5"><Phone className="h-3.5 w-3.5 shrink-0" />{c.phone}</span>}
          {c.location && <span className="inline-flex items-center gap-1.5"><MapPin className="h-3.5 w-3.5 shrink-0" />{c.location}</span>}
          <span className="inline-flex items-center gap-1.5"><Briefcase className="h-3.5 w-3.5 shrink-0" />{formatMonths(c.total_experience_months)} total experience</span>
        </div>
        {(c.security_flags.length > 0 || c.identity_suggestions.length > 0) && (
          <div className="mt-4 space-y-2">
            {c.security_flags.length > 0 && (
              <div className="flex items-start gap-2 rounded-md bg-warning-soft px-3 py-2 text-xs text-warning">
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
                <span>Security checks flagged this CV: {c.security_flags.join(", ")}. Hidden text and embedded instructions were excluded from processing.</span>
              </div>
            )}
            {c.identity_suggestions.map((s) => (
              <div key={s.id} className="flex items-center gap-2 rounded-md bg-muted px-3 py-2 text-xs">
                <AlertTriangle className="h-4 w-4 text-warning" />
                Possible duplicate of <Link className="font-medium text-primary hover:underline" to={`/candidates/${s.other_candidate_id}`}>candidate #{s.other_candidate_id}</Link> ({s.reason}).
                <Link to="/candidates?tab=duplicates" className="ml-auto text-primary hover:underline">Review</Link>
              </div>
            ))}
          </div>
        )}
      </Card>

      <AISummaryDialog ai={ai} canWrite={can("recruiter")} scores={scores.data?.items} name={c.full_name || `Candidate #${c.id}`} />

      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div className="space-y-6">
          {c.summary && (
            <Card>
              <CardHeader title="Professional summary" />
              <CardBody><p className="text-sm leading-relaxed">{c.summary}</p></CardBody>
            </Card>
          )}

          <Card>
            <CardHeader title="Employment history" description="Durations are calculated from the CV dates; overlapping roles are counted once in totals" />
            {c.experience.length === 0 ? (
              <CardBody><p className="text-sm text-muted-foreground">No employment history found in the CV.</p></CardBody>
            ) : (
              <ol className="divide-y divide-border">
                {c.experience.map((e) => (
                  <li key={e.id} className="px-5 py-4">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <div>
                        <p className="text-sm font-medium">{e.title || "Untitled role"}</p>
                        <p className="text-sm text-muted-foreground">{[e.company, e.location].filter(Boolean).join(" · ")}</p>
                      </div>
                      <div className="text-right text-xs text-muted-foreground">
                        <p>{formatMonthYear(e.start_date)} – {e.is_current ? "Present" : formatMonthYear(e.end_date)}</p>
                        <p>
                          {e.duration_months !== null ? formatMonths(e.duration_months) : "Duration unknown"}
                          {e.date_precision === "year" && " (approx.)"}
                        </p>
                      </div>
                    </div>
                    {e.responsibilities.length > 0 && (
                      <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">{e.responsibilities.map((r, i) => <li key={i}>{r}</li>)}</ul>
                    )}
                    {e.achievements.length > 0 && (
                      <ul className="mt-2 space-y-1 text-sm">{e.achievements.map((r, i) => <li key={i} className="flex gap-2"><Award className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />{r}</li>)}</ul>
                    )}
                    {e.skills_used.length > 0 && <div className="mt-2 flex flex-wrap gap-1">{e.skills_used.map((s) => <Badge key={s}>{s}</Badge>)}</div>}
                    {e.evidence?.source_page && activeDoc && (
                      <button className="mt-2 text-xs text-primary hover:underline" onClick={() => setPreview({ doc: activeDoc, page: e.evidence!.source_page! })}>Source: page {e.evidence.source_page}</button>
                    )}
                  </li>
                ))}
              </ol>
            )}
          </Card>

          {c.projects.length > 0 && (
            <Card>
              <CardHeader title="Projects" />
              <ul className="divide-y divide-border">
                {c.projects.map((p) => (
                  <li key={p.id} className="px-5 py-4">
                    <p className="flex items-center gap-2 text-sm font-medium"><FolderGit2 className="h-4 w-4 text-muted-foreground" />{p.name || "Project"}</p>
                    {p.description && <p className="mt-1 text-sm">{p.description}</p>}
                    {p.achievements.length > 0 && <ul className="mt-1 list-disc pl-5 text-sm">{p.achievements.map((a, i) => <li key={i}>{a}</li>)}</ul>}
                    {p.technologies.length > 0 && <div className="mt-2 flex flex-wrap gap-1">{p.technologies.map((t) => <Badge key={t}>{t}</Badge>)}</div>}
                  </li>
                ))}
              </ul>
            </Card>
          )}

          <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
            <Card>
              <CardHeader title="Education" />
              <CardBody className="space-y-3">
                {c.education.length === 0 ? <p className="text-sm text-muted-foreground">None listed</p> : c.education.map((e) => (
                  <div key={e.id} className="flex gap-2 text-sm">
                    <GraduationCap className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                    <div>
                      <p className="font-medium">{[e.degree, e.field_of_study].filter(Boolean).join(", ") || "Qualification"}</p>
                      <p className="text-xs text-muted-foreground">{[e.institution, e.end_year].filter(Boolean).join(" · ")}</p>
                    </div>
                  </div>
                ))}
              </CardBody>
            </Card>
            <Card>
              <CardHeader title="Certifications" />
              <CardBody className="space-y-2">
                {c.certifications.length === 0 ? <p className="text-sm text-muted-foreground">None listed</p> : c.certifications.map((x) => (
                  <div key={x.id} className="text-sm">
                    <p className="font-medium">{x.name}</p>
                    <p className="text-xs text-muted-foreground">{[x.issuer, x.year].filter(Boolean).join(" · ")}</p>
                  </div>
                ))}
              </CardBody>
            </Card>
          </div>
        </div>

        <div className="space-y-6">
          <Card>
            <CardHeader title="Skills & evidence" description="Documented skills are supported by work or project descriptions" />
            <CardBody className="space-y-4">
              <SkillGroup title="Documented" icon={<CheckCircle2 className="h-3.5 w-3.5 text-success" />} skills={documented} status="documented"
                onEvidence={(s) => activeDoc && s.evidence && setPreview({ doc: activeDoc, page: s.evidence.source_page ?? 1, text: s.evidence.text })} />
              <SkillGroup title="Listed only (verify)" icon={<AlertTriangle className="h-3.5 w-3.5 text-warning" />} skills={listed} status="self_reported"
                onEvidence={(s) => activeDoc && s.evidence && setPreview({ doc: activeDoc, page: s.evidence.source_page ?? 1, text: s.evidence.text })} />
              {c.skills.length === 0 && <p className="text-sm text-muted-foreground">No skills extracted.</p>}
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="CV versions" />
            <ul className="divide-y divide-border">
              {c.documents.map((d) => (
                <li key={d.id} className="flex items-center justify-between gap-2 px-5 py-3">
                  <div className="min-w-0">
                    <p className="flex items-center gap-2 [overflow-wrap:anywhere] text-sm font-medium">
                      <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                      <span className="[overflow-wrap:anywhere]">{d.filename}</span>
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {d.is_duplicate ? "Duplicate upload" : `Version ${d.version_number ?? "unknown"}`}{d.is_active && " · Active"} · {formatDate(d.created_at)}
                      {d.source === "email" && " · received by e-mail"}
                    </p>
                  </div>
                  <div className="flex items-center gap-1">
                    <DocStatusBadge status={d.status} />
                    {!d.is_duplicate && <Button variant="ghost" size="icon" onClick={() => setPreview({ doc: d.id })} aria-label="Preview"><Eye className="h-4 w-4" /></Button>}
                  </div>
                </li>
              ))}
            </ul>
          </Card>

          <Card>
            <CardHeader title="Job match scores" description="Scored automatically against every open job" />
            {!scores.data ? <CardBody><Skeleton className="h-16" /></CardBody>
              : scores.data.items.length === 0 ? (
                <CardBody><p className="text-sm text-muted-foreground">
                  {c.status !== "active" ? "Archived candidates are not scored."
                    : scores.data.updating ? "Scoring in progress…"
                    : scores.data.ready_jobs === 0 ? "No open jobs yet. Confirm a job description and this candidate is scored automatically."
                    : "Not scored yet."}
                </p></CardBody>
              ) : (
                <ul className="divide-y divide-border">
                  {scores.data.items.map((m) => (
                    <li key={m.job_id}>
                      <Link to={`/jobs/${m.job_id}/match`} className="flex items-center gap-3 px-5 py-3 hover:bg-muted">
                        <ScoreDial score={m.score} upper={m.upper} size={40} delay={200} />
                        <div className="min-w-0 flex-1">
                          <p className="[overflow-wrap:anywhere] text-sm font-medium">{m.job_title}</p>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1">
                            <BandBadge band={m.band} label={m.band_label} />
                            <MandatoryBadge status={m.mandatory_status} />
                          </div>
                        </div>
                        <span className="whitespace-nowrap text-xs text-muted-foreground">{relativeTime(m.computed_at)}</span>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
          </Card>

          {c.verification_notes.length > 0 && (
            <Card>
              <CardHeader title="Extraction checks" description="Values the AI returned that could not be found in the CV were discarded" />
              <CardBody>
                <ul className="space-y-1 text-xs text-muted-foreground">{c.verification_notes.map((n, i) => <li key={i} className="[overflow-wrap:anywhere]">{readableNote(n)}</li>)}</ul>
              </CardBody>
            </Card>
          )}
        </div>
      </div>

      <DocumentPreview documentId={preview?.doc ?? null} open={!!preview} onClose={() => setPreview(null)} initialPage={preview?.page ?? 1} highlight={preview?.text} />
      {editing && <EditCandidate c={c} onClose={() => setEditing(false)} />}
      <Dialog
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        title="Delete candidate permanently?"
        description="This removes the profile, all CV files, embeddings, match history and shortlist entries. It cannot be undone."
        footer={<><Button variant="outline" onClick={() => setConfirmDelete(false)}>Cancel</Button><Button variant="destructive" loading={del.isPending} onClick={() => del.mutate()}>Delete permanently</Button></>}
      >
        <p className="text-sm">{c.full_name || `Candidate #${c.id}`}</p>
      </Dialog>
    </>
  );
}

function SkillGroup({ title, icon, skills, status, onEvidence }: {
  title: string;
  icon: React.ReactNode;
  skills: CandidateProfile["skills"];
  status: "documented" | "self_reported";
  onEvidence: (s: CandidateProfile["skills"][number]) => void;
}) {
  if (!skills.length) return null;
  return (
    <div>
      <p className="mb-2 flex items-center gap-1.5 text-xs font-medium text-muted-foreground">{icon}{title} ({skills.length})</p>
      <div className="flex flex-wrap gap-1.5">
        {skills.map((s) => (
          <button key={s.name} onClick={() => onEvidence(s)} title={s.evidence?.text ?? undefined} className="rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <SkillChip name={s.name} status={status} />
          </button>
        ))}
      </div>
    </div>
  );
}

function EditCandidate({ c, onClose }: { c: CandidateProfile; onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({ full_name: c.full_name ?? "", email: c.email ?? "", phone: c.phone ?? "", location: c.location ?? "", current_title: c.current_title ?? "" });
  const save = useMutation({
    mutationFn: () => api.patch(`/candidates/${c.id}`, form),
    onSuccess: () => {
      toast.success("Candidate updated");
      qc.invalidateQueries({ queryKey: ["candidate", String(c.id)] });
      qc.invalidateQueries({ queryKey: ["ai-summary", String(c.id)] });
      onClose();
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Save failed"),
  });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({ ...f, [k]: e.target.value }));
  return (
    <Dialog open onClose={onClose} title="Edit candidate information" description="Contact details are never used for scoring"
      footer={<><Button variant="outline" onClick={onClose}>Cancel</Button><Button loading={save.isPending} onClick={() => save.mutate()}>Save</Button></>}>
      <div className="grid gap-3">
        {([["full_name", "Full name"], ["current_title", "Current title"], ["email", "Email"], ["phone", "Phone"], ["location", "Location"]] as const).map(([k, l]) => (
          <div key={k}><Label htmlFor={k}>{l}</Label><Input id={k} value={form[k]} onChange={set(k)} /></div>
        ))}
      </div>
    </Dialog>
  );
}

/** "skill_not_in_source:content creation" -> "Skill not in source: content creation" */
function readableNote(note: string): string {
  const text = note.replace(/_/g, " ").replace(/\s*:\s*/, ": ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
