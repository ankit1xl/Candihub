import { useEffect, useRef } from "react";
import { prefersReducedMotion } from "@/lib/motion";

/*
 * The landing hero's backdrop: a field of small cells, the same cells a CV's sections become once they are
 * embedded. A reading band sweeps across and lights them, a few of them in highlighter yellow, and the cells near
 * the cursor wake up. One canvas, drawn at about 30 frames a second and only while the hero is on screen. With
 * reduced motion it is a single still frame.
 */

const GAP = 22;
const DOT = 3;
const FRAME_MS = 32;
const BAND = 240;

const rand = (i: number, seed: number) => {
  const x = Math.sin(i * 12.9898 + seed * 78.233) * 43758.5453;
  return x - Math.floor(x);
};
const smooth = (t: number) => {
  const c = Math.min(1, Math.max(0, t));
  return c * c * (3 - 2 * c);
};
/** A band with a sharp leading edge and a long tail; `d` is the distance ahead of the edge, in band widths. */
const band = (d: number) => (d > 0 ? Math.exp(-d * d * 40) : Math.exp(d * 1.6));

export function LandingField() {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    const host = canvas?.parentElement;
    const ctx = canvas?.getContext("2d");
    const base = document.createElement("canvas");
    const baseCtx = base.getContext("2d");
    if (!canvas || !host || !ctx || !baseCtx) return;
    const reduced = prefersReducedMotion();

    let w = 0;
    let h = 0;
    let dpr = 1;
    let n = 0;
    let xs = new Float32Array(0);
    let ys = new Float32Array(0);
    let gain = new Float32Array(0);
    let seed = new Float32Array(0);
    let amp = new Float32Array(0);
    let hot = new Uint8Array(0);

    /** Lays the cells out and paints the resting field once, so a frame only has to draw the lit cells. */
    const build = () => {
      w = host.clientWidth;
      h = host.clientHeight;
      if (!w || !h) {
        n = 0;
        return;
      }
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = base.width = Math.round(w * dpr);
      canvas.height = base.height = Math.round(h * dpr);
      const cols = Math.floor(w / GAP) + 1;
      const rows = Math.floor(h / GAP) + 1;
      const ox = (w - (cols - 1) * GAP) / 2;
      const oy = (h - (rows - 1) * GAP) / 2;
      n = cols * rows;
      xs = new Float32Array(n);
      ys = new Float32Array(n);
      gain = new Float32Array(n);
      seed = new Float32Array(n);
      amp = new Float32Array(n);
      hot = new Uint8Array(n);
      const wide = w >= 1024;
      baseCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
      baseCtx.clearRect(0, 0, w, h);
      baseCtx.fillStyle = "#eef0f5";
      for (let i = 0; i < n; i++) {
        const x = ox + (i % cols) * GAP;
        const y = oy + Math.floor(i / cols) * GAP;
        // Quiet behind the copy, gone at the bottom edge, softer under the navigation
        const g = (wide ? 0.2 + 0.8 * smooth((x / w - 0.3) / 0.28) : 0.45) * smooth((h - y) / 180) * (0.5 + 0.5 * smooth(y / 140));
        xs[i] = x;
        ys[i] = y;
        gain[i] = g;
        seed[i] = rand(i, 1);
        amp[i] = rand(i, 3);
        hot[i] = rand(i, 2) < 0.07 ? 1 : 0;
        baseCtx.globalAlpha = (0.05 + 0.08 * seed[i]!) * g;
        baseCtx.fillRect(x - DOT / 2, y - DOT / 2, DOT, DOT);
      }
      baseCtx.globalAlpha = 1;
    };

    const draw = (t: number, px: number, py: number, pk: number) => {
      if (!n) return;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.globalAlpha = 1;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(base, 0, 0);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const span = w + h * 0.5 + 900;
      const c1 = ((t / 11) % 1) * span - 250; // the reading band, moving right
      const c2 = (1 - ((t / 17 + 0.4) % 1)) * span - 250; // a fainter one coming back
      for (let pass = 0; pass < 2; pass++) {
        ctx.fillStyle = pass ? "#eab308" : "#2fc4b2";
        for (let i = 0; i < n; i++) {
          if (hot[i] !== pass) continue;
          const x = xs[i]!;
          const y = ys[i]!;
          const g = gain[i]!;
          const s = seed[i]!;
          const m = 0.25 + 0.75 * amp[i]!;
          const u = x + y * 0.5;
          const tw = Math.sin(t * (0.5 + s * 1.3) + s * 50);
          const spark = tw > 0.97 ? (tw - 0.97) / 0.03 : 0;
          let a = ((band((u - c1) / BAND) * 0.6 + band((c2 - u) / BAND) * 0.28) * m + spark * 0.3) * g;
          if (pk > 0.01) {
            const dx = x - px;
            const dy = y - py;
            a += pk * Math.exp(-(dx * dx + dy * dy) / 22000) * 0.75 * m * Math.max(g, 0.5);
          }
          if (a < 0.02) continue;
          const size = a > 0.45 ? DOT + 1 : DOT;
          ctx.globalAlpha = Math.min(0.9, a);
          ctx.fillRect(x - size / 2, y - size / 2, size, size);
        }
      }
      ctx.globalAlpha = 1;
    };

    const still = () => draw(4.2, 0, 0, 0);

    const pointer = { cx: 0, cy: 0, at: -1e9, x: 0, y: 0, k: 0 };
    const onMove = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      pointer.cx = e.clientX;
      pointer.cy = e.clientY;
      pointer.at = performance.now();
    };

    let raf = 0;
    let last = 0;
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      if (now - last < FRAME_MS) return;
      const dt = Math.min(100, now - last);
      last = now;
      const box = host.getBoundingClientRect();
      const tx = pointer.cx - box.left;
      const ty = pointer.cy - box.top;
      const near = now - pointer.at < 2500 && tx >= 0 && tx <= w && ty >= 0 && ty <= h;
      if (pointer.k < 0.01) {
        pointer.x = tx;
        pointer.y = ty;
      } else {
        pointer.x += (tx - pointer.x) * 0.3;
        pointer.y += (ty - pointer.y) * 0.3;
      }
      pointer.k += ((near ? 1 : 0) - pointer.k) * (1 - Math.exp(-dt / 280));
      draw(now / 1000, pointer.x, pointer.y, pointer.k);
    };

    build();
    still();
    const ro = new ResizeObserver(() => {
      build();
      still();
    });
    ro.observe(host);

    let io: IntersectionObserver | undefined;
    if (!reduced) {
      window.addEventListener("pointermove", onMove, { passive: true });
      // Started right away; the observer then stops it whenever the hero is off screen
      raf = requestAnimationFrame(tick);
      io = new IntersectionObserver(([e]) => {
        cancelAnimationFrame(raf);
        raf = e?.isIntersecting ? requestAnimationFrame(tick) : 0;
      });
      io.observe(host);
    }

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      io?.disconnect();
      window.removeEventListener("pointermove", onMove);
    };
  }, []);

  return <canvas ref={ref} className="lp-field" aria-hidden />;
}
