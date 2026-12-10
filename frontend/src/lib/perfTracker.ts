/* featureos:page-performance@1.2.0 */
/**
 * Page performance: how long each page takes to open for the person using it, reported to the server in small
 * batches for the super admin's console.
 *
 * A page "has opened" when every API call it started has answered, nothing new has started for half a second, and
 * the browser has drawn the result (capped at 20 seconds). The first page after a reload is a "full" load, timed
 * from the navigation itself, with the browser's own figures (TTFB, FCP, LCP); every later page is an in-app ("spa")
 * load, timed from the route change.
 *
 * What is sent: the page's route pattern (/candidates/:id, never an id), the times, each API call's method, path
 * pattern, status, size and the server's own timing headers, the device class and browser family. Never a query
 * string, a value, a name or an id. Nothing at all is measured for the super admin or in a read-only company view,
 * and a page left in the background while loading is not counted (its time would be the tab's, not the page's).
 * Sending never gets in the way: one request per batch, after the page has drawn, failures ignored.
 */

export const TRACK_URL = "/api/page-performance/track";
export const QUIET_MS = 500;
export const CAP_MS = 20_000;
export const VITALS_MS = 12_000; // keep listening for LCP / layout shifts / input this long after a page settles
export const BATCH = 10;
export const FLUSH_MS = 15_000;
export const MAX_CALLS = 40;

/** The app's measured pages: the same list as the server's catalog (backend/app/perf/catalog.py). */
export const PAGES = [
  "/dashboard", "/upload", "/pipeline", "/candidates", "/candidates/:id", "/compare", "/jobs", "/jobs/:id",
  "/jobs/:id/match", "/processing", "/search", "/notifications", "/exports/:id", "/settings",
] as const;

/** A location's page pattern, or null for a page that is not measured. */
export function pageRoute(pathname: string): string | null {
  const parts = pathname.replace(/\/+$/, "").split("/").filter(Boolean);
  for (const page of PAGES) {
    const want = page.split("/").filter(Boolean);
    if (want.length === parts.length && want.every((w, i) => w === ":id" ? parts[i].length > 0 : w === parts[i])) return page;
  }
  return null;
}

const ID = /^(\d+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{24,})$/i;
const SAFE = /^[A-Za-z0-9_.-]{1,60}$/;

