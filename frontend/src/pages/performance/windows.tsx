/* featureos:page-performance@1.2.0 */
/** The console's windows: the measures guide, the help windows, Problem summary, Fix prompt and Edit page. */
import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, ClipboardCopy, Download, ExternalLink, ShieldCheck, Sparkles } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  fmtLimit, fmtMs, fmtPct, GROUP_ORDER, GROUP_TITLE, KIND_LABEL, KINDS, LEVELS, METRIC_LABEL, METRICS, needsWork, PERF_KEY, plural,
  resolveOf, SECONDS, STATUS_LABEL, type Alert, type Metric, type PagesOut, type PromptOut, type Scope, type Settings, type Thresholds,
} from "@/lib/perf";
import { Button, Dialog, Input, Label, Select, Skeleton, Switch } from "@/components/ui";
import { usePerf } from "./data";
import { StatusBadge, StatusDot } from "./parts";

export type GuideSection = "how" | "load" | "pct" | "loads" | "ttfb" | "fcp" | "lcp" | "cls" | "inp" | "api" | "size" | "db" | "parts" | "err" | "base" | "status" | "rules";

type Win =
  | { kind: "guide"; section: GuideSection }
  | { kind: "loadHelp" }
  | { kind: "emailHelp" }
  | { kind: "summary" }
  | { kind: "prompt"; routes: string[]; onlyProblems: boolean }
  | { kind: "edit"; route: string };

type Api = {
  guide: (section?: GuideSection) => void;
  loadHelp: () => void;
  emailHelp: () => void;
  summary: () => void;
  fixPrompt: (routes: string[], onlyProblems?: boolean) => void;
  editPage: (route: string) => void;
};

const Ctx = createContext<Api | null>(null);

export function useWindows(): Api {
  const c = useContext(Ctx);
  if (!c) throw new Error("useWindows must be used inside WindowsProvider");
  return c;
}

export function WindowsProvider({ scope, children }: { scope: Scope; children: ReactNode }) {
  const [win, setWin] = useState<Win | null>(null);
  const api_: Api = useMemo(() => ({
    guide: (section = "how") => setWin({ kind: "guide", section }),
    loadHelp: () => setWin({ kind: "loadHelp" }),
    emailHelp: () => setWin({ kind: "emailHelp" }),
    summary: () => setWin({ kind: "summary" }),
    fixPrompt: (routes, onlyProblems = false) => setWin({ kind: "prompt", routes, onlyProblems }),
    editPage: (route) => setWin({ kind: "edit", route }),
  }), []);
  const close = () => setWin(null);
  return (
    <Ctx.Provider value={api_}>
      {children}
      <MeasuresGuide open={win?.kind === "guide"} section={win?.kind === "guide" ? win.section : "how"} onClose={close} />
      <LoadHelp open={win?.kind === "loadHelp"} onClose={close} />
      {win?.kind === "emailHelp" && <EmailHelp onClose={close} />}
      {win?.kind === "summary" && <ProblemSummary scope={scope} onClose={close} onPrompt={(r) => setWin({ kind: "prompt", routes: r, onlyProblems: true })} />}
      {win?.kind === "prompt" && <FixPrompt scope={scope} routes={win.routes} onlyProblems={win.onlyProblems} onClose={close} />}
      {win?.kind === "edit" && <EditPage scope={scope} route={win.route} onClose={close} />}
    </Ctx.Provider>
  );
}

