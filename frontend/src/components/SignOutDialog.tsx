/* featureos:global-header@1.0.0 */
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { LogOut } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { clearRecentSearches } from "@/lib/display";
import { ESC_RANK, useEscape } from "@/lib/escape";
import { Button } from "./ui";

/**
 * "Sign out?" Both ways out (the circle at the end of the header and the profile menu, plus the palette's action)
 * open this. Signing out ends the session on the server, clears this person's cached data and recent searches,
 * keeps the device's display settings, and goes to the sign-in page, even when the request fails.
 */
export function SignOutDialog({ open, onClose, returnFocus }: { open: boolean; onClose: () => void; returnFocus: HTMLElement | null }) {
  const { logout } = useAuth();
  const navigate = useNavigate();
  const stay = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);

  const cancel = () => {
    if (busy) return;
    onClose();
    window.setTimeout(() => returnFocus?.focus({ preventScroll: true }), 0);
  };

  useEscape(open, ESC_RANK.dialog, cancel);

  useEffect(() => {
    if (!open) return;
    setBusy(false);
    const t = window.setTimeout(() => stay.current?.focus({ preventScroll: true }), 10);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      clearTimeout(t);
      document.body.style.overflow = prev;
    };
  }, [open]);

  if (!open) return null;

  const signOut = async () => {
    setBusy(true);
    clearRecentSearches();
    await logout(); // signs out locally even if the server cannot be reached
    onClose();
    navigate("/login", { replace: true });
  };

  // Keep Tab inside the dialog
  const trap = (e: React.KeyboardEvent) => {
    if (e.key !== "Tab") return;
    const nodes = Array.from(box.current?.querySelectorAll<HTMLButtonElement>("button:not([disabled])") ?? []);
    if (nodes.length < 2) return;
    const [first, last] = [nodes[0]!, nodes[nodes.length - 1]!];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  return createPortal(
    <div className="fixed inset-0 z-[80] flex items-center justify-center p-4">
      <div className="anim-fade absolute inset-0 bg-[var(--scrim)] backdrop-blur-[2px]" onClick={cancel} aria-hidden />
      <div
        ref={box}
        id="signout-confirm"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="signout-title"
        aria-describedby="signout-desc"
        onKeyDown={trap}
        className="anim-enter relative w-[min(400px,calc(100vw-32px))] rounded-2xl bg-panel p-6 shadow-pop"
      >
        <span className="mb-4 grid h-10 w-10 place-items-center rounded-full bg-destructive-soft text-destructive">
          <LogOut className="h-[1.125rem] w-[1.125rem]" />
        </span>
        <h2 id="signout-title" className="text-[1.0625rem] font-medium leading-6">Sign out?</h2>
        <p id="signout-desc" className="mt-1 text-[0.8125rem] leading-5 text-muted-foreground">You will need your email and password to get back in.</p>
        <div className="mt-6 flex justify-end gap-2">
          <Button ref={stay} variant="outline" onClick={cancel} disabled={busy}>Stay signed in</Button>
          <Button variant="destructive" onClick={signOut} loading={busy}>Sign out</Button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
