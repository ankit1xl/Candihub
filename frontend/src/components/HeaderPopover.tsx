/* featureos:global-header@1.0.0 */
import { useCallback, useLayoutEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/utils";
import { ESC_RANK, useEscape } from "@/lib/escape";

/** A pointer press on a pill button sends a ring out from where it was pressed. */
export function ripple(e: ReactPointerEvent<HTMLElement>) {
  const host = e.currentTarget.querySelector<HTMLElement>(":scope > .gh-ripple-host");
  if (!host || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const box = e.currentTarget.getBoundingClientRect();
  const dot = document.createElement("span");
  dot.className = "gh-ripple";
  dot.style.setProperty("--x", `${e.clientX - box.left}px`);
  dot.style.setProperty("--y", `${e.clientY - box.top}px`);
  host.appendChild(dot);
  window.setTimeout(() => dot.remove(), 600);
}

export const RippleHost = () => <span className="gh-ripple-host" aria-hidden />;

interface Place {
  top: number;
  left: number;
  width: number;
  maxHeight: number;
}

/** 8px under its button, right-aligned to it, never closer than 8px to the edge; full width (8px margins) below 640px. */
function place(anchor: HTMLElement, width: number): Place {
  const r = anchor.getBoundingClientRect();
  const vw = document.documentElement.clientWidth;
  const vh = window.innerHeight;
  const top = Math.round(r.bottom + 8);
  const maxHeight = Math.max(160, vh - top - 8);
  if (vw < 640) return { top, left: 8, width: vw - 16, maxHeight };
  // Widths are given at the default text size and grow with the Text size setting, like everything else.
  const scale = parseFloat(getComputedStyle(document.documentElement).fontSize) / 16 || 1;
  const w = Math.min(Math.round(width * scale), vw - 16);
  const left = Math.min(Math.max(8, r.right - w), vw - 8 - w);
  return { top, left, width: w, maxHeight };
}

export function HeaderPopover({
  anchor, open, onClose, width, label, role = "dialog", id, children, className, ignore,
}: {
  anchor: RefObject<HTMLElement | null>;
  open: boolean;
  /** `restoreFocus` is false when the panel closed because of a click somewhere else. */
  onClose: (restoreFocus: boolean) => void;
  width: number;
  label: string;
  role?: "dialog" | "menu";
  id: string;
  children: ReactNode;
  className?: string;
  /** Clicks inside these elements do not count as "outside" (the colour picker next to the display panel). */
  ignore?: RefObject<HTMLElement | null>[];
}) {
  const panel = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<Place | null>(null);
  const close = useRef(onClose);
  close.current = onClose;
  const skip = useRef(ignore);
  skip.current = ignore;

  const reposition = useCallback(() => {
    if (anchor.current) setPos(place(anchor.current, width));
  }, [anchor, width]);

  useLayoutEffect(() => {
    if (!open) {
      setPos(null);
      return;
    }
    reposition();
    window.addEventListener("resize", reposition);
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (panel.current?.contains(t) || anchor.current?.contains(t)) return;
      if (skip.current?.some((r) => r.current?.contains(t))) return;
      close.current(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => {
      window.removeEventListener("resize", reposition);
      document.removeEventListener("pointerdown", onDown, true);
    };
  }, [open, reposition, anchor]);

  useEscape(open, ESC_RANK.panel, () => close.current(true));

  if (!open || !pos) return null;
  const style: CSSProperties = { top: pos.top, left: pos.left, width: pos.width, maxHeight: pos.maxHeight };
  return createPortal(
    <div ref={panel} id={id} role={role} aria-label={label} className={cn("gh-pop", className)} style={style}>
      {children}
    </div>,
    document.body,
  );
}
