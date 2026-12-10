/* featureos:page-performance@1.2.0 */
/**
 * Page performance (super admin): how fast the app's pages open for the people using them, per page and per
 * company, with incidents and e-mail alerts when a page stays slow. Every filter and tab is held in the address.
 */
import { useEffect, useState } from "react";
import { useIsFetching, useQueryClient } from "@tanstack/react-query";
import { BookOpen, ChevronDown, Gauge, RefreshCw, ShieldCheck, X } from "lucide-react";
import { useCompanies } from "@/lib/companies";
import { cn } from "@/lib/utils";
import { COMPARES, PERF_KEY, PERIODS, useScope, type Compare, type Period, type Tab } from "@/lib/perf";
import { Button, PageHeader, Select, Tabs } from "@/components/ui";
import { usePerf } from "./data";
import { WindowsProvider, useWindows } from "./windows";
import OverviewTab from "./OverviewTab";
import OrganizationsTab from "./OrganizationsTab";
import PagesTab from "./PagesTab";
import PageDetailTab from "./PageDetailTab";
import IncidentsTab from "./IncidentsTab";
import AlertsTab from "./AlertsTab";
import ThresholdsTab from "./ThresholdsTab";
import RecipientsTab from "./RecipientsTab";
import "./perf.css";

const GUIDE_KEY = "candihub:perf-guide";
type GuideState = "open" | "collapsed" | "closed";

function loadGuide(): GuideState {
  try {
    const v = window.localStorage.getItem(GUIDE_KEY);
    return v === "collapsed" || v === "closed" ? v : "open";
  } catch {
    return "open";
  }
}

export default function PerformancePage() {
  const { scope } = useScope();
  return (
    <div className="perf">
      <WindowsProvider scope={scope}>
        <Console />
      </WindowsProvider>
    </div>
  );
}

function Console() {
  const { scope, tab, page, set } = useScope();
  const companies = useCompanies();
  const settings = usePerf<{ retentionDays: number }>("settings", null);
  const incidents = usePerf<{ open: number }>("incidents", null, { organization: scope.organization, limit: 1 });
  const one = scope.organization !== "all";
  // A tab that cannot show in this scope falls back to the overview
  const shown: Tab = (tab === "organizations" && one) || (tab === "page" && !page) ? "overview" : tab;
  const go = (t: Tab, extra: Record<string, string | null> = {}) => set({ tab: t, ...extra }, true);
  const orgOptions = [{ value: "all", label: "All organizations" },
    ...(companies.data?.items ?? []).map((c) => ({ value: String(c.id), label: c.name, description: c.is_active ? undefined : "Switched off" }))];
  const open = incidents.data?.open ?? 0;

  return (
    <>
      <PageHeader title="Page performance"
        description="How fast each page opens for the people using it, per page and per organization, with alerts when a page stays slow"
        actions={<LiveBadge />} />
      <Guide />
      <div className="rise mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 text-[0.8125rem] text-muted-foreground" style={{ ["--i" as string]: 1 }}>
        <span className="inline-flex items-center gap-1.5 rounded-md bg-primary-soft px-1.5 py-0.5 text-xs font-medium text-primary">
          <ShieldCheck className="h-3.5 w-3.5" /> Super Admin only
        </span>
        <span>
          {one ? <>Showing <span className="text-foreground">{orgOptions.find((o) => o.value === scope.organization)?.label ?? "one organization"}</span></>
            : <>Showing <span className="text-foreground">every organization</span></>}
          {" · "}page opens are kept for {settings.data?.retentionDays ?? 90} days, then deleted
        </span>
      </div>
      <div className="rise mb-5 flex flex-wrap items-end gap-3" style={{ ["--i" as string]: 2 }}>
        <label className="grid gap-1 text-xs text-faint">
          Organization
          <Select value={scope.organization} onChange={(v) => set({ organization: v, ...(v !== "all" && tab === "organizations" ? { tab: "overview" } : {}) })}
            options={orgOptions} aria-label="Organization" className="w-56 max-sm:w-full" />
        </label>
        <label className="grid gap-1 text-xs text-faint">
          Period
          <Select<Period> value={scope.period} onChange={(v) => set({ period: v })} options={PERIODS} aria-label="Period" className="w-40" />
        </label>
        <label className="grid gap-1 text-xs text-faint">
          Compare with
          <Select<Compare> value={scope.compare} onChange={(v) => set({ compare: v })} options={COMPARES} aria-label="Compare with" className="w-40" />
        </label>
      </div>
      <div className="rise mb-5 -mx-1 overflow-x-auto px-1" style={{ ["--i" as string]: 3 }}>
        <Tabs<Tab> value={shown} onChange={(t) => go(t)} items={[
          { value: "overview", label: "Overview" },
          ...(one ? [] : [{ value: "organizations" as Tab, label: "Organizations" }]),
          { value: "pages", label: "Pages" },
          ...(page ? [{ value: "page" as Tab, label: "Page detail" }] : []),
          { value: "incidents", label: <>Incidents {open > 0 && <span className="ml-0.5 rounded bg-destructive-soft px-1 text-[0.6875rem] text-destructive tabular">{open} open</span>}</> },
          { value: "alerts", label: "Alerts" },
          { value: "thresholds", label: "Thresholds & Rules" },
          { value: "settings", label: "Settings & Recipients" },
        ]} />
      </div>
      <div key={shown} className="anim-fade">
        {shown === "overview" && <OverviewTab />}
        {shown === "organizations" && <OrganizationsTab />}
        {shown === "pages" && <PagesTab />}
        {shown === "page" && page && <PageDetailTab route={page} />}
        {shown === "incidents" && <IncidentsTab />}
        {shown === "alerts" && <AlertsTab />}
        {shown === "thresholds" && <ThresholdsTab />}
        {shown === "settings" && <RecipientsTab />}
      </div>
    </>
  );
}