/* ------------------------------------------------------------------ the measures guide */
const GUIDE: { id: GuideSection; title: string; body: ReactNode }[] = [
  { id: "how", title: "How a page open is measured", body: <>When someone opens a page, their browser starts a clock. The page counts as open when every request it made to the server has answered, nothing new has started for half a second, and the result has been drawn on screen. That time is the <b>page load time</b>. The first page after a reload is a <b>full load</b> and is timed from the moment the browser asked for the site; every page after that is an <b>in-app load</b>, timed from the click. A page left in the background while it loads is not counted, and nothing waits longer than 20 seconds.</> },
  { id: "load", title: "Page load time", body: <>From the click (or the reload) until the page is ready to use, as described above. This is the only measure that opens incidents and sends emails.</> },
  { id: "pct", title: "Typical, slowest 5 of 100, slowest 1 of 100", body: <>Put every open in a row, fastest to slowest. The one in the middle is the <b>typical open (P50)</b>. The one 95% of the way along is the <b>slowest 5 of 100 (P95)</b>: only 5 opens in 100 were slower. <b>P99</b> is the slowest 1 in 100. Limits are checked against P95, so one unlucky open never makes a page "slow", but a page that is slow for many people does. With fewer than about 20 opens these figures are simply the opens themselves.</> },
  { id: "loads", title: "Page loads and users", body: <>Each open of a page is one page load. Users are counted once a day per person, as an anonymous code that changes every day: the console never knows who it was.</> },
  { id: "ttfb", title: "Time to first byte (TTFB)", body: <>On a full load only: how long the server took to start sending the site. Slow first bytes point at the web server or proxy in front of the app, not at the page. Shown as the slowest 5 of 100.</> },
  { id: "fcp", title: "First contentful paint (FCP)", body: <>On a full load only: when the first text or image appeared. Shown as the 75th percentile (3 of 4 full loads were at least this fast).</> },
  { id: "lcp", title: "Largest contentful paint (LCP)", body: <>On a full load only: when the biggest thing on the screen appeared, which is when the page looks finished. Shown as the 75th percentile.</> },
  { id: "cls", title: "Layout shift (CLS)", body: <>How much the page jumped around while loading. 0 is perfectly still; above 0.1 people notice; above 0.25 they click the wrong thing.</> },
  { id: "inp", title: "Responsiveness (INP)", body: <>How long the page took to react to a click or a key, for the slower interactions. Under 200 ms feels instant; over 500 ms feels stuck.</> },
  { id: "api", title: "API calls", body: <>Every request the page made to the server while it was loading: its method and address pattern (ids are replaced by <code>:id</code>), how long it took, the time to its first byte, the server's own time and the part spent in the database, its size and whether it failed.</> },
  { id: "size", title: "Reply size", body: <>The size of an API reply as it arrived. Big replies take longer to travel and to read; returning fewer fields or paging long lists makes them smaller.</> },
  { id: "db", title: "Database commands", body: <>The server reports which tables it read or wrote for each request and how long that took, as <code>table.command</code> (for example <code>candidates.select</code>). Never a query's text or any value in it.</> },
  { id: "parts", title: "Where the time goes", body: <>The time the page's requests were in flight is split by their own figures into <b>database</b>, the <b>API's own work</b> and the <b>network</b> (everything between the browser and the server). What is left of the open is the browser <b>drawing the page</b>.</> },
  { id: "err", title: "Loads with a failed request", body: <>The share of opens in which at least one request answered with an error or did not answer at all. A request that failed while the server was restarting is marked, because it is not a fault to chase.</> },
  { id: "base", title: "Normally opens in", body: <>The average open of the page over the 7 days before an incident, when there were at least 20 opens. It tells you how much slower than usual the page is.</> },
  { id: "status", title: "Status", body: <>The worst of four checks, each against its own limits: page load time (P95), first byte (P95), main content (LCP P75) and failed requests. <b>Healthy</b> is within every Warning limit; <b>Warning</b>, <b>Slow</b> and <b>Critical</b> mean over that limit. A page nobody opened is "Not opened".</> },
  { id: "rules", title: "Incidents and emails", body: <>Once a minute the monitor looks at the last few minutes of each page in each organization. When the slowest 5 of 100 opens stay over a limit for the set number of minutes in a row, an incident opens and an email goes out. See "When is an email sent?" for every case.</> },
];

function MeasuresGuide({ open, section, onClose }: { open: boolean; section: GuideSection; onClose: () => void }) {
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => body.current?.querySelector(`#guide-${section}`)?.scrollIntoView({ block: "start" }), 30);
    return () => clearTimeout(t);
  }, [open, section]);
  return (
    <Dialog open={open} onClose={onClose} wide title="How Page Performance measures things"
      description="Every figure on this page, in plain words" footer={<Button onClick={onClose}>Done</Button>}>
      <div className="grid gap-6 md:grid-cols-[12rem_minmax(0,1fr)]">
        <nav aria-label="Sections" className="max-md:hidden">
          <ul className="sticky top-0 grid gap-0.5 text-[0.8125rem]">
            {GUIDE.map((g) => (
              <li key={g.id}>
                <button type="button" className={cn("w-full rounded-md px-2 py-1 text-left hover:bg-hover", g.id === section ? "text-foreground" : "text-muted-foreground")}
                  onClick={() => body.current?.querySelector(`#guide-${g.id}`)?.scrollIntoView({ block: "start", behavior: "smooth" })}>
                  {g.title}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <div ref={body} className="max-h-[60vh] space-y-5 overflow-y-auto pr-1 text-[0.8125rem] leading-5 text-muted-foreground">
          {GUIDE.map((g) => (
            <section key={g.id} id={`guide-${g.id}`} className={cn("scroll-mt-2 rounded-lg", g.id === section && "bg-primary-soft/60 -mx-2 px-2 py-1.5")}>
              <h4 className="mb-1 text-sm font-medium text-foreground">{g.title}</h4>
              <p>{g.body}</p>
            </section>
          ))}
        </div>
      </div>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ how the load times are worked out */
function LoadHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  const opens = [0.4, 0.45, 0.5, 0.5, 0.55, 0.6, 0.6, 0.65, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.4, 1.6, 1.9, 2.4, 3.1, 4.6];
  return (
    <Dialog open={open} onClose={onClose} medium title="How the load times are worked out" description="20 opens of one page, fastest to slowest"
      footer={<Button onClick={onClose}>Done</Button>}>
      <div className="space-y-4 text-[0.8125rem] leading-5 text-muted-foreground">
        <svg viewBox="0 0 400 96" className="w-full" role="img" aria-label="20 opens as bars, fastest to slowest; the middle one is typical, the 19th is the slowest 5 of 100">
          {opens.map((s, i) => {
            const h = (s / 4.6) * 70;
            const mark = i === 9 ? "var(--primary)" : i === 18 ? "var(--warning)" : i === 19 ? "var(--destructive)" : "var(--chart-bar)";
            return <rect key={i} x={6 + i * 19.5} y={80 - h} width={14} height={h} rx={2} fill={mark} />;
          })}
          <text x={6 + 9 * 19.5 + 7} y={94} textAnchor="middle" fontSize={9} fill="var(--primary)">P50</text>
          <text x={6 + 18 * 19.5 + 7} y={94} textAnchor="middle" fontSize={9} fill="var(--warning)">P95</text>
          <text x={6 + 19 * 19.5 + 7} y={94} textAnchor="middle" fontSize={9} fill="var(--destructive)">P99</text>
        </svg>
        <dl className="grid gap-2">
          <div><dt className="font-medium text-foreground">Typical open (P50) · 0.8 s</dt><dd>The open in the middle: half were faster, half slower.</dd></div>
          <div><dt className="font-medium text-foreground">Slowest 5 of 100 (P95) · 3.1 s</dt><dd>Only 1 open in 20 was slower. Limits are checked against this one: it catches a page that is slow for many people without reacting to one unlucky open.</dd></div>
          <div><dt className="font-medium text-foreground">Slowest 1 of 100 (P99) · 4.6 s</dt><dd>The very slowest opens, often a first visit or a company with far more data.</dd></div>
          <div><dt className="font-medium text-foreground">Average open · 1.3 s</dt><dd>All opens added up and divided by 20. A few very slow opens pull it up, which is why the typical open is shown too.</dd></div>
          <div><dt className="font-medium text-foreground">Waited in total · 26.2 s</dt><dd>Every open added up: the time people spent waiting for this page in the period.</dd></div>
        </dl>
      </div>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ when is an email sent? */
function EmailHelp({ onClose }: { onClose: () => void }) {
  const s = usePerf<Settings>("settings", null);
  const sent = usePerf<{ items: Alert[] }>("alerts", null, { delivery: "sent", limit: 3 });
  const r = s.data?.rules;
  const th = s.data?.thresholds;
  return (
    <Dialog open onClose={onClose} wide title="When is an email sent?" footer={<Button onClick={onClose}>Done</Button>}>
      {!r || !th ? <Skeleton className="h-60" /> : (
        <div className="space-y-5 text-[0.8125rem] leading-5 text-muted-foreground">
          <p className="rounded-lg bg-sunken px-3 py-2.5 text-foreground">
            An email goes out when the slowest 5 of 100 opens of a page in one organization stay over its <b>page load</b> limit for {r.consecutiveMinutes} minutes
            in a row (Critical or Slow) or {r.warningMinutes} minutes in a row (Warning). Nothing else sends an email.
          </p>
          <ol className="grid gap-2 sm:grid-cols-5">
            {[
              `Every minute, the monitor takes each page's opens of the last ${r.windowMinutes} minutes, per organization`,
              `Fewer than ${r.minLoads} opens: the minute is skipped, too few to judge`,
              `It counts the minutes in a row the slowest 5 of 100 stay over each limit (over ${fmtLimit(th.pageLoad.warning)}, ${fmtLimit(th.pageLoad.slow)}, ${fmtLimit(th.pageLoad.critical)})`,
              "The count is reached: an incident opens and the email goes out",
              `${r.resolveMinutes} calm minutes in a row (or no opens): the incident resolves${r.recoveryEmail ? ", with a recovery email" : ""}`,
            ].map((t, i) => (
              <li key={i} className="rounded-lg bg-card px-3 py-2.5 shadow-card"><span className="mb-1 block text-xs text-faint">Step {i + 1}</span>{t}</li>
            ))}
          </ol>
          <div className="relative overflow-x-auto">
            <table className="w-full text-left text-[0.8125rem]">
              <thead className="text-xs text-faint"><tr><th className="py-1.5 pr-4 font-normal">Email</th><th className="py-1.5 pr-4 font-normal">When</th><th className="py-1.5 font-normal">Inside the {r.cooldownMinutes} min cooldown</th></tr></thead>
              <tbody className="[&_td]:border-t [&_td]:border-border [&_td]:py-2 [&_td]:pr-4">
                <tr><td className="text-foreground">Warning, Slow, Critical</td><td>An incident opens at that level</td><td>Held back (recorded as suppressed)</td></tr>
                <tr><td className="text-foreground">Worse level</td><td>An open incident gets worse, once per level</td><td>Always sent</td></tr>
                <tr><td className="text-foreground">Escalation</td><td>Still open {r.escalationMinutes} minutes after it started, once</td><td>Always sent</td></tr>
                <tr><td className="text-foreground">Recovery</td><td>{r.recoveryEmail ? `${r.resolveMinutes} calm minutes in a row` : "Switched off in Thresholds & Rules"}</td><td>Always sent</td></tr>
              </tbody>
            </table>
          </div>
          <div>
            <h4 className="mb-1.5 text-sm font-medium text-foreground">What does not send an email</h4>
            <ul className="list-disc space-y-1 pl-5">
              <li>Failed requests, first byte, main content, API and database limits: they colour the screen only</li>
              <li>A page or organization whose monitoring is paused</li>
              <li>Minutes with fewer than {r.minLoads} opens</li>
              <li>A page that was slow for fewer minutes in a row than the rule</li>
              <li>The same level again for an incident that already emailed it</li>
            </ul>
          </div>
          <div>
            <h4 className="mb-1.5 text-sm font-medium text-foreground">Example with your settings</h4>
            <ul className="grid gap-1 tabular">
              <li>09:00 · Candidates' slowest 5 of 100 opens reach 4.6 s, over the {fmtLimit(th.pageLoad.critical)} Critical limit</li>
              <li>09:{String(r.consecutiveMinutes - 1).padStart(2, "0")} · {r.consecutiveMinutes} minutes in a row: the incident opens, Critical email sent</li>
              {r.escalationMinutes < 600 && <li>{clock(9 * 60 + r.consecutiveMinutes - 1 + r.escalationMinutes)} · still open: escalation email</li>}
              <li>Then {r.resolveMinutes} calm minutes in a row: resolved{r.recoveryEmail ? ", recovery email" : ""}</li>
            </ul>
          </div>
          <div>
            <h4 className="mb-1.5 text-sm font-medium text-foreground">Last emails sent</h4>
            {!sent.data ? <Skeleton className="h-12" /> : !sent.data.items.length ? <p>No email has been sent yet.</p> : (
              <ul className="grid gap-1">
                {sent.data.items.map((a) => (
                  <li key={a.id} className="flex flex-wrap gap-x-3"><span className="tabular text-faint">{new Date(a.at).toLocaleString()}</span><span className="text-foreground">{a.subject}</span><span>to {a.recipients.length}</span></li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Dialog>
  );
}

const clock = (minutes: number) => `${String(Math.floor(minutes / 60) % 24).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;

/* ------------------------------------------------------------------ Problem summary */
function ProblemSummary({ scope, onClose, onPrompt }: { scope: Scope; onClose: () => void; onPrompt: (routes: string[]) => void }) {
  const q = usePerf<PagesOut>("pages", scope, { measured: false, limit: 100, sort: "status", dir: "desc" });
  const rows = useMemo(() => q.data?.items ?? [], [q.data]);
  const problems = rows.filter((r) => needsWork(resolveOf(r)));
  const [picked, setPicked] = useState<string[] | null>(null);
  const chosen = picked ?? problems.map((r) => r.route);
  const toggle = (routes: string[], on: boolean) => setPicked((p) => {
    const cur = p ?? problems.map((r) => r.route);
    return on ? [...new Set([...cur, ...routes])] : cur.filter((x) => !routes.includes(x));
  });
  const groups = GROUP_ORDER.map((g) => ({ g, rows: problems.filter((r) => resolveOf(r)!.kind === g) })).filter((x) => x.rows.length);
  const fine = rows.filter((r) => r.loads && !needsWork(resolveOf(r)));
  const notOpened = rows.filter((r) => !r.loads);
  const count = (s: string) => rows.filter((r) => r.status === s).length;
  const restart = problems.some((r) => resolveOf(r)?.noReply && resolveOf(r)?.restartAt);
  const text = [
    `Page performance — ${q.data?.scope.organizationName ?? "All organizations"} · ${q.data?.scope.periodLabel ?? ""}`,
    `${problems.length} of ${rows.filter((r) => r.loads).length} opened pages need attention`, "",
    ...groups.flatMap(({ g, rows: rs }) => [GROUP_TITLE[g], ...rs.map((r) => `- ${r.name} (${r.route}): ${resolveOf(r)!.text} — ${resolveOf(r)!.why}`), ""]),
  ].join("\n");
  return (
    <Dialog open onClose={onClose} wide title="Problem summary" description="Every page that needs attention, grouped by what to do about it"
      footer={<>
        <Button variant="outline" disabled={!problems.length} onClick={() => copy(text, "Summary copied")}><ClipboardCopy /> Copy summary</Button>
        <Button disabled={!chosen.length} onClick={() => onPrompt(chosen)}><Sparkles /> Fix prompt for the {plural(chosen.length, "page")}</Button>
      </>}>
      {!q.data ? <Skeleton className="h-64" /> : (
        <div className="space-y-4 text-[0.8125rem]">
          <p className={cn("rounded-lg px-3 py-2.5", problems.length ? "bg-warning-soft text-foreground" : "bg-success-soft text-foreground")}>
            {problems.length ? <><b>{plural(problems.length, "page")} need attention</b> out of {plural(rows.filter((r) => r.loads).length, "page")} opened in this period.</>
              : <><b>Nothing to fix.</b> Every page opened in this period is within every limit.</>}
          </p>
          <div className="grid grid-cols-5 gap-2 max-sm:grid-cols-3">
            {(["critical", "slow", "warning", "healthy"] as const).map((s) => (
              <div key={s} className="rounded-lg bg-sunken px-3 py-2"><p className="flex items-center gap-1.5 text-xs text-faint"><StatusDot status={s} />{STATUS_LABEL[s]}</p><p className="text-lg font-medium tabular">{count(s)}</p></div>
            ))}
            <div className="rounded-lg bg-sunken px-3 py-2"><p className="flex items-center gap-1.5 text-xs text-faint"><StatusDot status="none" />Not opened</p><p className="text-lg font-medium tabular">{notOpened.length}</p></div>
          </div>
          {problems.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg bg-sunken px-3 py-2">
              <span className="tabular">{chosen.length} of {plural(problems.length, "page")} picked</span>
              <Button variant="ghost" size="sm" onClick={() => setPicked(problems.map((r) => r.route))}>Pick all {problems.length}</Button>
              <Button variant="ghost" size="sm" onClick={() => setPicked([])}>Clear</Button>
            </div>
          )}
          {groups.map(({ g, rows: rs }) => {
            const all = rs.every((r) => chosen.includes(r.route));
            return (
              <div key={g} className="rounded-lg bg-card shadow-card">
                <label className="flex items-center gap-2.5 border-b border-border px-3 py-2 font-medium">
                  <input type="checkbox" className="h-4 w-4 accent-[var(--primary)]" checked={all} onChange={(e) => toggle(rs.map((r) => r.route), e.target.checked)} />
                  {GROUP_TITLE[g]} <span className="font-normal text-faint tabular">{rs.length}</span>
                </label>
                <ul>
                  {rs.map((r) => {
                    const res = resolveOf(r)!;
                    return (
                      <li key={r.route} className="flex items-start gap-2.5 border-b border-border px-3 py-2 last:border-0">
                        <input type="checkbox" aria-label={`Pick ${r.name}`} className="mt-0.5 h-4 w-4 accent-[var(--primary)]" checked={chosen.includes(r.route)}
                          onChange={(e) => toggle([r.route], e.target.checked)} />
                        <div className="min-w-0 flex-1">
                          <p className="flex flex-wrap items-center gap-2"><span className="font-medium">{r.name}</span><span className="text-faint">{r.route}</span><StatusBadge status={r.status} /></p>
                          <p className="mt-0.5">{res.text}</p>
                          <p className="text-xs text-faint">{res.why}</p>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </div>
            );
          })}
          {restart && <p className="text-xs text-faint">The backend restarted in this period: requests with no reply around a restart are marked as such and are not faults to chase.</p>}
          {fine.length > 0 && (
            <div>
              <p className="mb-1.5 text-xs text-faint">Fine · within every limit</p>
              <div className="flex flex-wrap gap-1.5">{fine.map((r) => <span key={r.route} className="rounded-md bg-success-soft px-2 py-0.5 text-xs text-success">{r.name}</span>)}</div>
            </div>
          )}
        </div>
      )}
    </Dialog>
  );
}

async function copy(text: string, done: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(done);
  } catch {
    toast.error("Could not copy: your browser refused access to the clipboard");
  }
}

/* ------------------------------------------------------------------ Fix prompt */
function FixPrompt({ scope, routes, onlyProblems, onClose }: { scope: Scope; routes: string[]; onlyProblems: boolean; onClose: () => void }) {
  const [out, setOut] = useState<PromptOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const key = routes.join(",");
  useEffect(() => {
    let live = true;
    setOut(null);
    setError(null);
    api.post<PromptOut>("/page-performance/pages/ai-prompt", { routes: key ? key.split(",") : [], onlyProblems, ...scope })
      .then((r) => live && setOut(r))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : "The prompt could not be made"));
    return () => { live = false; };
  }, [key, onlyProblems, scope]);
  const download = () => {
    if (!out) return;
    const url = URL.createObjectURL(new Blob([out.markdown], { type: "text/markdown;charset=utf-8" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: out.filename });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const nothing = out && !out.markdown;
  return (
    <Dialog open onClose={onClose} wide title="Fix prompt" description="A ready-to-paste request for an AI coding assistant, written from these pages' own figures"
      footer={<>
        <Button variant="outline" disabled={!out || !!nothing} onClick={download}><Download /> Download .md</Button>
        <a href="https://claude.ai/new" target="_blank" rel="noopener noreferrer"
          className="inline-flex h-9 items-center gap-2 rounded-lg px-3.5 text-sm shadow-raise hover:bg-hover [&_svg]:h-4 [&_svg]:w-4">
          <ExternalLink /> Open claude.ai
        </a>
        <Button disabled={!out || !!nothing} onClick={() => out && copy(out.markdown, "Prompt copied").then(() => setCopied(true))}>
          {copied ? <Check /> : <ClipboardCopy />} Copy prompt
        </Button>
      </>}>
      {error ? <p className="rounded-lg bg-destructive-soft px-3 py-2.5 text-sm text-destructive">{error}</p> : !out ? <Skeleton className="h-72" /> : (
        <div className="space-y-3 text-[0.8125rem]">
          {out.pages.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {out.pages.map((p) => <span key={p.route} className="inline-flex items-center gap-1.5 rounded-md bg-sunken px-2 py-0.5 text-xs"><StatusDot status={p.status} />{p.name}</span>)}
            </div>
          )}
          {out.skipped.length > 0 && (
            <p className="text-xs text-faint">Left out — nothing to fix: {out.skipped.map((s) => `${s.name} (${s.reason})`).join(", ")}</p>
          )}
          {nothing ? (
            <p className="rounded-lg bg-success-soft px-3 py-2.5 text-foreground"><b>Nothing to fix.</b> The pages you picked were within every limit or not opened in this period.</p>
          ) : (
            <>
              <p className="flex items-start gap-2 rounded-lg bg-sunken px-3 py-2 text-muted-foreground">
                <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                The prompt holds figures only: page names, timings, API address patterns and table names. No candidate, job or person is in it.
                It tells the assistant to make the pages faster without changing what they do.
              </p>
              <ol className="grid gap-2 sm:grid-cols-3">
                {["Copy prompt", "Open Claude in your coding tool or at claude.ai", "Paste it with the code open"].map((s, i) => (
                  <li key={s} className="rounded-lg bg-card px-3 py-2 shadow-card"><span className="mr-1.5 text-faint tabular">{i + 1}</span>{s}</li>
                ))}
              </ol>
              <pre className="perf-md max-h-[44vh] overflow-auto rounded-lg bg-sunken p-3 text-foreground">{out.markdown}</pre>
            </>
          )}
        </div>
      )}
    </Dialog>
  );
}

/* ------------------------------------------------------------------ Edit page & thresholds */
type OverrideForm = Record<Metric, Record<"warning" | "slow" | "critical", string>>;

function EditPage({ scope, route, onClose }: { scope: Scope; route: string; onClose: () => void }) {
  const q = usePerf<PagesOut>("pages", scope, { measured: false, limit: 100 });
  const settings = usePerf<Settings>("settings", null);
  const row = q.data?.items.find((r) => r.route === route);
  const qc = useQueryClient();
  const [name, setName] = useState<string | null>(null);
  const [kind, setKind] = useState<string | null>(null);
  const [monitored, setMonitored] = useState<boolean | null>(null);
  const [ov, setOv] = useState<OverrideForm | null>(null);
  const base = settings.data?.thresholds;
  const form: OverrideForm | null = ov ?? (row ? Object.fromEntries(METRICS.map((m) => [m, Object.fromEntries(LEVELS.map((l) => [l,
    row.overrides?.[m]?.[l] !== undefined ? String(row.overrides[m]![l]) : ""]))])) as OverrideForm : null);
  const save = useMutation({
    mutationFn: () => {
      const overrides: Record<string, Record<string, number>> = {};
      for (const m of METRICS) for (const l of LEVELS) {
        const v = form![m][l].trim();
        if (v) (overrides[m] ??= {})[l] = Number(v);
      }
      return api.put("/page-performance/pages/settings", { route, name: (name ?? row!.name).trim(), kind: kind ?? row!.kind, monitored: monitored ?? row!.monitored, overrides });
    },
    onSuccess: () => {
      toast.success("Page saved");
      qc.invalidateQueries({ queryKey: PERF_KEY });
      onClose();
    },
  });
  const problem = (() => {
    if (!form || !base) return null;
    if (!(name ?? row?.name ?? "").trim()) return "Give the page a name";
    for (const m of METRICS) {
      const merged = LEVELS.map((l) => {
        const raw = form[m][l].trim();
        return raw ? Number(raw) : base[m][l];
      });
      for (const l of LEVELS) {
        const raw = form[m][l].trim();
        if (raw && (raw.length > 8 || !/^\d*\.?\d+$/.test(raw) || !(Number(raw) > 0))) return `${METRIC_LABEL[m]}: ${l} must be a positive number`;
      }
      if (!(merged[0] <= merged[1] && merged[1] <= merged[2])) return `${METRIC_LABEL[m]}: Warning ≤ Slow ≤ Critical.`;
    }
    return null;
  })();
  return (
    <Dialog open onClose={onClose} wide title="Edit page & thresholds" description={route}
      footer={<>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button loading={save.isPending} disabled={!row || !!problem} onClick={() => save.mutate()}>Save page</Button>
      </>}>
      {!row || !form || !base ? <Skeleton className="h-64" /> : (
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_12rem_auto]">
            <div><Label htmlFor="perf-page-name">Name</Label><Input id="perf-page-name" maxLength={80} value={name ?? row.name} onChange={(e) => setName(e.target.value)} /></div>
            <div><Label>Type</Label><Select value={kind ?? row.kind} onChange={setKind} options={KINDS.map((k) => ({ value: k, label: KIND_LABEL[k] }))} aria-label="Page type" /></div>
            <div><Label>Monitoring</Label><div className="flex h-9 items-center gap-2 text-sm"><Switch checked={monitored ?? row.monitored} onChange={setMonitored} label="Monitoring" />{(monitored ?? row.monitored) ? "On" : "Paused: no emails"}</div></div>
          </div>
          <div>
            <p className="mb-2 text-[0.8125rem] text-muted-foreground">Limits for this page only. Leave a box empty to use the global limit shown in grey.</p>
            <div className="relative overflow-x-auto">
              <table className="w-full min-w-[36rem] text-[0.8125rem]">
                <thead className="text-xs text-faint"><tr><th className="py-1.5 text-left font-normal">Measure</th>{LEVELS.map((l) => <th key={l} className="py-1.5 text-left font-normal capitalize">{l}</th>)}</tr></thead>
                <tbody>
                  {METRICS.map((m) => (
                    <tr key={m} className="border-t border-border">
                      <td className="py-2 pr-3">{METRIC_LABEL[m]}</td>
                      {LEVELS.map((l) => (
                        <td key={l} className="py-1.5 pr-2">
                          <div className="relative">
                            <Input inputMode="decimal" maxLength={8} aria-label={`${METRIC_LABEL[m]} ${l}`} className="h-8 pr-7"
                              placeholder={String(base[m][l])} value={form[m][l]}
                              onChange={(e) => setOv({ ...form, [m]: { ...form[m], [l]: e.target.value } })} />
                            <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-xs text-faint">{SECONDS.includes(m) ? "s" : m === "degradation" ? "%" : "%"}</span>
                          </div>
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          {problem && <p className="text-sm text-destructive">{problem}</p>}
          {save.isError && <p className="text-sm text-destructive">{save.error instanceof ApiError ? save.error.message : "Could not save"}</p>}
          <p className="text-xs text-faint">Current status in this scope: {STATUS_LABEL[row.status]} · slowest 5 of 100 {fmtMs(row.p95)} · failed requests {fmtPct(row.errors)}</p>
        </div>
      )}
    </Dialog>
  );
}

export type { Thresholds };
