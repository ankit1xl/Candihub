import { useCallback, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  Activity,
  Briefcase,
  ChevronsLeft,
  ChevronsRight,
  LayoutDashboard,
  LogOut,
  Mail,
  Menu,
  Moon,
  Search,
  Settings,
  Sun,
  Upload,
  Users,
} from "lucide-react";
import { roleLabel, useAuth } from "@/lib/auth";
import { api } from "@/lib/api";
import type { PipelineSummary } from "@/lib/types";
import { cn } from "@/lib/utils";
import { agoText, clock, inboxSummary, TONE_TEXT } from "@/lib/inbox";
import { useActiveIndicator, useNow } from "@/lib/motion";
import { Avatar, Button, Kbd } from "./ui";
import { APP_NAME, BrandLogo, BrandMark } from "./Brand";
import { CommandPalette } from "./CommandPalette";

const NAV = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "/upload", label: "Upload CVs", icon: Upload, role: "recruiter" as const },
  { to: "/pipeline", label: "Pipeline", icon: Mail },
  { to: "/candidates", label: "Candidates", icon: Users },
  { to: "/jobs", label: "Jobs & matching", icon: Briefcase },
  { to: "/processing", label: "Processing center", icon: Activity },
  { to: "/settings", label: "Settings", icon: Settings },
];

function useTheme() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  const toggle = () => {
    const next = !dark;
    document.documentElement.classList.toggle("dark", next);
    localStorage.setItem("ats-theme", next ? "dark" : "light");
    setDark(next);
  };
  return { dark, toggle };
}

function isActive(pathname: string, to: string, end?: boolean) {
  if (end) return pathname === to;
  return pathname === to || pathname.startsWith(to + "/");
}

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

