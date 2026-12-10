/* featureos:page-performance@1.2.0 */
/** Page performance: the pieces every tab uses (status, charts, sortable headers, tiles). */
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, ChevronsUpDown, Info } from "lucide-react";
import { cn } from "@/lib/utils";
import { fmtMs, STATUS_LABEL, type Chart, type Level, type Status } from "@/lib/perf";

/* ------------------------------------------------------------------ status */
export const STATUS_TEXT: Record<Status, string> = {
  healthy: "text-success", warning: "text-warning", slow: "text-slow", critical: "text-destructive", none: "text-faint",
};
const STATUS_PILL: Record<Status, string> = {
  healthy: "bg-success-soft text-success", warning: "bg-warning-soft text-warning", slow: "bg-slow-soft text-slow",
  critical: "bg-destructive-soft text-destructive", none: "bg-muted text-muted-foreground",
};
const STATUS_DOT: Record<Status, string> = {
  healthy: "bg-success", warning: "bg-warning", slow: "bg-slow", critical: "bg-destructive", none: "bg-faint",
};

export function StatusDot({ status, className }: { status: Status; className?: string }) {
  return <span aria-hidden className={cn("inline-block h-1.5 w-1.5 shrink-0 rounded-full", STATUS_DOT[status], className)} />;
}

export function StatusBadge({ status, label, className }: { status: Status; label?: string; className?: string }) {
  return (
    <span className={cn("inline-flex h-5.5 items-center gap-1.5 whitespace-nowrap rounded-md px-1.5 text-xs font-medium leading-none", STATUS_PILL[status], className)}>
      <StatusDot status={status} />
      {label ?? STATUS_LABEL[status]}
    </span>
  );
}

