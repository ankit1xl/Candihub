/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth";
import { api } from "@/lib/api";
import type { PipelineSummary } from "@/lib/types";
import { cn } from "@/lib/utils";
import { agoText, clock, inboxSummary, TONE_TEXT } from "@/lib/inbox";
import { useActiveIndicator, useNow } from "@/lib/motion";
import { clampSidebarWidth, loadSidebarCollapsed, loadSidebarWidth, saveSidebarCollapsed, saveSidebarWidth, SIDEBAR } from "@/lib/display";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { EXTRA_PAGES, isActive, visibleNav } from "@/lib/routes";
import { typingInField } from "@/lib/searchUtil";
import { APP_NAME, BrandLogo, BrandMark } from "./Brand";
import { GlobalHeader } from "./GlobalHeader";
import { SearchPalette } from "./SearchPalette";
import { SignOutDialog } from "./SignOutDialog";
import { ExportProvider } from "./export/ExportDialog";

const rootPx = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
/** The widest the sidebar may be, in rem: the page keeps at least 60% of the window. */
const maxWidth = () => Math.max(SIDEBAR.min, Math.min(SIDEBAR.max, (window.innerWidth * 0.4) / rootPx()));

export function Layout() {
  const { can } = useAuth();
  const [collapsed, setCollapsed] = useState(loadSidebarCollapsed);
  const [width, setWidth] = useState(() => Math.min(loadSidebarWidth(), clampSidebarWidth(maxWidth()))); // rem, while open
  const [dragging, setDragging] = useState(false);
  const asideRef = useRef<HTMLElement>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [signOut, setSignOut] = useState<{ open: boolean; from: HTMLElement | null }>({ open: false, from: null });
  const [scrolled, setScrolled] = useState(false);
  const location = useLocation();
  const navRef = useRef<HTMLElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const paletteFrom = useRef<HTMLElement | null>(null);
  const items = visibleNav(can);
  const pages = useMemo(() => [...visibleNav(can), ...EXTRA_PAGES], [can]);
  const indicator = useActiveIndicator(navRef, `${location.pathname}|${collapsed}|${drawerOpen}|${width}`);

  const toggleCollapse = useCallback(() => {
    // Below 1024px the sidebar is a drawer: the same action opens it.
    if (window.matchMedia("(max-width: 1023px)").matches) {
      setDrawerOpen((o) => !o);
      return;
    }
    setCollapsed((c) => {
      saveSidebarCollapsed(!c);
      return !c;
    });
  }, []);

  /* ------------------------------------------------ resizing the sidebar by dragging its edge */
  const apply = (next: { collapsed: boolean; width: number }, save: boolean) => {
    setCollapsed(next.collapsed);
    setWidth(next.width);
    if (save) {
      saveSidebarCollapsed(next.collapsed);
      saveSidebarWidth(next.width);
    }
  };

  const startResize = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const handle = e.currentTarget;
    const left = asideRef.current?.getBoundingClientRect().left ?? 0;
    const px = rootPx();
    const limit = maxWidth();
    const startWidth = width;
    let cur = { collapsed, width };
    handle.setPointerCapture(e.pointerId);
    handle.focus({ preventScroll: true });
    setDragging(true);
    document.documentElement.classList.add("gh-resizing");
    const move = (ev: PointerEvent) => {
      const rem = (ev.clientX - left) / px;
      // Folding keeps the width it had before this drag, so opening it again brings that width back
      cur = rem < SIDEBAR.snap ? { collapsed: true, width: startWidth } : { collapsed: false, width: clampSidebarWidth(Math.min(rem, limit)) };
      apply(cur, false);
    };
    const stop = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", stop);
      handle.removeEventListener("pointercancel", stop);
      document.documentElement.classList.remove("gh-resizing");
      setDragging(false);
      apply(cur, true);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", stop);
    handle.addEventListener("pointercancel", stop);
  };

  const resizeKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 3 : 1; // rem
    let next: { collapsed: boolean; width: number } | null = null;
    if (e.key === "ArrowRight") next = collapsed ? { collapsed: false, width } : { collapsed: false, width: clampSidebarWidth(Math.min(width + step, maxWidth())) };
    else if (e.key === "ArrowLeft") next = collapsed ? null : width <= SIDEBAR.min ? { collapsed: true, width } : { collapsed: false, width: clampSidebarWidth(width - step) };
    else if (e.key === "Home") next = { collapsed: false, width: SIDEBAR.min };
    else if (e.key === "End") next = { collapsed: false, width: clampSidebarWidth(maxWidth()) };
    else if (e.key === "Enter" || e.key === " ") next = { collapsed: !collapsed, width };
    if (!next) return;
    e.preventDefault();
    apply(next, true);
  };

  // Double-click: back to the default width, open
  const resetWidth = () => apply({ collapsed: false, width: SIDEBAR.default }, true);

  // A window made narrower never leaves the sidebar wider than 40% of it
  useEffect(() => {
    const onResize = () => setWidth((w) => Math.min(w, clampSidebarWidth(maxWidth())));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const openPalette = useCallback((from?: HTMLElement | null) => {
    paletteFrom.current = from ?? (document.activeElement as HTMLElement | null);
    setPaletteOpen(true);
  }, []);
  const closePalette = useCallback(() => {
    setPaletteOpen(false);
    const back = paletteFrom.current;
    window.setTimeout(() => back?.isConnected && back.focus({ preventScroll: true }), 0);
  }, []);
  const askSignOut = useCallback((from: HTMLElement | null) => setSignOut({ open: true, from }), []);
  const askSignOutFromPalette = useCallback(() => setSignOut({ open: true, from: paletteFrom.current }), []);

  // Ctrl/⌘ K opens search from anywhere (and closes it again); "/" opens it when focus is not in a text field.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (paletteOpen) closePalette();
        else openPalette();
      } else if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey && !paletteOpen && !typingInField(e.target)) {
        e.preventDefault();
        openPalette();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [paletteOpen, openPalette, closePalette]);

  useEscape(drawerOpen, ESC_RANK.drawer, () => setDrawerOpen(false));

  // New page: back to the top, close the drawer
  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0 });
    setDrawerOpen(false);
  }, [location.pathname]);

  // The drawer is only for narrow screens: widening the window closes it
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const onChange = () => mq.matches && setDrawerOpen(false);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const sidebar = (mobile: boolean) => {
    const wide = mobile || !collapsed;
    return (
      <div className={cn("flex h-full flex-col gap-1 py-3", wide ? "px-3" : "px-2")}>
        <Link to="/dashboard" aria-label={`${APP_NAME} home`} title={wide ? undefined : APP_NAME}
          className={cn("mb-2.5 flex h-11 shrink-0 items-center gap-2.5 rounded-[10px] transition-colors hover:bg-hover", wide ? "px-2" : "justify-center")}>
          <BrandMark />
          {wide && <BrandLogo className="h-4.75" />}
        </Link>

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
                aria-label={wide ? undefined : n.label}
                className={cn(
                  "group relative z-[1] flex h-8.5 items-center gap-2.5 rounded-lg text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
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
      </div>
    );
  };

  return (
    <ExportProvider>
    <div className="flex h-full bg-background">
      {/* Below 1024px the sidebar is a drawer over the page */}
      {drawerOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="anim-fade absolute inset-0 bg-[var(--scrim)] backdrop-blur-[2px]" onClick={() => setDrawerOpen(false)} aria-hidden />
          <aside aria-label="Main menu" className="anim-slide-in-left absolute inset-y-2 left-2 w-[min(280px,calc(100vw-16px))] overflow-y-auto rounded-2xl bg-background shadow-pop">
            {sidebar(true)}
          </aside>
        </div>
      )}

      <aside
        ref={asideRef}
        id="main-menu"
        aria-label="Main menu"
        data-dragging={dragging}
        className="gh-aside hidden shrink-0 lg:block"
        style={{ width: `${collapsed ? SIDEBAR.rail : width}rem` }}
      >
        <div className="h-full overflow-hidden">{sidebar(false)}</div>
        <div
          role="separator"
          aria-orientation="vertical"
          aria-controls="main-menu"
          aria-label="Resize sidebar"
          aria-valuemin={Math.round(SIDEBAR.rail * 16)}
          aria-valuemax={Math.round(SIDEBAR.max * 16)}
          aria-valuenow={Math.round((collapsed ? SIDEBAR.rail : width) * 16)}
          aria-valuetext={collapsed ? "Folded to icons" : `${Math.round(width * 16)} pixels wide`}
          tabIndex={0}
          title="Drag to resize. Double-click for the default width"
          className="gh-resize"
          data-dragging={dragging}
          onPointerDown={startResize}
          onDoubleClick={resetWidth}
          onKeyDown={resizeKey}
        />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col lg:py-2 lg:pr-2">
        <main
          ref={mainRef}
          onScroll={(e) => setScrolled(e.currentTarget.scrollTop > 4)}
          className="relative min-h-0 flex-1 overflow-y-auto bg-panel lg:rounded-2xl lg:shadow-panel"
        >
          <GlobalHeader
            collapsed={collapsed}
            onToggleCollapse={toggleCollapse}
            onOpenDrawer={() => setDrawerOpen(true)}
            paletteOpen={paletteOpen}
            onOpenPalette={openPalette}
            onSignOut={askSignOut}
            scrolled={scrolled}
          />
          <div key={location.pathname} className="page-enter mx-auto max-w-[87.5rem] px-4 pb-14 pt-5 lg:px-7">
            <Outlet />
          </div>
        </main>
      </div>

      <SearchPalette open={paletteOpen} onClose={closePalette} pages={pages} onToggleSidebar={toggleCollapse} onSignOut={askSignOutFromPalette} />
      <SignOutDialog open={signOut.open} onClose={() => setSignOut((s) => ({ ...s, open: false }))} returnFocus={signOut.from} />
    </div>
    </ExportProvider>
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
  return <span className="ml-auto inline-flex h-4.5 items-center rounded-[5px] bg-primary-soft px-1.5 text-[0.6875rem] text-primary">Live</span>;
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
      qc.invalidateQueries({ queryKey: ["notifications"] }); // the bell has news too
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
      <Link to={target} title={title} aria-label={title} className="mx-auto grid h-9 w-9 place-items-center rounded-lg transition-colors hover:bg-hover">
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
      <div className="flex items-center gap-2 text-[0.8125rem]">
        <span className={cn("live-dot", TONE_TEXT[box.tone], pulse && "pulse")} />
        <span className="[overflow-wrap:anywhere] font-medium">{title}</span>
      </div>
      <p className="mt-1.5 line-clamp-2 [overflow-wrap:anywhere] text-xs leading-[1.125rem] text-faint">{sub}</p>
      {n > 0 && (
        <>
          <div className="mt-1 flex justify-between gap-2 text-xs text-faint">
            <span className="[overflow-wrap:anywhere]">
              {box.checking ? "Looking for new CVs" : box.lastChecked ? agoText(Math.floor((now - box.lastChecked) / 1000)).replace(/^c/, "C") : "Not checked yet"}
            </span>
            {!box.checking && box.nextIn !== null && <span className="tabular shrink-0">next {clock(box.nextIn)}</span>}
          </div>
          <div className="mt-2.5 h-0.75 overflow-hidden rounded-full bg-muted">
            <div className={cn("h-full w-full origin-left rounded-full transition-transform duration-1000 ease-linear", box.checking ? "bg-warning" : "bg-primary")}
              style={{ transform: `scaleX(${progress})` }} />
          </div>
        </>
      )}
    </Link>
  );
}