export function Layout() {
  const { user, logout, can } = useAuth();
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("ats-sidebar") === "collapsed");
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [scrolled, setScrolled] = useState(false);
  const { dark, toggle } = useTheme();
  const location = useLocation();
  const navRef = useRef<HTMLElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const items = NAV.filter((n) => !n.role || can(n.role));
  const indicator = useActiveIndicator(navRef, `${location.pathname}|${collapsed}|${mobileOpen}`);

  const setCollapse = (v: boolean) => {
    setCollapsed(v);
    localStorage.setItem("ats-sidebar", v ? "collapsed" : "expanded");
  };

  // Ctrl/⌘ K opens search from anywhere
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Escape closes the mobile menu
  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMobileOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mobileOpen]);

  // New page: back to the top, close the mobile menu
  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0 });
    setMobileOpen(false);
  }, [location.pathname]);

  const closePalette = useCallback(() => setPaletteOpen(false), []);

  const sidebar = (mobile: boolean) => {
    const wide = mobile || !collapsed;
    return (
      <div className={cn("flex h-full flex-col gap-1 py-3", wide ? "px-3" : "px-2")}>
        <Link to="/" aria-label={`${APP_NAME} home`} title={wide ? undefined : APP_NAME}
          className={cn("flex h-11 items-center gap-2.5 rounded-[10px] transition-colors hover:bg-hover", wide ? "px-2" : "justify-center")}>
          <BrandMark />
          {wide && <BrandLogo className="h-[19px]" />}
        </Link>

        <button
          type="button"
          onClick={() => setPaletteOpen(true)}
          title={wide ? undefined : "Search"}
          className={cn(
            "mb-2.5 mt-1.5 flex h-[34px] items-center gap-2 rounded-lg bg-panel text-faint shadow-raise transition-[color,box-shadow] hover:text-muted-foreground",
            wide ? "px-2.5" : "justify-center",
          )}
        >
          <Search className="h-4 w-4 shrink-0" />
          {wide && <>
            <span className="text-sm">Search</span>
            <span className="ml-auto flex gap-0.5"><Kbd>{isMac ? "⌘" : "Ctrl"}</Kbd><Kbd>K</Kbd></span>
          </>}
        </button>

        <nav ref={mobile ? undefined : navRef} className="relative flex flex-col gap-0.5" aria-label="Main">
          {!mobile && (
            <span
              aria-hidden
              className={cn(
                "absolute left-0 top-0 rounded-lg bg-panel shadow-raise transition-[transform,height,width,opacity] duration-[340ms] ease-drawer dark:bg-muted",
                !indicator.ready && "opacity-0",
              )}
              style={{ width: indicator.w, height: indicator.h, transform: `translate(${indicator.x}px, ${indicator.y}px)` }}
            />
          )}
          {items.map((n) => {
            const active = isActive(location.pathname, n.to, n.end);
            return (
              <NavLink
                key={n.to}
                to={n.to}
                end={n.end}
                data-active={active}
                title={wide ? undefined : n.label}
                className={cn(
                  "group relative z-[1] flex h-[34px] items-center gap-2.5 rounded-lg text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  wide ? "px-2.5" : "justify-center",
                  active ? "text-foreground" : "text-muted-foreground hover:bg-hover hover:text-foreground",
                  mobile && active && "bg-panel shadow-raise dark:bg-muted",
                )}
              >
                <n.icon className={cn("h-4 w-4 shrink-0", active ? "text-foreground" : "text-faint group-hover:text-muted-foreground")} aria-hidden />
                {wide && <span className="truncate">{n.label}</span>}
                {wide && n.to === "/pipeline" && <PipelineBadge />}
              </NavLink>
            );
          })}
        </nav>

        <div className="mt-auto" />
        <InboxCard compact={!wide} isAdmin={can("super_admin")} />

        <div className={cn("mt-2 flex items-center gap-2 pt-1", wide ? "px-1" : "flex-col")}>
          <Avatar name={user?.full_name} size={28} />
          {wide && (
            <div className="min-w-0 flex-1 leading-4">
              <p className="truncate text-[13px] font-medium" title={user?.full_name}>{user?.full_name}</p>
              <p className="truncate text-xs text-faint">{roleLabel(user?.role)}</p>
            </div>
          )}
          <Button variant="ghost" size="icon" onClick={toggle} aria-label="Toggle dark mode" title={dark ? "Light mode" : "Dark mode"} className="text-muted-foreground">
            {dark ? <Sun /> : <Moon />}
          </Button>
          <Button variant="ghost" size="icon" onClick={logout} aria-label="Sign out" title="Sign out" className="text-muted-foreground">
            <LogOut />
          </Button>
        </div>
        {!mobile && (
          <button
            type="button"
            onClick={() => setCollapse(!collapsed)}
            className="mt-1 hidden h-8 items-center justify-center gap-2 rounded-lg text-xs text-faint transition-colors hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring lg:flex"
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? <ChevronsRight className="h-4 w-4" /> : <><ChevronsLeft className="h-4 w-4" /> Collapse</>}
          </button>
        )}
      </div>
    );
  };

  return (
    <div className="flex h-full bg-background">
      {/* Mobile navigation */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="anim-fade absolute inset-0 bg-black/35" onClick={() => setMobileOpen(false)} />
          <aside className="anim-slide-in-left absolute inset-y-2 left-2 w-[272px] overflow-y-auto rounded-2xl bg-background shadow-pop">{sidebar(true)}</aside>
        </div>
      )}

      <aside className={cn("hidden shrink-0 lg:block", collapsed ? "w-[68px]" : "w-[252px]")}>{sidebar(false)}</aside>

      <div className="flex min-w-0 flex-1 flex-col lg:py-2 lg:pr-2">
        <main
          ref={mainRef}
          onScroll={(e) => setScrolled(e.currentTarget.scrollTop > 4)}
          className="relative min-h-0 flex-1 overflow-y-auto bg-panel lg:rounded-2xl lg:shadow-panel"
        >
          <header
            className={cn(
              "sticky top-0 z-20 flex h-[52px] items-center gap-3 border-b bg-panel/85 px-4 backdrop-blur-md backdrop-saturate-150 transition-colors lg:px-7",
              scrolled ? "border-border" : "border-transparent",
            )}
          >
            <Button variant="ghost" size="icon" className="-ml-1 lg:hidden" onClick={() => setMobileOpen(true)} aria-label="Open navigation">
              <Menu />
            </Button>
            <Breadcrumb pathname={location.pathname} />
            <div className="flex-1" />
            <Button variant="ghost" size="icon" className="sm:hidden" onClick={() => setPaletteOpen(true)} aria-label="Search">
              <Search />
            </Button>
            {can("recruiter") && location.pathname !== "/upload" && (
              <Link to="/upload" className="hidden sm:block">
                <Button variant="outline" size="sm"><Upload /> Upload CVs</Button>
              </Link>
            )}
          </header>
          <div key={location.pathname} className="page-enter mx-auto max-w-[1400px] px-4 pb-14 pt-5 lg:px-7">
            <Outlet />
          </div>
        </main>
      </div>

      <CommandPalette open={paletteOpen} onClose={closePalette} pages={items.map(({ to, label, icon }) => ({ to, label, icon }))} />
    </div>
  );
}

const CRUMBS: Record<string, string> = {
  "": "Dashboard", upload: "Upload CVs", pipeline: "Pipeline", candidates: "Candidates", jobs: "Jobs & matching",
  compare: "Candidate comparison", processing: "Processing center", settings: "Settings",
};

function Breadcrumb({ pathname }: { pathname: string }) {
  const parts = pathname.split("/").filter(Boolean);
  const root = CRUMBS[parts[0] ?? ""] ?? "";
  let leaf: string | null = null;
  if (parts[0] === "candidates" && parts[1]) leaf = "Profile";
  if (parts[0] === "jobs" && parts[1]) leaf = parts[2] === "match" ? "Candidate scores" : "Job description";
  return (
    <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-[13px]">
      {leaf ? (
        <>
          <Link to={`/${parts[0]}`} className="truncate text-faint transition-colors hover:text-foreground">{root}</Link>
          <span className="text-faint/60">/</span>
          <span className="truncate font-medium">{leaf}</span>
        </>
      ) : (
        <span className="truncate font-medium">{root}</span>
      )}
    </nav>
  );
}