/** A count chip that also filters: "Critical 2". */
export function Chip({ active, onClick, status, children, count, title }: {
  active?: boolean; onClick?: () => void; status?: Status; children: ReactNode; count?: number; title?: string;
}) {
  return (
    <button type="button" onClick={onClick} aria-pressed={active} title={title}
      className={cn("inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 text-[0.8125rem] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        active ? "bg-panel text-foreground shadow-raise dark:bg-muted" : "text-muted-foreground hover:bg-hover hover:text-foreground")}>
      {status && <StatusDot status={status} />}
      {children}
      {count !== undefined && <span className="tabular text-faint">{count.toLocaleString()}</span>}
    </button>
  );
}

/* ------------------------------------------------------------------ a definition on hover and focus */
export function Hint({ text, children, className }: { text: string; children?: ReactNode; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1", className)} title={text}>
      {children}
      <Info aria-label={text} className="h-3.5 w-3.5 shrink-0 text-faint" />
    </span>
  );
}

/* ------------------------------------------------------------------ sortable column header */
export type Sort = { key: string; dir: "asc" | "desc" };

export function SortTh({ label, sub, k, sort, onSort, title, className, align = "left", defaultDir = "desc" }: {
  label: ReactNode; sub?: string; k?: string; sort?: Sort; onSort?: (s: Sort) => void; title?: string; className?: string;
  align?: "left" | "right"; defaultDir?: "asc" | "desc";
}) {
  const active = !!k && sort?.key === k;
  const content = (
    <span className={cn("inline-flex flex-col gap-0.5", align === "right" && "items-end")}>
      <span className="inline-flex items-center gap-1">
        {label}
        {k && onSort && (active ? (sort!.dir === "asc" ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />) : <ChevronsUpDown className="h-3 w-3 opacity-50" />)}
      </span>
      {sub && <span className="text-[0.6875rem] leading-3 text-faint/80">{sub}</span>}
    </span>
  );
  return (
    <th scope="col" title={title} aria-sort={active ? (sort!.dir === "asc" ? "ascending" : "descending") : undefined}
      className={cn("h-11 whitespace-nowrap border-b border-border px-3 text-[0.78125rem] font-normal text-faint first:pl-5 last:pr-5", align === "right" ? "text-right" : "text-left", className)}>
      {k && onSort ? (
        <button type="button" className={cn("rounded hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", active && "text-foreground")}
          onClick={() => onSort({ key: k, dir: active ? (sort!.dir === "asc" ? "desc" : "asc") : defaultDir })}>
          {content}
        </button>
      ) : content}
    </th>
  );
}

export function Cell({ children, className, right, colSpan }: { children?: ReactNode; className?: string; right?: boolean; colSpan?: number }) {
  return <td colSpan={colSpan} className={cn("border-b border-border px-3 py-2.5 align-middle first:pl-5 last:pr-5", right && "text-right tabular", className)}>{children}</td>;
}

/* ------------------------------------------------------------------ a figure with what it means and its change */
export function Delta({ now, prev, lowerIsBetter = true, label, format = fmtMs }: {
  now: number | null | undefined; prev: number | null | undefined; lowerIsBetter?: boolean; label: string; format?: (n: number) => string;
}) {
  if (now === null || now === undefined) return <span className="text-faint">No opens in this period</span>;
  if (prev === null || prev === undefined || prev === 0) return <span className="text-faint">Nothing to compare with in {label}</span>;
  const change = ((now - prev) / prev) * 100;
  if (Math.abs(change) < 0.5) return <span className="text-faint">Same as {label}</span>;
  const better = lowerIsBetter ? change < 0 : change > 0;
  return (
    <span className={better ? "text-success" : "text-destructive"} title={`${format(prev)} in ${label}`}>
      {change > 0 ? "+" : "−"}{Math.abs(Math.round(change))}% <span className="text-faint">vs {label}</span>
    </span>
  );
}

export function Tile({ label, value, meaning, foot, status, className }: {
  label: ReactNode; value: ReactNode; meaning?: ReactNode; foot?: ReactNode; status?: Status; className?: string;
}) {
  return (
    <div className={cn("flex min-w-0 flex-col rounded-[14px] bg-card px-4.5 py-4 shadow-card", className)}>
      <p className="flex items-center gap-1.5 text-[0.8125rem] leading-[1.125rem] text-muted-foreground">
        {status && <StatusDot status={status} />}{label}
      </p>
      <p className={cn("mt-3 text-[1.625rem] font-medium leading-8 tracking-[-0.02em] tabular", status && status !== "healthy" && STATUS_TEXT[status])}>{value}</p>
      {meaning && <p className="mt-1 text-[0.78125rem] leading-[1.125rem] text-faint">{meaning}</p>}
      {foot && <p className="mt-auto pt-2 text-[0.78125rem] leading-[1.125rem]">{foot}</p>}
    </div>
  );
}

/* ------------------------------------------------------------------ small trend line */
export function Sparkline({ points, warning, className, label }: { points: number[]; warning?: number; className?: string; label: string }) {
  if (points.length < 2) return null;
  const w = 88, h = 24, pad = 2;
  const max = Math.max(...points, warning ?? 0) || 1;
  const x = (i: number) => pad + (i / (points.length - 1)) * (w - pad * 2);
  const y = (v: number) => h - pad - (v / max) * (h - pad * 2);
  const d = points.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const over = warning !== undefined && points[points.length - 1] > warning;
  return (
    <svg viewBox={`0 0 ${w} ${h}`} width={w} height={h} role="img" aria-label={label} className={cn("overflow-visible", className)}>
      {warning !== undefined && warning < max && (
        <line x1={0} x2={w} y1={y(warning)} y2={y(warning)} stroke="var(--warning)" strokeDasharray="2 2" strokeWidth={1} opacity={0.6} />
      )}
      <path d={d} fill="none" stroke={over ? "var(--destructive)" : "var(--primary)"} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={x(points.length - 1)} cy={y(points[points.length - 1])} r={2} fill={over ? "var(--destructive)" : "var(--primary)"} />
    </svg>
  );
}

/* ------------------------------------------------------------------ the load time chart */
function bucketLabel(at: string, bucket: "hour" | "day") {
  // The server sends local wall-clock buckets in the chosen time zone, without an offset
  const [d, t = "00:00"] = at.split("T");
  const [, m, day] = d.split("-");
  const month = new Date(2000, Number(m) - 1, 1).toLocaleString(undefined, { month: "short" });
  return bucket === "hour" ? t.slice(0, 5) : `${Number(day)} ${month}`;
}

export function LoadChart({ chart, bucket, tz, height = 220 }: { chart: Chart; bucket: "hour" | "day"; tz: string; height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  const [hover, setHover] = useState<number | null>(null);
  const titleId = useId();
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(280, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const pts = chart.points;
  const warnMs = chart.limits.warning * 1000, critMs = chart.limits.critical * 1000;
  const geo = useMemo(() => {
    const left = 52, right = 12, top = 12, bottom = 26;
    const plotW = width - left - right, plotH = height - top - bottom;
    const maxMs = Math.max(critMs * 1.1, ...pts.map((p) => p.p95), 1);
    const maxLoads = Math.max(1, ...pts.map((p) => p.loads));
    const n = Math.max(1, pts.length);
    const step = plotW / n;
    const x = (i: number) => left + step * i + step / 2;
    const y = (ms: number) => top + plotH - (ms / maxMs) * plotH;
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * maxMs);
    return { left, right, top, bottom, plotW, plotH, maxLoads, step, x, y, ticks, maxMs };
  }, [width, height, pts, critMs]);
  if (!pts.length) {
    return <div className="grid h-40 place-items-center rounded-xl bg-sunken text-[0.8125rem] text-faint">No opens in this period</div>;
  }
  const line = (key: "p95" | "avg") => pts.map((p, i) => `${i ? "L" : "M"}${geo.x(i).toFixed(1)},${geo.y(p[key]).toFixed(1)}`).join("");
  const labelEvery = Math.max(1, Math.ceil(pts.length / Math.max(2, Math.floor(geo.plotW / 64))));
  const restartX = (iso: string) => {
    // Restarts are instants (UTC); find the bucket they fall in by local wall-clock comparison in the chosen zone
    const local = new Date(iso).toLocaleString("sv-SE", { timeZone: tz }).replace(" ", "T");
    let idx = -1;
    pts.forEach((p, i) => { if (p.at.slice(0, bucket === "hour" ? 13 : 10) <= local.slice(0, bucket === "hour" ? 13 : 10)) idx = i; });
    return idx >= 0 && pts[idx].at.slice(0, bucket === "hour" ? 13 : 10) === local.slice(0, bucket === "hour" ? 13 : 10) ? geo.x(idx) : null;
  };
  const h = hover !== null ? pts[hover] : null;
  return (
    <div ref={ref} className="relative">
      <svg width={width} height={height} role="img" aria-labelledby={titleId} className="block max-w-full"
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          const i = Math.floor((e.clientX - r.left - geo.left) / geo.step);
          setHover(i >= 0 && i < pts.length ? i : null);
        }}>
        <title id={titleId}>Slowest 5 of 100 opens (P95) and the average open, per {bucket}, with the page load limits</title>
        {geo.ticks.map((t) => (
          <g key={t}>
            <line x1={geo.left} x2={width - geo.right} y1={geo.y(t)} y2={geo.y(t)} stroke="var(--border)" />
            <text x={geo.left - 8} y={geo.y(t) + 3.5} textAnchor="end" fontSize={10.5} fill="var(--faint)" className="tabular">{fmtMs(t)}</text>
          </g>
        ))}
        {pts.map((p, i) => {
          const bh = (p.loads / geo.maxLoads) * geo.plotH * 0.28;
          return <rect key={p.at} x={geo.x(i) - Math.min(10, geo.step * 0.3)} width={Math.min(20, geo.step * 0.6)} y={geo.top + geo.plotH - bh} height={bh}
            rx={2} fill="var(--chart-bar)" opacity={hover === i ? 1 : 0.7} />;
        })}
        {[{ ms: warnMs, color: "var(--warning)", label: "Warning" }, { ms: critMs, color: "var(--destructive)", label: "Critical" }].map((l) => l.ms < geo.maxMs && (
          <g key={l.label}>
            <line x1={geo.left} x2={width - geo.right} y1={geo.y(l.ms)} y2={geo.y(l.ms)} stroke={l.color} strokeDasharray="4 4" opacity={0.75} />
            <text x={width - geo.right} y={geo.y(l.ms) - 4} textAnchor="end" fontSize={10} fill={l.color}>{l.label} {fmtMs(l.ms)}</text>
          </g>
        ))}
        {chart.restarts.map((r) => {
          const rx = restartX(r);
          return rx === null ? null : (
            <g key={r}>
              <line x1={rx} x2={rx} y1={geo.top} y2={geo.top + geo.plotH} stroke="var(--faint)" strokeDasharray="1 3" />
              <text x={rx + 3} y={geo.top + 9} fontSize={9.5} fill="var(--faint)">restart</text>
            </g>
          );
        })}
        <path d={line("avg")} fill="none" stroke="var(--faint)" strokeWidth={1.5} strokeDasharray="3 3" />
        <path d={line("p95")} fill="none" stroke="var(--primary)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        {pts.length === 1 && <circle cx={geo.x(0)} cy={geo.y(pts[0].p95)} r={3.5} fill="var(--primary)" />}
        {hover !== null && <line x1={geo.x(hover)} x2={geo.x(hover)} y1={geo.top} y2={geo.top + geo.plotH} stroke="var(--input)" />}
        {pts.map((p, i) => i % labelEvery === 0 && (
          <text key={p.at} x={geo.x(i)} y={height - 8} textAnchor="middle" fontSize={10.5} fill="var(--faint)" className="tabular">{bucketLabel(p.at, bucket)}</text>
        ))}
      </svg>
      {h && (
        <div className="pointer-events-none absolute top-2 z-10 rounded-lg bg-[var(--tooltip-bg)] px-2.5 py-1.5 text-xs text-[var(--tooltip-fg)] shadow-pop"
          style={{ left: Math.min(Math.max(geo.x(hover!) - 70, 0), width - 150) }}>
          <p className="font-medium">{bucketLabel(h.at, bucket)}{bucket === "day" ? "" : ` · ${h.at.slice(0, 10)}`}</p>
          <p className="tabular">P95 {fmtMs(h.p95)} · average {fmtMs(h.avg)}</p>
          <p className="tabular opacity-80">{h.loads.toLocaleString()} page {h.loads === 1 ? "load" : "loads"}</p>
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.75rem] text-faint">
        <span className="inline-flex items-center gap-1.5"><span className="h-0.5 w-4 rounded bg-primary" />Slowest 5 of 100 (P95)</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-0 w-4 border-t-[1.5px] border-dashed border-faint" />Average</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-[var(--chart-bar)]" />Page loads</span>
        <span className="ml-auto">Per {bucket} · times in {tz}</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ a share bar */
export function SplitBar({ parts, className }: { parts: { key: string; value: number; color: string; label: string }[]; className?: string }) {
  const total = parts.reduce((n, p) => n + Math.max(0, p.value), 0);
  if (!total) return <div className={cn("h-1.5 rounded-full bg-muted", className)} />;
  return (
    <div className={cn("flex h-1.5 overflow-hidden rounded-full bg-muted", className)} role="img"
      aria-label={parts.map((p) => `${p.label} ${Math.round((p.value / total) * 100)}%`).join(", ")}>
      {parts.map((p) => p.value > 0 && <span key={p.key} style={{ width: `${(p.value / total) * 100}%`, background: p.color }} />)}
    </div>
  );
}

export const PART_COLOR = { db: "var(--primary)", api: "var(--primary-mid)", network: "var(--warning)", render: "var(--chart-bar)" } as const;
export const PART_LABEL = { db: "Database queries", api: "API processing", network: "Network", render: "Frontend render" } as const;

/** "Healthy" on a row is a quiet word; problems carry the colour. */
export function levelTone(level: Level): string {
  return level === "healthy" ? "text-muted-foreground" : STATUS_TEXT[level];
}

/** A plain section with a title line. */
export function Section({ title, description, action, children, className, id }: {
  title: ReactNode; description?: ReactNode; action?: ReactNode; children: ReactNode; className?: string; id?: string;
}) {
  return (
    <section id={id} className={cn("scroll-mt-24 rounded-[14px] bg-card shadow-card", className)}>
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-5 pb-3 pt-4">
        <div className="min-w-0 flex-[1_1_14rem]">
          <h3 className="text-sm font-medium leading-5">{title}</h3>
          {description && <p className="mt-0.5 text-[0.78125rem] leading-[1.125rem] text-faint">{description}</p>}
        </div>
        {action && <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div>}
      </div>
      {children}
    </section>
  );
}
