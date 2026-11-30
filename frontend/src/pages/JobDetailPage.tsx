/* featureos:global-header@1.0.0 */
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, ArrowLeft, Archive, CheckCircle2, Loader2, Plus, RefreshCw, Search, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { JobDetail, Requirement, RequirementKind } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Badge, Button, Card, CardBody, CardHeader, ErrorState, Input, Label, Skeleton, Switch, Textarea } from "@/components/ui";
import { ScoringModelCard } from "@/components/ScoringModel";
import { JOB_STATUS } from "./JobsPage";

type Group = { kind: RequirementKind; title: string; hint: string; skill: boolean; mandatory: boolean; placeholder: string };

const GROUPS: Group[] = [
  { kind: "required_skill", title: "Required skill groups", skill: true, mandatory: true, placeholder: "e.g. Vector databases",
    hint: "Each group lists interchangeable skills, and a candidate needs one of them. Core groups count double." },
  { kind: "preferred_skill", title: "Preferred skill groups", skill: true, mandatory: false, placeholder: "e.g. Frontend",
    hint: "Nice-to-have skills." },
  { kind: "responsibility", title: "Responsibilities", skill: false, mandatory: false, placeholder: "e.g. Build and maintain REST APIs",
    hint: "Matched against the work described in each CV." },
  { kind: "qualification", title: "Qualifications", skill: false, mandatory: true, placeholder: "e.g. Bachelor's degree in Computer Science",
    hint: "Degrees and certifications." },
];

const splitItems = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

