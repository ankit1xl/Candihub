/* featureos:scheduled-reports-module@1.0.10 */
// The new-report window (parts 8, 168): "What do you want to send?" — Custom report first, then the ready starts made
// from Candihub's own parts, each with one line. Candihub's built-in emails are not repeated here.
import type { ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, FilePlus2, LayoutTemplate } from "lucide-react";
import { Button, Dialog, Skeleton } from "@/components/ui";
import { reportKeys, reportsApi, reportsHref } from "@/lib/reports";

export function NewReportDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const options = useQuery({ queryKey: reportKeys.options(), queryFn: reportsApi.options, staleTime: 60_000, enabled: open });
  const go = (start?: string) => {
    onClose();
    navigate(reportsHref.newReport(start));
  };
  const o = options.data;
  return (
    <Dialog open={open} onClose={onClose} title="What do you want to send?" medium
      description="Make a new report. You choose what is in it, who gets it and when, and see it before anything is sent.">
      <section aria-labelledby="rp-new-h">
        <h3 id="rp-new-h" className="mb-2 text-[0.78125rem] font-medium text-faint">Make a new report</h3>
        <ul className="space-y-2">
          <li>
            <Choice icon={<FilePlus2 />} title="Custom report" line="Start empty and pick every part yourself." onClick={() => go()} />
          </li>
          {options.isError && !o ? (
            <li role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-[0.8125rem] text-destructive">
              Could not load the ready-made reports. You can still start a custom report.
              <Button variant="outline" size="sm" className="rp-target ml-2" onClick={() => options.refetch()}>Try again</Button>
            </li>
          ) : !o ? (
            Array.from({ length: 3 }, (_, i) => <li key={i}><Skeleton className="h-15" /></li>)
          ) : (
            // The server lists "custom" too; it is the first row above, so it is not repeated here.
            o.starts.filter((s) => s.key !== "custom").map((s) => (
              <li key={s.key}>
                <Choice icon={<LayoutTemplate />} title={s.label} line={s.line} onClick={() => go(s.key)} />
              </li>
            ))
          )}
        </ul>
      </section>
      <p className="mt-4 text-[0.8125rem] leading-5 text-muted-foreground">
        {o?.product ?? "Candihub"}'s own emails, such as summaries, alerts and rejection e-mails, are not made here: each has its own switch in{" "}
        <Link to="/email-settings" className="rp-linkbtn" onClick={onClose}>Email settings</Link>.
      </p>
    </Dialog>
  );
}

function Choice({ icon, title, line, onClick }: { icon: ReactNode; title: string; line: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rp-target flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left shadow-raise transition-colors hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-primary-soft text-primary [&_svg]:h-[1.125rem] [&_svg]:w-[1.125rem]" aria-hidden>{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium">{title}</span>
        <span className="block text-[0.8125rem] leading-5 text-muted-foreground">{line}</span>
      </span>
      <ChevronRight className="h-4 w-4 shrink-0 text-faint" aria-hidden />
    </button>
  );
}
