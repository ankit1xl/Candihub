/* featureos:mail-summary@1.0.0 */
// The dialog shell for the schedule and time zone dialogs. It behaves like the Dialog in components/ui (Escape for the
// topmost layer only, focus kept inside, focus back to the opener, the page behind does not scroll) but has the fixed
// header and footer with only the body scrolling, the sheet on narrow screens, and views that replace each other
// inside one panel without replaying the opening motion.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ArrowLeft, X } from "lucide-react";
import { ESC_RANK, useEscape } from "@/lib/escape";
import "./schedule.css";

const FOCUSABLE =
  'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),iframe,[tabindex]:not([tabindex="-1"])';

/** True when this panel is the topmost modal on the page (modals are added to the end of <body> as they open). */
function isTop(panel: HTMLElement): boolean {
  const all = document.querySelectorAll('[role="dialog"][aria-modal="true"],[role="alertdialog"][aria-modal="true"]');
  return all[all.length - 1] === panel;
}

export function Shell({ labelledBy, describedBy, onEscape, onDismiss, size = "wide", view, children }: {
  labelledBy: string;
  describedBy?: string;
  /** Escape: back from an inner view, or cancel. */
  onEscape: () => void;
  /** A click on the dimmed page around the dialog. */
  onDismiss: () => void;
  size?: "wide" | "narrow";
  /** Which view is showing (styles only: the test view takes the full height). */
  view?: string;
  children: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  // What had focus as the dialog opened (the button that opened it), noted before anything inside takes focus.
  const [opener] = useState(() => (typeof document !== "undefined" ? (document.activeElement as HTMLElement | null) : null));
  const downOnScrim = useRef(false);

  useEscape(true, ESC_RANK.dialog, () => onEscape());

  useLayoutEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    // A field that took the focus as it mounted (autoFocus) keeps it; otherwise the panel takes it.
    if (!panel.current?.contains(document.activeElement)) panel.current?.focus({ preventScroll: true });
    return () => {
      document.body.style.overflow = prev;
      if (opener && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, [opener]);

  useEffect(() => {
    // Tab and Shift+Tab stay inside the dialog.
    const onKey = (e: KeyboardEvent) => {
      const p = panel.current;
      if (e.key !== "Tab" || !p || !isTop(p)) return;
      const items = Array.from(p.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.tabIndex >= 0 && (el.offsetParent !== null || el === document.activeElement));
      if (!items.length) {
        e.preventDefault();
        p.focus();
        return;
      }
      const first = items[0], last = items[items.length - 1];
      const at = document.activeElement;
      if (e.shiftKey && (at === first || at === p || !p.contains(at))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (at === last || !p.contains(at))) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  return createPortal(
    <div className="sd-root">
      <div
        className="sd-scrim"
        aria-hidden
        onPointerDown={(e) => { downOnScrim.current = e.target === e.currentTarget; }}
        onClick={(e) => {
          // Only a click that started on the dimmed page closes (not a text selection dragged out of the dialog).
          if (downOnScrim.current && e.target === e.currentTarget) onDismiss();
          downOnScrim.current = false;
        }}
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
        aria-describedby={describedBy}
        tabIndex={-1}
        className="sd-panel"
        data-size={size}
        data-view={view}
      >
        {children}
      </div>
    </div>,
    document.body,
  );
}

/** Header: icon tile (or back arrow), title, subtitle, close. */
export function Header({ icon, back, title, subtitle, titleId, subtitleId, onClose }: {
  icon?: ReactNode;
  /** Shows a back arrow instead of the tile; `focus` gives it the focus as the view opens. */
  back?: { label: string; onClick: () => void; focus?: boolean };
  title: string;
  subtitle?: ReactNode;
  titleId: string;
  subtitleId?: string;
  onClose: () => void;
}) {
  return (
    <div className="sd-head">
      {back ? (
        <button type="button" className="sd-icon-btn sd-focus -ml-2" onClick={back.onClick} aria-label={back.label} autoFocus={back.focus}>
          <ArrowLeft aria-hidden />
        </button>
      ) : (
        icon && <div className="sd-tile" aria-hidden>{icon}</div>
      )}
      <div className="min-w-0 flex-1 self-center">
        <h2 id={titleId} className="sd-title">{title}</h2>
        {subtitle && <p id={subtitleId} className="sd-subtitle">{subtitle}</p>}
      </div>
      <button type="button" className="sd-icon-btn sd-focus -mr-2" onClick={onClose} aria-label="Close">
        <X aria-hidden />
      </button>
    </div>
  );
}
