/* featureos:global-header@1.0.0 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { applyDisplay, DEFAULT_DISPLAY, KEYS, loadDisplay, saveDisplay, type Display } from "./display";

interface DisplayState {
  display: Display;
  /** Apply and save at once: there is no Save button. */
  update: (patch: Partial<Display>) => void;
  /** Light, Candihub teal, medium, default spacing. Recent colours are kept. */
  reset: () => void;
  /** Show a custom colour across the whole page without saving it (the picker's live preview); null puts back the
   *  saved choice. */
  preview: (hex: string | null) => void;
}

const Ctx = createContext<DisplayState | null>(null);

export function DisplayProvider({ children }: { children: ReactNode }) {
  const [display, setDisplay] = useState<Display>(() => loadDisplay());
  const current = useRef(display);
  current.current = display;

  useEffect(() => applyDisplay(display), [display]);

  // Another tab changed the settings: follow it.
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === KEYS.display) setDisplay(loadDisplay());
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const update = useCallback((patch: Partial<Display>) => {
    setDisplay((d) => {
      const next = { ...d, ...patch };
      saveDisplay(next);
      return next;
    });
  }, []);

  const reset = useCallback(() => {
    setDisplay((d) => {
      const next = { ...DEFAULT_DISPLAY, custom: d.custom }; // the last custom colour stays one click away
      saveDisplay(next);
      return next;
    });
  }, []);

  const preview = useCallback((hex: string | null) => {
    applyDisplay(hex ? { ...current.current, accent: "custom", custom: hex } : current.current);
  }, []);

  const value = useMemo(() => ({ display, update, reset, preview }), [display, update, reset, preview]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useDisplay() {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useDisplay must be used inside DisplayProvider");
  return ctx;
}
