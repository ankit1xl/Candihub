/* featureos:scheduled-reports-module@1.0.10 */
// A row's menu (Edit, Send now, Duplicate, Sent history, Delete). Drawn in a portal at the button, so the table box
// (which scrolls sideways) never clips it or grows a scrollbar. Arrow keys move, Escape closes, focus goes back.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { MoreHorizontal } from "lucide-react";
import { ESC_RANK, useEscape } from "@/lib/escape";

export interface MenuItem {
  key: string;
  label: string;
  icon: ReactNode;
  danger?: boolean;
  onSelect: () => void;
}

export function RowMenu({ label, items }: { label: string; items: MenuItem[] }) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; up: boolean } | null>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  const close = useCallback((focusBack = true) => {
    setOpen(false);
    setPos(null);
    if (focusBack) btn.current?.focus({ preventScroll: true });
  }, []);
  useEscape(open, ESC_RANK.panel, () => close());

  const place = useCallback(() => {
    const b = btn.current, m = menu.current;
    if (!b || !m) return;
    const r = b.getBoundingClientRect();
    const h = m.offsetHeight, w = m.offsetWidth;
    const up = window.innerHeight - r.bottom < h + 12 && r.top > h + 12;
    const left = Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8));
    setPos({ top: up ? r.top - h - 4 : r.bottom + 4, left, up });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    place();
    menu.current?.querySelector<HTMLButtonElement>("button")?.focus({ preventScroll: true });
  }, [open, place]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!btn.current?.contains(t) && !menu.current?.contains(t)) close(false);
    };
    const onMove = (e: Event) => {
      if (menu.current?.contains(e.target as Node)) return;
      close(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    window.addEventListener("scroll", onMove, true);
    window.addEventListener("resize", onMove);
    return () => {
      document.removeEventListener("pointerdown", onDown, true);
      window.removeEventListener("scroll", onMove, true);
      window.removeEventListener("resize", onMove);
    };
  }, [open, close]);

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const list = Array.from(menu.current?.querySelectorAll<HTMLButtonElement>("button") ?? []);
    const i = list.findIndex((b) => b === document.activeElement);
    const to = e.key === "ArrowDown" ? (i + 1) % list.length : e.key === "ArrowUp" ? (i - 1 + list.length) % list.length
      : e.key === "Home" ? 0 : e.key === "End" ? list.length - 1 : -1;
    if (e.key === "Tab") {
      close(false);
      return;
    }
    if (to < 0) return;
    e.preventDefault();
    list[to]?.focus();
  };

  return (
    <>
      <button
        ref={btn}
        type="button"
        className="rp-target inline-grid h-8 w-8 place-items-center rounded-lg text-muted-foreground transition-colors hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={(e) => {
          e.stopPropagation();
          if (open) close();
          else setOpen(true);
        }}
      >
        <MoreHorizontal className="h-4 w-4" aria-hidden />
      </button>
      {open && createPortal(
        <div
          ref={menu}
          role="menu"
          aria-label={label}
          className="rp-menu"
          onKeyDown={onKey}
          onClick={(e) => e.stopPropagation()}
          // right/bottom "auto" in both states: .rp-menu sets right: 0, which with left: 0 stretched the hidden menu across
          // the screen, so it was measured far too wide and placed at the left edge.
          style={pos ? { position: "fixed", top: pos.top, left: pos.left, right: "auto", bottom: "auto" } : { position: "fixed", top: 0, left: 0, right: "auto", bottom: "auto", visibility: "hidden" }}
        >
          {items.map((it) => (
            <button
              key={it.key}
              type="button"
              role="menuitem"
              data-danger={it.danger || undefined}
              onClick={() => {
                close(false);
                it.onSelect();
              }}
            >
              {it.icon}
              {it.label}
            </button>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}
