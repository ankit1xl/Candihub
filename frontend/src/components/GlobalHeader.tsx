/* featureos:global-header@1.0.0 featureos:mail-summary@1.0.0 */
import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from "react";
import { Link, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Bell, ChevronDown, ChevronRight, Eye, LogOut, Mail, Menu, PanelLeftClose, Search, ShieldCheck, SlidersVertical, Upload, UserRound } from "lucide-react";
import { api } from "@/lib/api";
import { accountRoleLabel, useAuth } from "@/lib/auth";
import { useExitView } from "./CompanyView";
import { badgeText } from "@/lib/display";
import { useUnreadCount } from "@/lib/notifications";
import { crumbFor } from "@/lib/routes";
import { displayName, initials, isMac } from "@/lib/searchUtil";
import { companyKey, companyParam } from "@/lib/companies";
import type { CandidateProfile, Company, JobDetail } from "@/lib/types";
import { cn } from "@/lib/utils";
import { DisplayPanel } from "./DisplayPanel";
import { HeaderPopover, ripple, RippleHost } from "./HeaderPopover";
import { NotificationsPanel } from "./NotificationsPanel";
import { Kbd } from "./ui";
import { CompanyLogo } from "./CompanyForm";

type Panel = "notifications" | "display" | "profile" | null;

function Avatar({ name, email, large }: { name?: string | null; email?: string | null; large?: boolean }) {
  return <span className={cn("gh-av", large && "lg")} aria-hidden>{initials(name, email)}</span>;
}

/* ---------------------------------------------------------------- breadcrumb */
function RecordName({ kind, id }: { kind: "candidate" | "job" | "company"; id: string }) {
  // The same queries the record pages make, so the name costs no extra request.
  const candidate = useQuery({
    queryKey: ["candidate", id],
    queryFn: () => api.get<CandidateProfile>(`/candidates/${id}`),
    enabled: kind === "candidate",
  });
  const job = useQuery({ queryKey: ["job", id], queryFn: () => api.get<JobDetail>(`/jobs/${id}`), enabled: kind === "job" });
  const companyId = kind === "company" ? companyParam(id) : null;
  const company = useQuery({
    queryKey: companyKey(companyId ?? 0),
    queryFn: () => api.get<Company>(`/companies/${companyId}`),
    enabled: companyId !== null,
  });
  const name = kind === "candidate" ? candidate.data?.full_name || (candidate.data ? `Candidate #${id}` : null)
    : kind === "company" ? company.data?.name ?? null
    : job.data?.title ?? null;
  return <>{name ?? (kind === "candidate" ? "Candidate" : kind === "company" ? "Company" : "Job")}</>;
}

function Breadcrumb() {
  const { pathname, search } = useLocation();
  const { user, viewing } = useAuth();
  const c = crumbFor(pathname, search, user?.role);
  // A company's pages are headed by the company's name
  const section = c.section === "Workspace" && user?.company ? user.company.name : c.section;
  return (
    <nav aria-label="You are here" className="gh-crumbs">
      {/* When the header is tight, the company's name gives way before the page's name does */}
      <span className="lvl inline-flex min-w-0 items-center gap-1.5" title={section !== c.section ? (viewing ? `Viewing ${section}, read-only` : `Your company: ${section}`) : undefined}
        style={section !== c.section ? { flexShrink: 20 } : undefined}>
        {section !== c.section && user?.company?.logo_url && <CompanyLogo url={user.company.logo_url} name={user.company.name} className="h-4.5 w-4.5 rounded-[5px]" />}
        <span className="truncate">{section}</span>
      </span>
      <ChevronRight className="sep" aria-hidden />
      {c.record ? (
        <>
          <Link to={c.pageTo!} className="lvl transition-colors">{c.page}</Link>
          <ChevronRight className="sep" aria-hidden />
          <b className="cur record" aria-current="page"><RecordName kind={c.record.kind} id={c.record.id} /></b>
        </>
      ) : (
        <b className="cur" aria-current="page">{c.page}</b>
      )}
    </nav>
  );
}

