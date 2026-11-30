/* featureos:global-header@1.0.0 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { prefersReducedMotion } from "@/lib/motion";

export interface DayPoint {
  key: string;
  date: Date;
  count: number;
}

const ACCENT = "var(--primary)";
const shade = (pct: number, to: "black" | "white") => `color-mix(in oklab, ${ACCENT} ${100 - pct}%, ${to})`;

/**
 * CVs received per day as 3D columns standing on a tilted floor. This period is solid teal; the
 * previous period stands one step behind as faint "ghost" columns. Columns grow from the floor.
 */
export function Columns3DChart({ current, previous, height = 330 }: { current: DayPoint[]; previous: DayPoint[]; height?: number }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [hover, setHover] = useState<number | null>(null);
  const [progress, setProgress] = useState(() => (prefersReducedMotion() ? 1 : 0));

  // Measure right away, then follow size changes
  useLayoutEffect(() => {
    const el = wrap.current;
    if (!el) return;
    setWidth(Math.floor(el.getBoundingClientRect().width));
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => setWidth(Math.floor(el.getBoundingClientRect().width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Columns grow from the floor once the chart has a size
  useEffect(() => {
    if (!width || prefersReducedMotion()) {
      setProgress(1);
      return;
    }
    let raf = 0;
    const t0 = performance.now() + 120;
    const step = (now: number) => {
      const t = Math.min(1, Math.max(0, (now - t0) / 1100));
      setProgress(1 - Math.pow(1 - t, 4));
      if (t < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
    // Only the first time the chart gets a width
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [width > 0]);

  const n = current.length;
  const prev = previous.slice(-n);
  const g = useMemo(() => {
    const max = Math.max(4, ...current.map((d) => d.count), ...prev.map((d) => d.count));
    const top = Math.ceil(max / 4) * 4;
    const compact = width < 560;
    const L = compact ? 26 : 34, R = compact ? 20 : 34, B = 30, T = 22;
    const slot = Math.max(1, (width - L - R) / Math.max(1, n));
    const w = Math.max(3, Math.min(34, slot * 0.46));
    const dx = w * 0.62, dy = -w * 0.38;
    const base = height - B;
    const ih = base - T - 20;
    const fdx = dx * 2.6, fdy = dy * 2.6;
    const x = (i: number) => L + slot * i + (slot - w) / 2;
    const h = (v: number) => (v / top) * ih;
    return { top, L, R, slot, w, dx, dy, base, fdx, fdy, x, h, compact };
  }, [current, prev, width, height, n]);

  const every = n > 21 ? 5 : n > 10 ? (g.compact ? 4 : 2) : g.compact && n > 7 ? 2 : 1;
  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    setHover(Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / Math.max(1, r.width)) * n))));
  };

  const prism = (i: number, value: number, p: number) => {
    const { x, w, dx, dy, base } = g;
    const X = x(i);
    const H = g.h(value) * p;
    const y = base - H;
    if (value === 0) {
      // an empty day is a flat tile on the floor
      return <path key={i} d={`M${X},${base} L${X + w},${base} L${X + w + dx},${base + dy} L${X + dx},${base + dy} Z`} style={{ fill: shade(70, "white") }} opacity={0.45} />;
    }
    return (
      <g key={i} className="transition-opacity duration-200" opacity={hover === null || hover === i ? 1 : 0.6}>
        <path d={`M${X + w},${y} L${X + w + dx},${y + dy} L${X + w + dx},${base + dy} L${X + w},${base} Z`} style={{ fill: shade(32, "black") }} />
        <path d={`M${X},${y} L${X + w},${y} L${X + w},${base} L${X},${base} Z`} fill="url(#col-front)" />
        <path d={`M${X},${y} L${X + dx},${y + dy} L${X + w + dx},${y + dy} L${X + w},${y} Z`} style={{ fill: shade(38, "white") }} />
        <path d={`M${X},${y} L${X + w},${y}`} stroke="rgb(255 255 255 / 0.55)" strokeWidth={1} />
      </g>
    );
  };

  const ghost = (i: number, value: number, p: number) => {
    if (value === 0) return null;
    const { x, w, dx, dy, base } = g;
    const X = x(i) + dx * 1.1;
    const y = base - g.h(value) * p;
    return (
      <g key={i} opacity={0.55} className="stroke-faint" strokeWidth={1} strokeDasharray="2 3">
        <path d={`M${X},${base} L${X},${y} L${X + dx},${y + dy} L${X + w + dx},${y + dy} L${X + w + dx},${base + dy} L${X + w},${base} Z`}
          style={{ fill: shade(88, "white") }} className="dark:opacity-40" />
        <path d={`M${X},${y} L${X + w},${y} L${X + w},${base} M${X + w},${y} L${X + w + dx},${y + dy}`} fill="none" />
      </g>
    );
  };

  const hc = hover !== null ? current[hover] : null;
  const hp = hover !== null ? prev[hover] : null;
  const total = current.reduce((a, d) => a + d.count, 0);

  return (
    <div ref={wrap} className="relative w-full" style={{ height }}>
      {width > 0 && (
        <svg width={width} height={height} className="block overflow-visible" role="img"
          aria-label={`CVs received per day over the last ${n} days: ${total} in total`}>
          <defs>
            <linearGradient id="col-front" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" style={{ stopColor: shade(12, "white") }} />
              <stop offset="1" style={{ stopColor: shade(12, "black") }} />
            </linearGradient>
          </defs>
          {/* floor */}
          <path
            d={`M${g.L - 10},${g.base} L${width - g.R + 6},${g.base} L${width - g.R + 6 + g.fdx},${g.base + g.fdy} L${g.L - 10 + g.fdx},${g.base + g.fdy} Z`}
            className="fill-sunken"
          />
          {[1, 2, 3].map((k) => (
            <path key={k} d={`M${g.L - 10 + g.fdx * (k / 4)},${g.base + g.fdy * (k / 4)} L${width - g.R + 6 + g.fdx * (k / 4)},${g.base + g.fdy * (k / 4)}`} className="stroke-border" />
          ))}
          {/* value guides on the back plane */}
          {[0, g.top / 2, g.top].map((v) => (
            <g key={v}>
              <path d={`M${g.L - 10 + g.fdx},${g.base + g.fdy - g.h(v)} L${width - g.R + 6 + g.fdx},${g.base + g.fdy - g.h(v)}`}
                className="stroke-border" strokeDasharray={v ? "2 4" : undefined} />
              <text x={g.L - 16 + g.fdx} y={g.base + g.fdy - g.h(v) + 4} textAnchor="end" className="tabular fill-faint text-[0.6875rem]">{v}</text>
            </g>
          ))}
          {prev.map((d, i) => ghost(i, d.count, progress))}
          {current.map((d, i) => prism(i, d.count, Math.min(1, Math.max(0, progress * 1.4 - i * (0.4 / Math.max(1, n))))))}
          {current.map((d, i) => (i % every === 0 || i === n - 1) && (
            <text key={d.key} x={g.x(i) + g.w / 2} y={height - 8} textAnchor="middle"
              className={cn("tabular text-[0.6875rem]", i === n - 1 ? "fill-foreground" : "fill-faint")}>{d.date.getDate()}</text>
          ))}
          <rect x={g.L} y={0} width={Math.max(0, width - g.L - g.R)} height={height} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
        </svg>
      )}
      {hc && hover !== null && (
        <div
          className="anim-fade pointer-events-none absolute z-10 whitespace-nowrap rounded-[10px] bg-panel px-2.5 py-2 text-xs shadow-pop"
          style={{
            left: Math.max(0, Math.min(g.x(hover) + g.w + g.dx + 10, width - 200)),
            top: Math.max(0, g.base - g.h(hc.count) - 44),
          }}
        >
          <p className="text-faint">{hc.date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}</p>
          <p>
            <span className="tabular text-sm font-medium">{hc.count}</span> CV{hc.count === 1 ? "" : "s"}
            {hp && <span className="text-faint"> · {hp.count} the period before</span>}
          </p>
        </div>
      )}
    </div>
  );
}
