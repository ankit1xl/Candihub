import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";

export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

const easeOutQuart = (t: number) => 1 - Math.pow(1 - t, 4);

/**
 * Tweens a number from its previous value to the new one (from 0 on first render).
 * Returns the value to display. Non-finite input is shown as-is.
 */
export function useCountUp(value: number, { duration = 900, delay = 0, decimals = 0 } = {}): number {
  const [display, setDisplay] = useState(() => (prefersReducedMotion() ? value : 0));
  const from = useRef(prefersReducedMotion() ? value : 0);
  const shown = useRef(display);

  useEffect(() => {
    if (!Number.isFinite(value)) return;
    if (prefersReducedMotion()) {
      from.current = value;
      shown.current = value;
      setDisplay(value);
      return;
    }
    const start = from.current === value ? value : shown.current;
    if (start === value) {
      setDisplay(value);
      return;
    }
    let raf = 0;
    const t0 = performance.now() + delay;
    const factor = Math.pow(10, decimals);
    const tick = (now: number) => {
      const t = Math.min(1, Math.max(0, (now - t0) / duration));
      const v = Math.round((start + (value - start) * easeOutQuart(t)) * factor) / factor;
      shown.current = v;
      setDisplay(v);
      if (t < 1) raf = requestAnimationFrame(tick);
      else from.current = value;
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value, duration, delay, decimals]);

  return Number.isFinite(value) ? display : value;
}

/** True after the first paint, so CSS transitions can run from their initial state. */
export function useMountedFlag(delay = 0): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    let r1 = 0;
    let r2 = 0;
    let to = 0;
    r1 = requestAnimationFrame(() => {
      r2 = requestAnimationFrame(() => {
        to = window.setTimeout(() => setOn(true), delay);
      });
    });
    return () => {
      cancelAnimationFrame(r1);
      cancelAnimationFrame(r2);
      clearTimeout(to);
    };
  }, [delay]);
  return on;
}

export interface IndicatorBox {
  x: number;
  y: number;
  w: number;
  h: number;
  ready: boolean;
}

/**
 * Measures the active child of a container (marked with `data-active="true"`) so an indicator can
 * slide to it. Re-measures on resize and whenever `dep` changes.
 */
export function useActiveIndicator(container: RefObject<HTMLElement | null>, dep: unknown): IndicatorBox {
  const [box, setBox] = useState<IndicatorBox>({ x: 0, y: 0, w: 0, h: 0, ready: false });
  const measure = useCallback(() => {
    const root = container.current;
    const el = root?.querySelector<HTMLElement>('[data-active="true"]');
    if (!root || !el) {
      setBox((b) => (b.w === 0 && !b.ready ? b : { ...b, w: 0, ready: false }));
      return;
    }
    const next = { x: el.offsetLeft, y: el.offsetTop, w: el.offsetWidth, h: el.offsetHeight };
    setBox((b) => (b.x === next.x && b.y === next.y && b.w === next.w && b.h === next.h && b.ready ? b : { ...next, ready: true }));
  }, [container]);

  useLayoutEffect(() => {
    measure();
  }, [measure, dep]);

  useEffect(() => {
    const root = container.current;
    if (!root || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => measure());
    ro.observe(root);
    document.fonts?.ready.then(measure).catch(() => undefined);
    return () => ro.disconnect();
  }, [container, measure]);

  return box;
}

/** Re-renders every `ms` milliseconds (for live relative times and countdowns). */
export function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(id);
  }, [ms]);
  return now;
}
