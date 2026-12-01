/* featureos:sign-in-code@1.0.0 */
import { createContext, useContext, useEffect, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from "react";
import { Link, Outlet } from "react-router-dom";
import { ArrowLeft, Loader2, ShieldCheck, type LucideIcon } from "lucide-react";
import { Wordmark } from "@/components/Brand";
import { CvWall, type LensMode } from "@/components/CvWall";
import "@/login.css";

/*
 * The frame every signed-out page shares (sign-in and "Try another way"): the dark room with the wall of CVs and the
 * reading lens, the wordmark, the way back to the home page, the left column for the content and the footer. Only
 * the content differs per page.
 */

export type SignInStatus = "idle" | "busy" | "success";

/** Stagger index for the entrance (--i) and for the exit on success (--o). */
export const stagger = (i: number, o = i) => ({ ["--i" as string]: i, ["--o" as string]: o }) as CSSProperties;

export const wait = (ms: number) => new Promise<void>((r) => window.setTimeout(r, ms));

interface ShellState {
  status: SignInStatus;
  mode: LensMode;
  flash: boolean;
}
const ShellContext = createContext<((s: ShellState) => void) | null>(null);

/**
 * The route layout for every signed-out page. It stays mounted while the person moves between them, so the wall of
 * CVs keeps running instead of starting over; each page reports its state with useSignInShell.
 */
export function SignInLayout() {
  const [state, setState] = useState<ShellState>({ status: "idle", mode: "idle", flash: false });
  return (
    <ShellContext.Provider value={setState}>
      <SignInShell {...state}>
        <Outlet />
      </SignInShell>
    </ShellContext.Provider>
  );
}

/** A page inside SignInLayout tells the frame whether it is busy, done or showing an error. */
export function useSignInShell(status: SignInStatus, mode: LensMode, flash = false) {
  const set = useContext(ShellContext);
  useEffect(() => {
    set?.({ status, mode, flash });
  }, [set, status, mode, flash]);
  useEffect(() => () => set?.({ status: "idle", mode: "idle", flash: false }), [set]);
}

function SignInShell({ status, mode, flash, children }: { status: SignInStatus; mode: LensMode; flash?: boolean; children: ReactNode }) {
  return (
    <div className="dark signin-root relative min-h-dvh overflow-x-hidden text-foreground lg:h-dvh lg:min-h-0 lg:overflow-hidden" data-status={status} data-error={flash || undefined}>
      <CvWall mode={mode} />

      <div className="si-frame relative z-10 flex min-h-dvh flex-col px-6 sm:px-12 lg:h-full lg:min-h-0 lg:px-16">
        <header className="si-rise si-out flex items-start justify-between gap-4" style={stagger(0)}>
          <Wordmark sub="ATS & candidate intelligence" />
          {/* The way back to the landing page, on every signed-out page */}
          <Link to="/" className="si-home" aria-label="Back to home page">
            <ArrowLeft aria-hidden />
            <span className="sm:hidden">Home</span>
            <span className="hidden sm:inline">Back to home</span>
          </Link>
        </header>

        <main className="si-main flex min-h-0 flex-1 items-center">
          <div className="w-full max-w-[580px]">{children}</div>
        </main>

        <footer className="si-rise si-out flex items-end justify-between gap-6 text-xs text-white/45" style={stagger(9, 4)}>
          <p className="flex items-center gap-1.5">
            <ShieldCheck className="h-3.5 w-3.5" />
            Candidate data is confidential. Access is logged.
          </p>
          <p className="hidden items-center gap-2 lg:flex">
            <span className="si-hint-ring" aria-hidden />
            Sample CVs · move the cursor to read one
          </p>
        </footer>
      </div>
    </div>
  );
}

/** A labelled input with a leading icon that turns teal on focus. `aside` sits at the right of the label row. */
export function SignInField({ id, label, icon: Icon, aside, trailing, below, children }: {
  id: string; label: string; icon: LucideIcon; aside?: ReactNode; trailing?: ReactNode; below?: ReactNode; children: ReactNode;
}) {
  return (
    <div>
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <label htmlFor={id} className="block text-[13px] font-medium text-foreground">
          {label}
        </label>
        {aside}
      </div>
      <div className="group relative">
        <Icon className="pointer-events-none absolute left-3.5 top-1/2 z-[1] h-4 w-4 -translate-y-1/2 text-faint transition-colors duration-200 group-focus-within:text-primary" />
        {children}
        {trailing}
      </div>
      {below}
    </div>
  );
}

/**
 * The primary button whose label rolls from idle to busy to done (see .login-btn in login.css).
 *
 * While it waits to be pressed it carries a small reading lens, the same idea as the lens over the wall of CVs
 * behind it: inside the lens the button is paper, its words a little larger and marked with the highlighter. The
 * lens crosses the label on its own every few seconds and follows the cursor while the cursor is on the button.
 */
export function MorphButton({ status, idle, busy, done, disabled, type = "submit", onClick }: {
  status: SignInStatus; idle: ReactNode; busy: string; done: string; disabled?: boolean; type?: "submit" | "button"; onClick?: () => void;
}) {
  // The lens position is written straight onto the button, as a share of its width and height
  const follow = (e: PointerEvent<HTMLButtonElement>) => {
    if (e.pointerType !== "mouse") return;
    const el = e.currentTarget;
    const box = el.getBoundingClientRect();
    el.style.setProperty("--si-lens", `${(((e.clientX - box.left) / box.width) * 100).toFixed(2)}%`);
    el.style.setProperty("--si-lens-y", `${(((e.clientY - box.top) / box.height) * 100).toFixed(2)}%`);
    el.dataset.lens = "follow";
  };
  const button = useRef<HTMLButtonElement>(null);
  const release = () => {
    const el = button.current;
    if (!el) return;
    delete el.dataset.lens;
    el.style.removeProperty("--si-lens");
    el.style.removeProperty("--si-lens-y");
  };
  // A button that cannot be pressed sends no "the cursor left" message, so the lens is let go here as well:
  // otherwise it could come back frozen where the cursor last was
  const waiting = status === "idle" && !disabled;
  useEffect(() => {
    if (!waiting) release();
  }, [waiting]);
  return (
    <>
      <button
        ref={button}
        type={type}
        className="login-btn"
        data-status={status}
        disabled={disabled || status !== "idle"}
        onClick={onClick}
        onPointerMove={follow}
        onPointerLeave={release}
      >
        <span className="lb" data-for="idle" aria-hidden={status !== "idle" || undefined}>
          {idle}
        </span>
        {/* What the lens shows: the same label again, on paper */}
        <span className="lb-lens" aria-hidden>
          <span className="lb-lens-in">{idle}</span>
        </span>
        <span className="lb" data-for="busy" aria-hidden={status !== "busy" || undefined}>
          <Loader2 className="h-4 w-4 animate-spin" />
          {busy}
        </span>
        <span className="lb" data-for="success" aria-hidden={status !== "success" || undefined}>
          <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
            <path className="lb-check" d="M5 12.5l4.5 4.5L19 7.5" />
          </svg>
          {done}
        </span>
      </button>
      <span className="sr-only" role="status">
        {status === "busy" ? busy : status === "success" ? done : ""}
      </span>
    </>
  );
}