/* ---------------------------------------------------------------- profile menu */
function ProfileMenu({ onClose, onSignOut }: { onClose: () => void; onSignOut: () => void }) {
  const { user, viewing } = useAuth();
  const { exit, pending } = useExitView();
  const first = useRef<HTMLElement>(null);
  useEffect(() => {
    first.current?.focus({ preventScroll: true });
  }, []);
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp" && e.key !== "Home" && e.key !== "End") return;
    const items = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('[role="menuitem"]'));
    const at = items.indexOf(document.activeElement as HTMLElement);
    const next = e.key === "Home" ? 0 : e.key === "End" ? items.length - 1 : (at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    e.preventDefault();
    items[next]?.focus();
  };
  const role = accountRoleLabel(user);
  const item = "flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-sm text-foreground outline-none transition-colors hover:bg-hover focus-visible:bg-hover";
  return (
    <div onKeyDown={onKey}>
      <div className="flex items-center gap-3 bg-[radial-gradient(120%_100%_at_100%_0%,var(--acc-soft),transparent_70%)] px-4 pb-4 pt-4">
        <Avatar name={user?.full_name} email={user?.email} large />
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{displayName(user?.full_name) ?? "Signed in"}</p>
          {user?.email && <p className="truncate text-xs text-muted-foreground">{user.email}</p>}
          {user?.company && (
            <p className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground" title={viewing ? "The company you are viewing, read-only" : undefined}>
              {user.company.logo_url && <CompanyLogo url={user.company.logo_url} name={user.company.name} className="h-4 w-4 rounded" />}
              <span className="truncate">{user.company.name}</span>
            </p>
          )}
          {role && (
            <span className="mt-1.5 inline-flex items-center gap-1 rounded-full bg-panel px-2 py-0.5 font-mono text-[0.6875rem] text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
              <ShieldCheck className="h-3 w-3" aria-hidden />
              {role}
            </span>
          )}
        </div>
      </div>
      <div className="gh-stagger border-t border-border p-1.5">
        {viewing ? (
          <button
            ref={first as RefObject<HTMLButtonElement>}
            type="button"
            role="menuitem"
            disabled={pending}
            onClick={() => void exit()}
            style={{ ["--i" as string]: 0 }}
            className={item}
          >
            <Eye className="h-4 w-4 text-faint" aria-hidden /> Exit company view
          </button>
        ) : (
          <>
            <Link
              ref={first as RefObject<HTMLAnchorElement>}
              role="menuitem"
              to="/settings?tab=account"
              onClick={onClose}
              style={{ ["--i" as string]: 0 }}
              className={item}
            >
              <UserRound className="h-4 w-4 text-faint" aria-hidden /> My account
            </Link>
            <Link role="menuitem" to="/email-settings" onClick={onClose} style={{ ["--i" as string]: 1 }} className={item}>
              <Mail className="h-4 w-4 text-faint" aria-hidden /> Email settings
            </Link>
          </>
        )}
        <hr className="my-1.5 border-border" />
        <button
          type="button"
          role="menuitem"
          aria-controls="signout-confirm"
          onClick={onSignOut}
          style={{ ["--i" as string]: viewing ? 1 : 2 }}
          className="flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-sm text-destructive outline-none transition-colors hover:bg-destructive-soft focus-visible:bg-destructive-soft"
        >
          <LogOut className="h-4 w-4" aria-hidden /> Sign out
        </button>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- the header */
export function GlobalHeader({
  collapsed, onToggleCollapse, onOpenDrawer, paletteOpen, onOpenPalette, onSignOut, scrolled,
}: {
  collapsed: boolean;
  onToggleCollapse: () => void;
  onOpenDrawer: () => void;
  paletteOpen: boolean;
  onOpenPalette: (from: HTMLElement) => void;
  onSignOut: (from: HTMLElement | null) => void;
  scrolled: boolean;
}) {
  const { user, can, viewing } = useAuth();
  const { pathname } = useLocation();
  const [panel, setPanel] = useState<Panel>(null);
  const bell = useRef<HTMLButtonElement>(null);
  const sliders = useRef<HTMLButtonElement>(null);
  const me = useRef<HTMLButtonElement>(null);
  const out = useRef<HTMLButtonElement>(null);
  const picker = useRef<HTMLDivElement>(null);
  // The bell is the account's own: it is put away during the super admin's read-only company view.
  const unreadQ = useUnreadCount(!!user && !viewing);
  const unread = unreadQ.data?.count ?? 0; // on a failed refresh the badge keeps its last number
  const badge = badgeText(unread);
  const [bump, setBump] = useState(false);
  const prevUnread = useRef<number | null>(null);

  // The badge bumps when the number changes
  useEffect(() => {
    if (unreadQ.data === undefined) return;
    if (prevUnread.current !== null && prevUnread.current !== unread && unread > 0) {
      setBump(true);
      const t = window.setTimeout(() => setBump(false), 400);
      prevUnread.current = unread;
      return () => clearTimeout(t);
    }
    prevUnread.current = unread;
  }, [unread, unreadQ.data]);

  // Any open panel closes when the palette opens or the page changes
  useEffect(() => {
    if (paletteOpen) setPanel(null);
  }, [paletteOpen]);
  useEffect(() => setPanel(null), [pathname]);

  const buttonOf = (p: Panel) => (p === "notifications" ? bell : p === "display" ? sliders : me);
  const toggle = (p: Exclude<Panel, null>) => setPanel((cur) => (cur === p ? null : p));
  const close = (restoreFocus: boolean) => {
    const was = panel;
    setPanel(null);
    if (restoreFocus && was) window.setTimeout(() => buttonOf(was).current?.focus({ preventScroll: true }), 0);
  };
  const signOutFrom = (el: HTMLElement | null) => {
    setPanel(null);
    onSignOut(el);
  };

  const name = displayName(user?.full_name) ?? "Signed in";
  const role = accountRoleLabel(user);

  return (
    <header className="gh" data-scrolled={scrolled}>
      <button type="button" className="gh-sq gh-menu" onClick={onOpenDrawer} aria-label="Open menu">
        <Menu />
      </button>
      <button
        type="button"
        className="gh-sq gh-collapse"
        onClick={onToggleCollapse}
        aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        aria-pressed={collapsed}
        title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
      >
        <PanelLeftClose />
      </button>

      <Breadcrumb />

      <button
        type="button"
        className="gh-search"
        onClick={(e) => onOpenPalette(e.currentTarget)}
        aria-label="Search everything"
        aria-haspopup="dialog"
        aria-controls="palette"
        aria-expanded={paletteOpen}
      >
        <Search />
        <span className="ph">Search everything…</span>
        <span className="kbds" aria-hidden><Kbd>{isMac ? "⌘" : "Ctrl"}</Kbd><Kbd>K</Kbd></span>
      </button>

      <div className="min-w-0 flex-1" />

      {can("recruiter") && pathname !== "/upload" && (
        <Link
          to="/upload"
          className="hidden h-8 shrink-0 items-center gap-2 rounded-lg bg-panel px-3 text-xs font-medium text-foreground shadow-raise transition-colors hover:bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring sm:inline-flex"
        >
          <Upload className="h-4 w-4" aria-hidden /> Upload CVs
        </Link>
      )}

      <div className="gh-end">
        <div className="gh-pill">
          {!viewing && <button
            ref={bell}
            type="button"
            className="gh-pb gh-bell"
            data-unread={unread > 0}
            data-tip="Notifications"
            style={{ ["--d" as string]: "180ms" }}
            aria-label={unread > 0 ? `Notifications, ${unread} unread` : "Notifications"}
            aria-haspopup="dialog"
            aria-controls="notif-panel"
            aria-expanded={panel === "notifications"}
            onPointerDown={ripple}
            onClick={() => toggle("notifications")}
          >
            <RippleHost />
            <Bell />
            {badge && <span className="gh-badge" data-bump={bump} aria-hidden>{badge}</span>}
          </button>}
          <button
            ref={sliders}
            type="button"
            className="gh-pb gh-sliders"
            data-tip="Display settings"
            style={{ ["--d" as string]: "240ms" }}
            aria-label="Display settings"
            aria-haspopup="dialog"
            aria-controls="display-panel"
            aria-expanded={panel === "display"}
            onPointerDown={ripple}
            onClick={() => toggle("display")}
          >
            <RippleHost />
            <SlidersVertical />
          </button>
          <span className="gh-sep" aria-hidden />
          <button
            ref={me}
            type="button"
            className="gh-me relative"
            aria-label="Your profile"
            aria-haspopup="menu"
            aria-controls="profile-menu"
            aria-expanded={panel === "profile"}
            onPointerDown={ripple}
            onClick={() => toggle("profile")}
          >
            <RippleHost />
            <span className="gh-av-wrap" aria-hidden>
              <Avatar name={user?.full_name} email={user?.email} />
              <span className="gh-online" />
            </span>
            <span className="lines">
              <span className="name" title={name}>{name}</span>
              {role && (
                <span className="co" title={role}>
                  <ShieldCheck aria-hidden />
                  <span>{role}</span>
                </span>
              )}
            </span>
            <span className="gh-chev" aria-hidden><ChevronDown /></span>
          </button>
        </div>
        <button
          ref={out}
          type="button"
          className="gh-out tip-end"
          data-tip="Sign out"
          aria-label="Sign out"
          aria-haspopup="dialog"
          aria-controls="signout-confirm"
          onPointerDown={ripple}
          onClick={() => signOutFrom(out.current)}
        >
          <RippleHost />
          <LogOut />
        </button>
      </div>

      <HeaderPopover anchor={bell} open={panel === "notifications"} onClose={close} width={360} label="Notifications" id="notif-panel">
        <NotificationsPanel unread={unread} onClose={() => close(false)} />
      </HeaderPopover>
      <HeaderPopover anchor={sliders} open={panel === "display"} onClose={close} width={332} label="Display settings" id="display-panel" ignore={[picker]}>
        <DisplayPanel pickerRef={picker} />
      </HeaderPopover>
      <HeaderPopover anchor={me} open={panel === "profile"} onClose={close} width={320} label="Your profile" id="profile-menu" role="menu">
        <ProfileMenu onClose={() => close(false)} onSignOut={() => signOutFrom(me.current)} />
      </HeaderPopover>
    </header>
  );
}