/* ---------------------------------------------------------------- live Gmail inbox */

function usePipelineSummary() {
  return useQuery({
    queryKey: ["pipeline-summary"],
    queryFn: () => api.get<PipelineSummary>("/pipeline/summary"),
    refetchInterval: (q) => (q.state.data?.counts.processing || q.state.data?.mailboxes.some((m) => m.check_requested) ? 3000 : 15000),
    retry: false,
  });
}

function PipelineBadge() {
  const q = usePipelineSummary();
  if (!q.data?.mailboxes.some((m) => m.connected && m.enabled)) return null;
  return <span className="ml-auto inline-flex h-[18px] items-center rounded-[5px] bg-primary-soft px-1.5 text-[11px] text-primary">Live</span>;
}

function InboxCard({ compact, isAdmin }: { compact: boolean; isAdmin: boolean }) {
  const q = usePipelineSummary();
  const qc = useQueryClient();
  const now = useNow(1000);
  const lastTotal = useRef<number | null>(null);

  // A toast when new CVs arrive by e-mail
  useEffect(() => {
    const total = q.data?.counts.received_total;
    if (total === undefined) return;
    if (lastTotal.current !== null && total > lastTotal.current) {
      const n = total - lastTotal.current;
      const jobs = q.data!.counts.ready_jobs;
      toast.success(`${n} new CV${n === 1 ? "" : "s"} received`, {
        description: jobs ? `Reading and scoring against ${jobs} open job${jobs === 1 ? "" : "s"}` : "Reading them now",
      });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
      qc.invalidateQueries({ queryKey: ["dashboard-overview"] });
    }
    lastTotal.current = total;
  }, [q.data, qc]);

  if (!q.data) return null;
  const interval = q.data.poll_interval_seconds || 120;
  const box = inboxSummary(q.data.mailboxes, now, interval);
  const n = box.live.length;
  const single = box.total === 1 ? box.states[0] : null;

  let title: string;
  if (box.total === 0) title = "Gmail not connected";
  else if (box.attention.length) title = box.attention.length === 1 && single ? single.s.label : `${box.attention.length} of ${box.total} inboxes need attention`;
  else if (box.checking) title = "Checking for new CVs…";
  else if (n === 0) title = box.total === 1 ? "Inbox paused" : "Inboxes paused";
  else title = n === 1 ? "Inbox connected" : `${n} inboxes connected`;
  const pulse = n > 0 && box.tone !== "danger";
  const target = box.total === 0 || box.attention.length ? (isAdmin ? "/settings?tab=gmail" : "/pipeline") : "/pipeline";

  if (compact) {
    return (
      <Link to={target} title={title} className="mx-auto grid h-9 w-9 place-items-center rounded-lg transition-colors hover:bg-hover">
        <span className={cn("live-dot", TONE_TEXT[box.tone], pulse && "pulse")} />
      </Link>
    );
  }

  const progress = box.checking ? 1 : box.nextIn === null ? 0 : (interval - box.nextIn) / interval;
  const sub = box.total === 0
    ? (isAdmin ? "Connect it in Settings → Gmail" : "Ask your super admin to connect it")
    : box.total === 1 ? (single!.m.email ?? "") : box.attention.length
      ? box.attention.map((x) => x.m.email).join(", ")
      : q.data.mailboxes.map((m) => m.label || m.email).filter(Boolean).join(", ");
  return (
    <Link to={target} className="block rounded-xl bg-panel p-3 shadow-card transition-shadow hover:shadow-raise">
      <div className="flex items-center gap-2 text-[13px]">
        <span className={cn("live-dot", TONE_TEXT[box.tone], pulse && "pulse")} />
        <span className="[overflow-wrap:anywhere] font-medium">{title}</span>
      </div>
      <p className="mt-1.5 line-clamp-2 [overflow-wrap:anywhere] text-xs leading-[18px] text-faint">{sub}</p>
      {n > 0 && (
        <>
          <div className="mt-1 flex justify-between gap-2 text-xs text-faint">
            <span className="[overflow-wrap:anywhere]">
              {box.checking ? "Looking for new CVs" : box.lastChecked ? agoText(Math.floor((now - box.lastChecked) / 1000)).replace(/^c/, "C") : "Not checked yet"}
            </span>
            {!box.checking && box.nextIn !== null && <span className="tabular shrink-0">next {clock(box.nextIn)}</span>}
          </div>
          <div className="mt-2.5 h-[3px] overflow-hidden rounded-full bg-muted">
            <div className={cn("h-full w-full origin-left rounded-full transition-transform duration-1000 ease-linear", box.checking ? "bg-warning" : "bg-primary")}
              style={{ transform: `scaleX(${progress})` }} />
          </div>
        </>
      )}
    </Link>
  );
}