/** "Live · updated 12 s ago": the console refreshes itself every 30 seconds while it is on screen. */
function LiveBadge() {
  const qc = useQueryClient();
  const fetching = useIsFetching({ queryKey: PERF_KEY });
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const latest = Math.max(0, ...qc.getQueryCache().findAll({ queryKey: PERF_KEY }).map((q) => q.state.dataUpdatedAt));
  const secs = latest ? Math.max(0, Math.round((Date.now() - latest) / 1000)) : null;
  return (
    <div className="flex items-center gap-2">
      <span className="inline-flex h-8 items-center gap-2 rounded-lg bg-panel px-3 text-xs text-muted-foreground shadow-raise" aria-live="off">
        <span className={cn("h-1.5 w-1.5 rounded-full", fetching ? "bg-warning" : "bg-[var(--online)]")} aria-hidden />
        Live · {secs === null ? "loading" : secs < 5 ? "updated just now" : secs < 60 ? `updated ${secs} s ago` : `updated ${Math.round(secs / 60)} min ago`}
      </span>
      <Button variant="outline" size="icon" aria-label="Refresh now" title="Refresh now" onClick={() => qc.invalidateQueries({ queryKey: PERF_KEY })}>
        <RefreshCw className={cn("h-4 w-4", fetching > 0 && "animate-spin")} />
      </Button>
    </div>
  );
}

function Guide() {
  const [state, setState] = useState<GuideState>(loadGuide);
  const w = useWindows();
  const save = (s: GuideState) => {
    setState(s);
    try {
      window.localStorage.setItem(GUIDE_KEY, s);
    } catch {
      /* private browsing: remembered for this visit only */
    }
  };
  if (state === "closed") {
    return (
      <div className="mb-4">
        <Button variant="ghost" size="sm" onClick={() => save("open")}><BookOpen /> How Page Performance works</Button>
      </div>
    );
  }
  return (
    <div className="rise mb-4 rounded-[14px] bg-card shadow-card">
      <div className="flex items-center gap-2 px-5 py-3">
        <Gauge className="h-4 w-4 text-primary" aria-hidden />
        <button type="button" className="flex flex-1 items-center gap-1.5 text-left text-sm font-medium" aria-expanded={state === "open"}
          onClick={() => save(state === "open" ? "collapsed" : "open")}>
          How Page Performance works
          <ChevronDown className={cn("h-4 w-4 text-faint transition-transform", state === "open" && "rotate-180")} />
        </button>
        <Button variant="ghost" size="icon" aria-label="Close the guide" title="Close the guide (it stays closed)" onClick={() => save("closed")}><X className="h-4 w-4" /></Button>
      </div>
      {state === "open" && (
        <div className="border-t border-border px-5 pb-4 pt-3 text-[0.8125rem] leading-5 text-muted-foreground">
          <ul className="grid gap-1.5 sm:grid-cols-2 sm:gap-x-8">
            <li>Every time someone in a company opens a page, their browser measures how long it took until the page was ready to use.</li>
            <li>Only timings are kept: the page, how long its parts took, the device type and browser. Never what was on the page, never who it was.</li>
            <li>A page's status is the worst of its load time, first byte, main content time and failed requests, each against your limits.</li>
            <li>When a page stays over its load-time limit for several minutes, an incident opens and the people you chose get an email.</li>
            <li>Pick a page to see where its time goes: the database, the API, the network or drawing the page, and how to fix it.</li>
            <li>The super admin's own pages and the read-only company view are never measured.</li>
          </ul>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={() => w.guide()}><BookOpen /> How Page Performance measures things</Button>
            <Button variant="ghost" size="sm" onClick={() => w.emailHelp()}>When is an email sent?</Button>
          </div>
        </div>
      )}
    </div>
  );
}

