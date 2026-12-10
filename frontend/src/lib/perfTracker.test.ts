/* featureos:page-performance@1.2.0 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  apiPattern, browserOf, CAP_MS, deviceOf, type Env, FLUSH_MS, type Load, pageRoute, parseDbHeader, parseServerTiming,
  QUIET_MS, Tracker, TRACK_URL, union, VITALS_MS,
} from "./perfTracker";

describe("patterns", () => {
  it("maps locations to the measured pages", () => {
    expect(pageRoute("/candidates")).toBe("/candidates");
    expect(pageRoute("/candidates/42/")).toBe("/candidates/:id");
    expect(pageRoute("/jobs/7/match")).toBe("/jobs/:id/match");
    expect(pageRoute("/companies/1")).toBeNull(); // the super admin's pages are not measured
    expect(pageRoute("/performance")).toBeNull();
    expect(pageRoute("/candidates/1/extra")).toBeNull();
  });

  it("turns API urls into patterns without ids or values", () => {
    expect(apiPattern("/api/candidates/123?q=jane%40x.com")).toBe("/api/candidates/:id");
    expect(apiPattern("/api/exports/artefacts/0b6a1f0e-3c2d-4b5a-9e8f-7d6c5b4a3f2e/file")).toBe("/api/exports/artefacts/:id/file");
    expect(apiPattern("/api/search/jane doe")).toBe("/api/search/:id");
    expect(apiPattern("/api/jobs/5/match#x")).toBe("/api/jobs/:id/match");
    expect(apiPattern("/api")).toBe("/api");
  });

  it("reads the server's timing headers", () => {
    expect(parseServerTiming('app;dur=40.1, db;dur=12.5;desc="3"')).toEqual({ sv: 40.1, db: 12.5, dbn: 3 });
    expect(parseServerTiming(null)).toEqual({});
    expect(parseServerTiming("app;dur=abc")).toEqual({});
    expect(parseDbHeader("candidates.select~2~10.0~7.0|users.select~1~2.5~2.5")).toEqual([
      ["candidates.select", 2, 10, 7], ["users.select", 1, 2.5, 2.5]]);
    expect(parseDbHeader("drop table~1~1~1|x.select~0~1~1")).toEqual([]);
  });

  it("names the browser and the device", () => {
    const chrome = "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
    expect(browserOf(chrome)).toBe("Chrome");
    expect(browserOf(chrome + " Edg/131.0")).toBe("Edge");
    expect(browserOf("Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15")).toBe("Safari");
    expect(browserOf("Mozilla/5.0 Firefox/133.0")).toBe("Firefox");
    expect(browserOf("curl/8")).toBe("Other");
    expect(deviceOf(1440, false, chrome)).toBe("desktop");
    expect(deviceOf(390, true, "iPhone Mobile")).toBe("mobile");
    expect(deviceOf(1024, true, "iPad")).toBe("tablet");
  });

  it("counts calls running side by side once", () => {
    expect(union([[0, 100], [50, 150], [300, 400]])).toBe(250);
    expect(union([])).toBe(0);
  });
});

describe("the tracker", () => {
  let sent: { loads: Load[]; leaving: boolean }[];
  let hidden = false;
  let t: Tracker;

  const env = (): Env => ({
    now: () => Date.now() - base,
    frame: (fn) => setTimeout(fn, 16),
    send: (loads, leaving) => sent.push({ loads, leaving }),
    hidden: () => hidden,
    device: () => "desktop",
    browser: () => "Chrome",
  });
  let base = 0;
  const advance = (ms: number) => vi.advanceTimersByTime(ms);
  const now = () => Date.now() - base;
  const headers = (h: Record<string, string>) => new Headers(h);

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 11, 9, 9, 0, 0));
    base = Date.now() - 1000;
    sent = [];
    hidden = false;
    t = new Tracker(env());
    t.enable(true);
  });
  afterEach(() => vi.useRealTimers());

  it("times a page until its calls have answered and the page has been drawn", () => {
    t.navigate("/candidates/5", false);
    const a = t.begin("get", "/api/candidates/5")!;
    const b = t.begin("GET", "/api/candidates/5/documents?x=1")!;
    advance(200);
    a(200, now() - 50, headers({ "server-timing": 'app;dur=150, db;dur=60;desc="2"', "x-perf-db": "candidates.select~2~60~40" }), 2048);
    advance(100);
    b(200, now(), null, 0);
    advance(QUIET_MS + 50);
    advance(VITALS_MS);
    advance(FLUSH_MS);
    expect(sent).toHaveLength(1);
    const [load] = sent[0].loads;
    expect(load.route).toBe("/candidates/:id");
    expect(load.kind).toBe("spa");
    expect(load.ms).toBe(316); // 300 ms of calls + one painted frame
    expect(load.wall).toBe(300);
    expect(load.calls[0]).toEqual({ m: "GET", p: "/api/candidates/:id", s: 200, ms: 200, fb: 150, sv: 150, db: 60, dbn: 2,
      q: [["candidates.select", 2, 60, 40]], kb: 2 });
    expect(load.calls[1].p).toBe("/api/candidates/:id/documents");
  });

  it("waits for calls that start while others are answering", () => {
    t.navigate("/jobs", false);
    const a = t.begin("GET", "/api/jobs")!;
    advance(100);
    a(200, 0, null, 0);
    advance(300); // quiet, but not long enough
    const b = t.begin("GET", "/api/jobs/stats")!;
    advance(400);
    b(200, 0, null, 0);
    advance(QUIET_MS + 50);
    t.hide();
    expect(sent[0].loads[0].ms).toBe(816);
    expect(sent[0].leaving).toBe(true);
  });

  it("does not count a page left in the background while it was loading, nor one left before it opened", () => {
    t.navigate("/dashboard", false);
    const a = t.begin("GET", "/api/dashboard")!;
    hidden = true;
    t.hide();
    a(200, 0, null, 0);
    hidden = false;
    t.navigate("/jobs", false);
    t.begin("GET", "/api/jobs");
    t.navigate("/candidates", false); // left before /api/jobs answered
    advance(QUIET_MS + 50);
    t.hide();
    expect(sent.flatMap((s) => s.loads).map((l) => l.route)).toEqual(["/candidates"]);
  });

  it("caps a page that never settles at 20 seconds", () => {
    t.navigate("/processing", false);
    t.begin("GET", "/api/processing/jobs");
    advance(CAP_MS + 10);
    t.hide();
    expect(sent[0].loads[0].ms).toBe(CAP_MS);
    expect(sent[0].loads[0].calls).toEqual([]);
  });

  it("only the document's first page is a full load, with the browser's own figures", () => {
    t.navigate("/dashboard", true);
    t.vital("ttfb", 120);
    t.vital("lcp", 900);
    t.vital("cls", 0.05);
    advance(QUIET_MS + 50);
    t.navigate("/jobs", true); // a later page is in-app even if asked as initial
    t.vital("lcp", 50); // not a full load: ignored
    advance(QUIET_MS + 50);
    t.hide();
    const loads = sent.flatMap((s) => s.loads);
    expect(loads.map((l) => [l.route, l.kind])).toEqual([["/dashboard", "full"], ["/jobs", "spa"]]);
    expect(loads[0].ms).toBe(1000 + 16); // timed from the navigation (0): the page opened 1 s in, then drew
    expect(loads[0]).toMatchObject({ ttfb: 120, lcp: 900, cls: 0.05 });
    expect(loads[1].lcp).toBeUndefined();
  });

  it("ignores its own reports, unmeasured pages and everything when switched off", () => {
    t.navigate("/companies/1", false);
    expect(t.begin("GET", "/api/companies/1")).toBeNull();
    t.navigate("/jobs", false);
    expect(t.begin("POST", TRACK_URL)).toBeNull();
    t.enable(false);
    expect(t.begin("GET", "/api/jobs")).toBeNull();
    t.navigate("/jobs", false);
    advance(QUIET_MS + 50);
    t.hide();
    expect(sent).toEqual([]);
  });

  it("sends in batches of at most 10", () => {
    for (let i = 0; i < 12; i++) {
      t.navigate(i % 2 ? "/jobs" : "/candidates", false);
      advance(QUIET_MS + 50);
    }
    t.hide();
    expect(sent.map((s) => s.loads.length)).toEqual([10, 2]);
  });
});
