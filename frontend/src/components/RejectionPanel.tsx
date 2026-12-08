/* The Pipeline's detail panel: this application's rejection e-mail (planned, sent or not) and a recruiter's say on it. */
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, ApiError } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { rejectionHeadline, roleLine, roleSourceText, type RejectionDetail, type Tone } from "@/lib/rejections";
import { Badge, Button, Select, Skeleton } from "./ui";

const BADGE: Record<Tone, "neutral" | "primary" | "success" | "warning" | "danger"> = {
  neutral: "neutral", info: "primary", success: "success", warning: "warning", danger: "danger",
};
const OPEN = ["planned", "waiting", "held", "not_planned"];

export function RejectionPanel({ messageId, title }: { messageId: number; title: (children: React.ReactNode) => React.ReactNode }) {
  const qc = useQueryClient();
  const key = ["rejection", messageId];
  const q = useQuery({
    queryKey: key,
    queryFn: () => api.get<RejectionDetail>(`/rejections/messages/${messageId}`),
    // An e-mail still being read has no rejection yet (404): nothing to show, no retries.
    retry: (n, e) => !(e instanceof ApiError && e.status < 500) && n < 2,
    refetchInterval: 60000,
  });
  const done = (r: RejectionDetail, text: string) => {
    qc.setQueryData(key, r);
    qc.invalidateQueries({ queryKey: ["rejections"] });
    qc.invalidateQueries({ queryKey: ["rejection-settings"] });
    toast.success(text);
  };
  const fail = (e: unknown) => {
    toast.error(e instanceof Error ? e.message : "Could not change it");
    qc.invalidateQueries({ queryKey: key });
  };
  const act = useMutation({
    mutationFn: (action: "hold" | "release" | "retry") => api.post<RejectionDetail>(`/rejections/messages/${messageId}/${action}`),
    onSuccess: (r, action) => done(r, action === "hold" ? "It will not be sent" : action === "release" ? "It goes out as planned" : "Trying again"),
    onError: fail,
  });
  const role = useMutation({
    mutationFn: (jobId: number | null) => api.put<RejectionDetail>(`/rejections/messages/${messageId}/role`, { job_id: jobId }),
    onSuccess: (r) => done(r, r.role_source === "recruiter" ? `Role set to ${r.role}` : "The role is decided automatically again"),
    onError: fail,
  });

  if (q.isError) return null;
  if (!q.data) return title(<Skeleton className="h-14" />);
  const r = q.data;
  // Switched off and nothing ever happened for this e-mail: say nothing.
  if (r.state === "off") return null;

  const head = rejectionHeadline(r);
  const source = roleSourceText(r);
  const line = roleLine(r);
  const busy = act.isPending || role.isPending;
  const canRole = r.can_manage && OPEN.includes(r.state) && r.candidate_id !== null && r.roles.length > 0;
  const chosen = r.role_source === "recruiter" && r.job_id !== null ? String(r.job_id) : "";
  const detail = r.state === "held"
    ? `Stopped by ${r.held_by ?? "a recruiter"}${r.held_at ? ` on ${formatDate(r.held_at)}` : ""}`
    : r.state === "failed" ? r.reason ?? r.last_error
    : r.state === "planned" && r.attempts > 0 && r.last_error ? `Trying again: ${r.last_error}`
    : r.reason;

  return title(
    <div className="space-y-2.5 text-[0.8125rem]">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={BADGE[head.tone]}>{head.text}</Badge>
      </div>
      {detail && <p className={r.state === "failed" ? "text-destructive [overflow-wrap:anywhere]" : "text-muted-foreground [overflow-wrap:anywhere]"}>{detail}</p>}
      {(line || r.to_address) && r.state !== "not_covered" && (
        <dl className="grid grid-cols-[84px_minmax(0,1fr)] gap-x-3 gap-y-1.5">
          {line && <><dt className="text-faint">Role</dt><dd className="[overflow-wrap:anywhere]">{line}{source && <span className="block text-xs text-faint">{source}</span>}</dd></>}
          {r.to_address && <><dt className="text-faint">To</dt><dd className="[overflow-wrap:anywhere]">{r.to_address}</dd></>}
          {r.mailbox && <><dt className="text-faint">From</dt><dd className="[overflow-wrap:anywhere]">{r.mailbox}</dd></>}
        </dl>
      )}
      {r.can_manage && (canRole || ["planned", "waiting", "held", "failed"].includes(r.state)) && (
        <div className="flex flex-wrap items-center gap-2 pt-0.5">
          {canRole && (
            <Select size="sm" className="w-52" value={chosen} disabled={busy} aria-label="Role the rejection is for"
              onChange={(v) => role.mutate(v ? Number(v) : null)}
              options={[{ value: "", label: "Role: automatic", description: "Named in the subject, else the best score" },
                ...r.roles.map((j) => ({ value: String(j.id), label: j.title }))]} />
          )}
          {(r.state === "planned" || r.state === "waiting") && (
            <Button size="sm" variant="outline" disabled={busy} loading={act.isPending && act.variables === "hold"} onClick={() => act.mutate("hold")}>Don't send</Button>
          )}
          {r.state === "held" && (
            <Button size="sm" variant="outline" disabled={busy} loading={act.isPending && act.variables === "release"} onClick={() => act.mutate("release")}>Send as planned</Button>
          )}
          {r.state === "failed" && (
            <Button size="sm" variant="outline" disabled={busy} loading={act.isPending && act.variables === "retry"} onClick={() => act.mutate("retry")}>Try again</Button>
          )}
        </div>
      )}
      {r.can_manage && <Link to="/settings?tab=rejections" className="inline-block text-xs text-faint underline-offset-2 hover:text-foreground hover:underline">Rejection e-mail settings</Link>}
    </div>,
  );
}