/** An API url as a pattern: no query string, ids (and anything that could be a value) folded into ":id". */
export function apiPattern(url: string): string {
  const path = url.split(/[?#]/, 1)[0].replace(/^\/api(?=\/|$)/, "");
  const parts = path.split("/").filter(Boolean).slice(0, 7).map((p) => (ID.test(p) || !SAFE.test(p) ? ":id" : p));
  return "/api" + (parts.length ? "/" + parts.join("/") : "");
}

/** ``app;dur=40.1, db;dur=12.5;desc="3"`` → {app: 40.1, db: 12.5, dbn: 3} */
export function parseServerTiming(header: string | null): { sv?: number; db?: number; dbn?: number } {
  const out: { sv?: number; db?: number; dbn?: number } = {};
  if (!header) return out;
  for (const entry of header.split(",")) {
    const [name, ...params] = entry.trim().split(";");
    const dur = params.map((p) => p.trim()).find((p) => p.startsWith("dur="));
    const desc = params.map((p) => p.trim()).find((p) => p.startsWith("desc="));
    const v = dur ? Number(dur.slice(4)) : NaN;
    if (!Number.isFinite(v) || v < 0) continue;
    if (name === "app") out.sv = v;
    if (name === "db") {
      out.db = v;
      const n = desc ? Number(desc.slice(5).replace(/"/g, "")) : NaN;
      if (Number.isInteger(n) && n >= 0) out.dbn = n;
    }
  }
  return out;
}

const COMMAND = /^[a-z_][a-z0-9_]{0,62}\.(select|insert|update|delete|command)$/;

/** ``candidates.select~2~10.0~7.0|…`` → [["candidates.select", 2, 10, 7], …] (anything else is dropped). */
export function parseDbHeader(header: string | null): [string, number, number, number][] {
  if (!header) return [];
  const out: [string, number, number, number][] = [];
  for (const item of header.split("|").slice(0, 6)) {
    const [label, runs, total, max] = item.split("~");
    const r = Number(runs), t = Number(total), m = Number(max);
    if (COMMAND.test(label ?? "") && Number.isInteger(r) && r > 0 && Number.isFinite(t) && t >= 0 && Number.isFinite(m) && m >= 0) {
      out.push([label, r, t, m]);
    }
  }
  return out;
}

export function browserOf(ua: string): "Chrome" | "Edge" | "Firefox" | "Safari" | "Opera" | "Other" {
  if (/Edg\//.test(ua)) return "Edge";
  if (/OPR\/|Opera/.test(ua)) return "Opera";
  if (/Firefox\//.test(ua)) return "Firefox";
  if (/Chrome\/|CriOS\//.test(ua)) return "Chrome";
  if (/Safari\//.test(ua)) return "Safari";
  return "Other";
}

export function deviceOf(width: number, coarse: boolean, ua: string): "desktop" | "mobile" | "tablet" {
  if (/iPad|Tablet/.test(ua) || (coarse && width >= 768 && width < 1280)) return "tablet";
  if (/Mobi|Android|iPhone/.test(ua) || (coarse && width < 768)) return "mobile";
  return "desktop";
}

export type Call = {
  m: string; p: string; s: number; ms: number; fb?: number; sv?: number; db?: number; dbn?: number; kb?: number;
  q?: [string, number, number, number][];
};

export type Load = {
  route: string; kind: "full" | "spa"; ms: number; ttfb?: number; fcp?: number; lcp?: number; cls?: number; inp?: number;
  wall: number; device: "desktop" | "mobile" | "tablet"; browser: string; calls: Call[];
};

type View = {
  route: string;
  kind: "full" | "spa";
  start: number;
  pending: number;
  calls: Call[];
  spans: [number, number][];
  settledAt: number | null;
  lastEnd: number;
  drawnAt: number | null;
  quiet: ReturnType<typeof setTimeout> | null;
  cap: ReturnType<typeof setTimeout> | null;
  done: boolean;
  hiddenWhileLoading: boolean;
  lcp?: number;
  cls: number;
  inp?: number;
  ttfb?: number;
  fcp?: number;
};

export type Env = {
  now: () => number;
  frame: (fn: () => void) => void;
  send: (loads: Load[], leaving: boolean) => void;
  hidden: () => boolean;
  device: () => Load["device"];
  browser: () => string;
};

/** The wall time covered by a set of [start, end] spans (calls running side by side count once). */
export function union(spans: [number, number][]): number {
  const sorted = [...spans].sort((a, b) => a[0] - b[0]);
  let total = 0, curStart = -Infinity, curEnd = -Infinity;
  for (const [s, e] of sorted) {
    if (s > curEnd) {
      if (curEnd > curStart) total += curEnd - curStart;
      curStart = s;
      curEnd = e;
    } else curEnd = Math.max(curEnd, e);
  }
  if (curEnd > curStart) total += curEnd - curStart;
  return total;
}

export class Tracker {
  private env: Env;
  private on = false;
  private view: View | null = null;
  private fullUsed = false;
  private queue: Load[] = [];
  private flushTimer: ReturnType<typeof setTimeout> | null = null;
  private vitalsTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(env: Env) {
    this.env = env;
  }

  /** On for a signed-in company member; off for the super admin, in a company view, and when signed out. */
  enable(on: boolean) {
    if (on === this.on) return;
    this.on = on;
    if (!on) {
      this.drop();
      this.queue = [];
    }
  }

  get enabled() {
    return this.on;
  }

  /** A route change: the previous page is closed and a new one starts. ``initial`` is the page the document itself
   * was loaded at (the router's first location): only that one is a "full" load, timed from the navigation. */
  navigate(pathname: string, initial: boolean, at?: number) {
    if (!this.on) return;
    const route = pageRoute(pathname);
    if (this.view && this.view.route === route && !this.view.done && route !== null) return;
    this.close();
    const kind = initial && !this.fullUsed ? "full" : "spa";
    this.fullUsed = true;
    if (route === null) return;
    this.view = {
      route, kind, start: kind === "full" ? 0 : at ?? this.env.now(), pending: 0, calls: [], spans: [], settledAt: null,
      lastEnd: kind === "full" ? 0 : at ?? this.env.now(), drawnAt: null, quiet: null, cap: null, done: false,
      hiddenWhileLoading: this.env.hidden(), cls: 0,
    };
    const v = this.view;
    v.cap = setTimeout(() => this.settle(v, true), Math.max(0, CAP_MS - (this.env.now() - v.start)));
    this.idle(v);
  }

  /** An API call starts. Returns the function to call when it ends (or null when it is not counted). */
  begin(method: string, url: string): ((status: number, fb: number, headers: Headers | null, bytes: number) => void) | null {
    const v = this.view;
    if (!this.on || !v || v.settledAt !== null || url.startsWith(TRACK_URL)) return null;
    if (v.calls.length + v.pending >= MAX_CALLS) return null;
    const t0 = this.env.now();
    v.pending += 1;
    if (v.quiet) clearTimeout(v.quiet);
    v.quiet = null;
    let ended = false;
    return (status, fbAt, headers, bytes) => {
      if (ended) return;
      ended = true;
      if (this.view !== v || v.settledAt !== null) return;
      const t1 = this.env.now();
      const call: Call = { m: method.toUpperCase(), p: apiPattern(url), s: status, ms: round(t1 - t0) };
      if (fbAt > 0) call.fb = round(Math.min(fbAt, t1) - t0);
      if (headers) {
        Object.assign(call, parseServerTiming(headers.get("server-timing")));
        const q = parseDbHeader(headers.get("x-perf-db"));
        if (q.length) call.q = q;
      }
      if (bytes > 0) call.kb = Math.round((bytes / 1024) * 10) / 10;
      v.calls.push(call);
      v.spans.push([t0, t1]);
      v.pending -= 1;
      v.lastEnd = Math.max(v.lastEnd, t1);
      this.idle(v);
    };
  }

  /** The page went to the background: a page still loading is not counted; whatever is ready is sent now. */
  hide() {
    if (this.view && this.view.settledAt === null) this.view.hiddenWhileLoading = true;
    this.close();
    this.flush(true);
  }

  /** Browser figures for the current page, from the PerformanceObserver hooks below. */
  vital(name: "lcp" | "cls" | "inp" | "ttfb" | "fcp", value: number) {
    const v = this.view;
    if (!this.on || !v || v.done || !Number.isFinite(value) || value < 0) return;
    if (name === "cls") v.cls += value;
    else if (name === "inp") v.inp = Math.max(v.inp ?? 0, value);
    else if (v.kind === "full") v[name] = value;
  }

  private idle(v: View) {
    if (v.pending > 0 || v.settledAt !== null) return;
    v.drawnAt = null;
    this.env.frame(() => {
      if (v.pending === 0 && v.settledAt === null) v.drawnAt = this.env.now();
    });
    v.quiet = setTimeout(() => this.settle(v, false), QUIET_MS);
  }

  private settle(v: View, capped: boolean) {
    if (v.settledAt !== null || this.view !== v) return;
    if (v.quiet) clearTimeout(v.quiet);
    if (v.cap) clearTimeout(v.cap);
    v.quiet = v.cap = null;
    v.settledAt = capped ? v.start + CAP_MS : Math.max(v.lastEnd, v.drawnAt ?? v.lastEnd);
    if (this.env.hidden()) v.hiddenWhileLoading = true;
    if (this.vitalsTimer) clearTimeout(this.vitalsTimer);
    this.vitalsTimer = setTimeout(() => this.close(), VITALS_MS);
  }

  /** Close the current page: recorded if it had settled in view, dropped otherwise. */
  private close() {
    const v = this.view;
    if (this.vitalsTimer) clearTimeout(this.vitalsTimer);
    this.vitalsTimer = null;
    if (!v || v.done) return;
    v.done = true;
    if (v.quiet) clearTimeout(v.quiet);
    if (v.cap) clearTimeout(v.cap);
    this.view = null;
    if (v.settledAt === null || v.hiddenWhileLoading) return;
    const ms = clampMs(v.settledAt - v.start);
    const load: Load = {
      route: v.route, kind: v.kind, ms, wall: Math.min(ms, clampMs(union(v.spans))), device: this.env.device(),
      browser: this.env.browser(), calls: v.calls.slice(0, MAX_CALLS),
    };
    if (v.kind === "full") {
      if (v.ttfb !== undefined) load.ttfb = clampMs(v.ttfb);
      if (v.fcp !== undefined) load.fcp = clampMs(v.fcp);
      if (v.lcp !== undefined) load.lcp = clampMs(v.lcp);
    }
    if (v.cls > 0) load.cls = Math.min(100, Math.round(v.cls * 1000) / 1000);
    if (v.inp !== undefined) load.inp = clampMs(v.inp);
    this.queue.push(load);
    if (this.queue.length >= BATCH) this.flush(false);
    else if (!this.flushTimer) this.flushTimer = setTimeout(() => this.flush(false), FLUSH_MS);
  }

  private drop() {
    const v = this.view;
    if (v) {
      if (v.quiet) clearTimeout(v.quiet);
      if (v.cap) clearTimeout(v.cap);
      v.done = true;
    }
    this.view = null;
    if (this.vitalsTimer) clearTimeout(this.vitalsTimer);
    this.vitalsTimer = null;
  }

  flush(leaving: boolean) {
    if (this.flushTimer) clearTimeout(this.flushTimer);
    this.flushTimer = null;
    while (this.queue.length) {
      const batch = this.queue.splice(0, BATCH);
      if (this.on) this.env.send(batch, leaving);
    }
  }
}

function round(n: number) {
  return Math.max(0, Math.round(n * 10) / 10);
}

function clampMs(n: number) {
  return Math.min(120_000, Math.max(0, Math.round(n)));
}

/* ------------------------------------------------------------------ the browser's tracker */
function browserEnv(): Env {
  return {
    now: () => performance.now(),
    frame: (fn) => requestAnimationFrame(() => setTimeout(fn, 0)), // after the frame has been painted
    hidden: () => document.visibilityState === "hidden",
    device: () => deviceOf(window.innerWidth, window.matchMedia?.("(pointer: coarse)").matches ?? false, navigator.userAgent),
    browser: () => browserOf(navigator.userAgent),
    send: (loads, leaving) => {
      try {
        void fetch(TRACK_URL, {
          method: "POST", credentials: "same-origin", keepalive: leaving,
          headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" },
          body: JSON.stringify({ loads }),
        }).catch(() => undefined);
      } catch {
        /* never in the way of the page */
      }
    },
  };
}

export const tracker = new Tracker(typeof window === "undefined" ? ({} as Env) : browserEnv());

let observing = false;

/** Start listening to the browser's own figures (once). */
export function observeVitals() {
  if (observing || typeof window === "undefined" || typeof PerformanceObserver === "undefined") return;
  observing = true;
  const nav = performance.getEntriesByType?.("navigation")[0] as PerformanceNavigationTiming | undefined;
  if (nav && nav.responseStart > 0) tracker.vital("ttfb", nav.responseStart);
  const watch = (type: string, fn: (e: PerformanceEntry) => void, extra: Record<string, unknown> = {}) => {
    try {
      new PerformanceObserver((list) => list.getEntries().forEach(fn)).observe({ type, buffered: true, ...extra } as PerformanceObserverInit);
    } catch {
      /* the browser does not offer this measure */
    }
  };
  watch("paint", (e) => e.name === "first-contentful-paint" && tracker.vital("fcp", e.startTime));
  watch("largest-contentful-paint", (e) => tracker.vital("lcp", e.startTime));
  watch("layout-shift", (e) => {
    const s = e as PerformanceEntry & { value?: number; hadRecentInput?: boolean };
    if (!s.hadRecentInput && typeof s.value === "number") tracker.vital("cls", s.value);
  });
  watch("event", (e) => {
    const ev = e as PerformanceEntry & { interactionId?: number };
    if (ev.interactionId) tracker.vital("inp", e.duration);
  }, { durationThreshold: 40 });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") tracker.hide();
  });
  window.addEventListener("pagehide", () => tracker.hide());
}
