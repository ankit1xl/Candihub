/* featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 */
import { useEffect, useRef } from "react";

/**
 * `Esc` closes the topmost thing only. Layers register while they are open, each with a rank, and one listener
 * calls the highest: colour picker (50) → sign-out dialog (40) → search palette (30) → header panel (20) →
 * menu drawer (10). The export preview (45) sits over the export dialog (40). Among equal ranks the one opened last wins.
 */
export const ESC_RANK = { picker: 50, preview: 45, dialog: 40, palette: 30, panel: 20, drawer: 10 } as const;

interface Layer {
  rank: number;
  order: number;
  handler: { current: (e: KeyboardEvent) => void };
}

const layers = new Set<Layer>();
let counter = 0;
let listening = false;

function onKeyDown(e: KeyboardEvent) {
  if (e.key !== "Escape" || e.defaultPrevented || layers.size === 0) return;
  // An open dropdown closes itself first (it handles its own Escape), without closing the dialog around it. Checked on
  // the whole page, not the key's target: Safari does not focus a button on click, so the key may come from elsewhere
  if (document.querySelector('[aria-haspopup="listbox"][aria-expanded="true"]')) return;
  let top: Layer | null = null;
  for (const l of layers) if (!top || l.rank > top.rank || (l.rank === top.rank && l.order > top.order)) top = l;
  if (top) {
    e.preventDefault();
    e.stopPropagation();
    top.handler.current(e);
  }
}

export function useEscape(active: boolean, rank: number, handler: (e: KeyboardEvent) => void) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    if (!active) return;
    if (!listening) {
      window.addEventListener("keydown", onKeyDown, true);
      listening = true;
    }
    const layer: Layer = { rank, order: ++counter, handler: ref };
    layers.add(layer);
    return () => {
      layers.delete(layer);
    };
  }, [active, rank]);
}
