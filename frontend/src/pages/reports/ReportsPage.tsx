/* featureos:scheduled-reports-module@1.0.10 */
// Scheduled reports (owner: B4, contract §6). One page at /reports/*: the reports list (/reports), Sent history
// (/reports/sent, /reports/sent/:runId), and the four-step builder at /reports/new(?start=…) and /reports/:id.
// "/reports/new" is matched before "/reports/:id", so it never reads as a report id (part 43).
import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { CalendarClock, Plus } from "lucide-react";
import { Button, Card, EmptyState, PageHeader, Tabs } from "@/components/ui";
import { reportKeys, reportsApi, reportsHref, reportsViewOf } from "@/lib/reports";
import { Builder } from "@/components/reports/builder/Builder";
import { ReportsErrorBoundary } from "@/components/reports/ErrorBoundary";
import { NewReportDialog } from "@/components/reports/NewReportDialog";
import { ReportsList } from "@/components/reports/ReportsList";
import { SentHistory } from "@/components/reports/SentHistory";
import "@/components/reports/reports.css";

type Tab = "reports" | "sent";

export default function ReportsPage() {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  const view = reportsViewOf(pathname);
  const [newOpen, setNewOpen] = useState(false);
  // The zone the lists show times in: the project's, from the options (the builder loads them too, so it is shared).
  const options = useQuery({ queryKey: reportKeys.options(), queryFn: reportsApi.options, staleTime: 60_000 });
  const zone = options.data?.zone ?? "UTC";

  const openNew = () => {
    if (view.view !== "list") navigate(reportsHref.list());
    setNewOpen(true);
  };

  let body;
  if (view.view === "new" || view.view === "edit") {
    const start = new URLSearchParams(search).get("start");
    body = <Builder key={view.view === "edit" ? `edit-${view.id}` : `new-${start ?? ""}`} view={view.view === "edit" ? { kind: "edit", id: view.id } : { kind: "new", start }} />;
  } else if (view.view === "list" || view.view === "sent") {
    const tab: Tab = view.view === "sent" ? "sent" : "reports";
    body = (
      <>
        <PageHeader
          title="Scheduled reports"
          description="Counts of what happened in Candihub, e-mailed on a schedule as an email, a PDF and an Excel file. No report names a candidate."
        />
        <div className="rp-tabs">
          <Tabs<Tab>
            value={tab}
            onChange={(t) => navigate(t === "sent" ? reportsHref.sent() : reportsHref.list())}
            items={[{ value: "reports", label: "Reports" }, { value: "sent", label: "Sent history" }]}
          />
          <Button className="rp-target" onClick={openNew}><Plus aria-hidden /> New report</Button>
        </div>
        {view.view === "sent" ? <SentHistory zone={zone} openId={view.runId} /> : <ReportsList zone={zone} onNew={openNew} />}
      </>
    );
  } else {
    body = (
      <>
        <PageHeader title="Scheduled reports" />
        <Card>
          <EmptyState
            icon={<CalendarClock />}
            title="This page is not part of Scheduled reports."
            description="The address may be mistyped, or the link is old."
            action={<Button onClick={() => navigate(reportsHref.list())}>Back to the reports</Button>}
          />
        </Card>
        <p className="mt-3 text-[0.8125rem] text-muted-foreground">
          Or go to <Link to={reportsHref.sent()} className="underline underline-offset-2">Sent history</Link>.
        </p>
      </>
    );
  }

  return (
    <>
      <ReportsErrorBoundary resetKey={pathname} onHome={() => navigate(reportsHref.list())}>
        {body}
      </ReportsErrorBoundary>
      <NewReportDialog open={newOpen} onClose={() => setNewOpen(false)} />
    </>
  );
}