export default function JobDetailPage() {
  const { id } = useParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const { can } = useAuth();
  const editable = can("recruiter");

  const q = useQuery({
    queryKey: ["job", id],
    queryFn: () => api.get<JobDetail>(`/jobs/${id}`),
    refetchInterval: (query) => (["processing", "embedding"].includes(query.state.data?.status ?? "") ? 1500 : false),
  });
  const job = q.data;

  const [reqs, setReqs] = useState<(Requirement & { itemsText?: string })[]>([]);
  const [info, setInfo] = useState({ title: "", department: "", location: "", summary: "", years: "", months: "", experience_text: "", experience_mandatory: false });
  const [dirty, setDirty] = useState(false);

  useEffect(() => {
    if (!job || dirty) return;
    setReqs(job.requirements.map((r) => ({ ...r, items: r.items ?? [], itemsText: (r.items ?? []).map((i) => i.name).join(", ") })));
    const m = job.min_experience_months ?? 0;
    setInfo({
      title: job.title, department: job.department ?? "", location: job.location ?? "", summary: job.summary ?? "",
      years: m ? String(Math.floor(m / 12)) : "", months: m % 12 ? String(m % 12) : "", experience_text: job.experience_text ?? "",
      experience_mandatory: job.experience_mandatory,
    });
  }, [job, dirty]);

  const payloadRequirements = () =>
    reqs
      .filter((r) => r.text.trim())
      .map((r) => {
        const isSkill = r.kind === "required_skill" || r.kind === "preferred_skill";
        let items = r.items;
        if (isSkill) {
          const names = splitItems(r.itemsText ?? "");
          const byName = new Map(r.items.map((i) => [i.name.toLowerCase(), i]));
          items = names.map((n) => byName.get(n.toLowerCase()) ?? { name: n, aliases: [] });
        }
        return { kind: r.kind, text: r.text.trim(), is_mandatory: r.is_mandatory, is_core: isSkill && r.is_core, items: isSkill ? items : [] };
      });

  const save = useMutation({
    mutationFn: async () => {
      const months = (Number(info.years) || 0) * 12 + (Number(info.months) || 0);
      await api.patch(`/jobs/${id}`, {
        title: info.title.trim() || job!.title, department: info.department || null, location: info.location || null,
        summary: info.summary || null, min_experience_months: months || null, experience_text: info.experience_text || null,
        experience_mandatory: months > 0 && info.experience_mandatory,
      });
      await api.put(`/jobs/${id}/requirements`, { requirements: payloadRequirements() });
    },
    onSuccess: () => {
      setDirty(false);
      qc.invalidateQueries({ queryKey: ["job", id] });
      qc.invalidateQueries({ queryKey: ["jobs"] });
    },
  });

  const confirm = useMutation({
    mutationFn: async () => {
      if (dirty) await save.mutateAsync();
      return api.post(`/jobs/${id}/confirm`);
    },
    onSuccess: () => {
      toast.success("Requirements confirmed. Preparing the search…");
      qc.invalidateQueries({ queryKey: ["job", id] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "Could not confirm"),
  });
  const reextract = useMutation({ mutationFn: () => api.post(`/jobs/${id}/reextract`), onSuccess: () => { setDirty(false); qc.invalidateQueries({ queryKey: ["job", id] }); } });
  const archive = useMutation({
    mutationFn: (v: boolean) => api.post(`/jobs/${id}/archive?archived=${v}`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["jobs"] }); qc.invalidateQueries({ queryKey: ["job", id] }); },
  });

  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!job) return <Skeleton className="h-96" />;
  const busy = job.status === "processing" || job.status === "embedding";
  const hasMinimum = (Number(info.years) || 0) * 12 + (Number(info.months) || 0) > 0;

  const update = (i: number, patch: Partial<Requirement & { itemsText: string }>) => { setReqs((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r))); setDirty(true); };
  const remove = (i: number) => { setReqs((rs) => rs.filter((_, j) => j !== i)); setDirty(true); };
  const add = (kind: RequirementKind) => { setReqs((rs) => [...rs, { kind, text: "", is_mandatory: false, is_core: false, items: [], itemsText: "" }]); setDirty(true); };
  const setI = (k: keyof typeof info) => (v: string | boolean) => { setInfo((s) => ({ ...s, [k]: v })); setDirty(true); };

  return (
    <>
      <Link to="/jobs" className="group mb-3 inline-flex items-center gap-1 text-[0.8125rem] text-faint transition-colors hover:text-foreground"><ArrowLeft className="h-3.5 w-3.5 transition-transform group-hover:-translate-x-0.5" /> Jobs</Link>
      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-[1.75rem] font-medium leading-9 tracking-[-0.02em]">{job.title}</h1>
            <Badge tone={JOB_STATUS[job.status].tone}>{busy && <Loader2 className="h-3 w-3 animate-spin" />}{JOB_STATUS[job.status].label}</Badge>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {job.status === "review" ? "Review the extracted requirements, edit anything that is wrong, then confirm." :
              job.status === "ready" ? "Requirements confirmed. Search the candidate database at any time." :
                job.status === "processing" ? "AI is extracting the requirements from the job description…" :
                  job.status === "embedding" ? "Preparing the confirmed requirements for search…" : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {editable && job.raw_text && job.status !== "processing" && <Button variant="ghost" onClick={() => reextract.mutate()} loading={reextract.isPending}><RefreshCw className="h-4 w-4" /> Re-extract</Button>}
          {editable && <Button variant="ghost" onClick={() => archive.mutate(job.status !== "archived")}><Archive className="h-4 w-4" /> {job.status === "archived" ? "Restore" : "Archive"}</Button>}
          {editable && dirty && <Button variant="outline" loading={save.isPending} onClick={() => save.mutate(undefined, { onSuccess: () => toast.success("Changes saved. Confirm again to update the search"), onError: (e) => toast.error(e instanceof Error ? e.message : "Save failed") })}>Save changes</Button>}
          {editable && (job.status === "review" || job.status === "failed" || (job.status === "ready" && dirty)) && (
            <Button loading={confirm.isPending} onClick={() => confirm.mutate()}><CheckCircle2 className="h-4 w-4" /> Confirm requirements</Button>
          )}
          {job.status === "ready" && !dirty && <Button onClick={() => nav(`/jobs/${id}/match`)}><Search className="h-4 w-4" /> View candidate scores</Button>}
        </div>
      </div>

      {job.error_message && (
        <div className="mb-6 flex gap-2 rounded-lg border border-destructive/30 bg-destructive-soft px-4 py-3 text-sm text-destructive"><AlertTriangle className="h-4 w-4 shrink-0" />{job.error_message}</div>
      )}
      {job.embedded_instructions_detected && (
        <div className="mb-6 flex gap-2 rounded-lg bg-warning-soft px-4 py-3 text-sm text-warning"><AlertTriangle className="h-4 w-4 shrink-0" />The job description contained text that looked like instructions to the AI. It was ignored, so please double-check the requirements.</div>
      )}

      {job.status === "processing" ? (
        <Card className="p-10 text-center"><Loader2 className="mx-auto h-6 w-6 animate-spin text-muted-foreground" /><p className="mt-3 text-sm text-muted-foreground">Extracting requirements. This usually takes a few seconds.</p></Card>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
          <div className="space-y-6">
            <Card>
              <CardHeader title="Job details" />
              <CardBody className="grid gap-4 sm:grid-cols-2">
                <div className="sm:col-span-2"><Label htmlFor="t">Title</Label><Input id="t" value={info.title} disabled={!editable} onChange={(e) => setI("title")(e.target.value)} /></div>
                <div><Label htmlFor="d">Department</Label><Input id="d" value={info.department} disabled={!editable} onChange={(e) => setI("department")(e.target.value)} /></div>
                <div><Label htmlFor="l">Location</Label><Input id="l" value={info.location} disabled={!editable} onChange={(e) => setI("location")(e.target.value)} /></div>
                <div className="sm:col-span-2"><Label htmlFor="s">Summary</Label><Textarea id="s" rows={3} value={info.summary} disabled={!editable} onChange={(e) => setI("summary")(e.target.value)} /></div>
                <div>
                  <Label hint="(relevant experience)">Minimum experience</Label>
                  <div className="flex items-center gap-2">
                    <Input type="number" min={0} max={50} className="w-20" value={info.years} disabled={!editable} onChange={(e) => setI("years")(e.target.value)} aria-label="Years" /><span className="text-xs text-muted-foreground">years</span>
                    <Input type="number" min={0} max={11} className="w-20" value={info.months} disabled={!editable} onChange={(e) => setI("months")(e.target.value)} aria-label="Months" /><span className="text-xs text-muted-foreground">months</span>
                  </div>
                  {!hasMinimum && <p className="mt-1 text-xs text-muted-foreground">No minimum: a 12-month reference is used to value relevant experience.</p>}
                </div>
                <div className="flex items-end gap-3 pb-1">
                  <Switch checked={info.experience_mandatory} disabled={!editable || !hasMinimum} onChange={(v) => setI("experience_mandatory")(v)} label="Experience is mandatory" />
                  <span className="text-sm">Mandatory requirement</span>
                </div>
              </CardBody>
            </Card>

            {GROUPS.map((g) => {
              const items = reqs.map((r, i) => ({ r, i })).filter(({ r }) => r.kind === g.kind || (g.kind === "qualification" && r.kind === "certification"));
              return (
                <Card key={g.kind}>
                  <CardHeader title={`${g.title} (${items.length})`} description={g.hint}
                    action={editable && <Button variant="outline" size="sm" onClick={() => add(g.kind)}><Plus className="h-3.5 w-3.5" /> Add</Button>} />
                  <CardBody className="space-y-3">
                    {items.length === 0 && <p className="text-sm text-muted-foreground">None.</p>}
                    {items.map(({ r, i }) =>
                      g.skill ? (
                        <div key={i} className="rounded-lg border border-border p-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Input className="min-w-0 flex-1 basis-full font-medium sm:min-w-45 sm:basis-0" value={r.text} placeholder={g.placeholder} disabled={!editable}
                              onChange={(e) => update(i, { text: e.target.value })} aria-label="Group name" />
                            <label className="flex items-center gap-1.5 text-xs text-muted-foreground" title="Core groups define the role and count double">
                              <Switch checked={r.is_core} disabled={!editable} onChange={(v) => update(i, { is_core: v })} label="Core" /> Core
                            </label>
                            {g.mandatory && (
                              <label className="flex items-center gap-1.5 text-xs text-muted-foreground" title="Reported separately; never used to reject automatically">
                                <Switch checked={r.is_mandatory} disabled={!editable} onChange={(v) => update(i, { is_mandatory: v })} label="Mandatory" /> Mandatory
                              </label>
                            )}
                            {editable && <Button variant="ghost" size="icon" className="ml-auto sm:ml-0" onClick={() => remove(i)} aria-label="Remove group"><Trash2 className="h-4 w-4" /></Button>}
                          </div>
                          <Input className="mt-2 text-xs" value={r.itemsText ?? ""} disabled={!editable} placeholder="Alternatives, comma separated (e.g. Pinecone, Qdrant, ChromaDB)"
                            onChange={(e) => update(i, { itemsText: e.target.value })} aria-label="Skills in this group" />
                        </div>
                      ) : (
                        <div key={i} className={cn("flex items-center gap-2", g.mandatory && "flex-wrap sm:flex-nowrap")}>
                          <Input className={cn("min-w-0", g.mandatory && "basis-full sm:basis-auto")} value={r.text} placeholder={g.placeholder} disabled={!editable} onChange={(e) => update(i, { text: e.target.value })} aria-label={g.title} />
                          {g.mandatory && (
                            <label className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
                              <Switch checked={r.is_mandatory} disabled={!editable} onChange={(v) => update(i, { is_mandatory: v })} label="Mandatory" /> Mandatory
                            </label>
                          )}
                          {editable && <Button variant="ghost" size="icon" className={cn("shrink-0", g.mandatory && "ml-auto sm:ml-0")} onClick={() => remove(i)} aria-label="Remove"><Trash2 className="h-4 w-4" /></Button>}
                        </div>
                      ),
                    )}
                  </CardBody>
                </Card>
              );
            })}

            {job.soft_skills.length > 0 && (
              <Card>
                <CardHeader title="Soft skills" description="Shown for reference. Soft skills cannot be verified from a CV and are not scored." />
                <CardBody className="flex flex-wrap gap-1.5">{job.soft_skills.map((s) => <Badge key={s}>{s}</Badge>)}</CardBody>
              </Card>
            )}

            {job.raw_text && (
              <Card>
                <CardHeader title="Original job description" description={job.source_filename ?? undefined} />
                <CardBody><pre className="max-h-96 overflow-auto whitespace-pre-wrap font-sans text-sm leading-relaxed text-muted-foreground">{job.raw_text}</pre></CardBody>
              </Card>
            )}
          </div>

          <div className="space-y-6">
            <ScoringModelCard />
          </div>
        </div>
      )}
    </>
  );
}
