/* featureos:page-performance@1.2.0 */
import { describe, expect, it } from "vitest";
import {
  addEmails, ago, emailOk, fmtLimit, fmtMs, fmtPct, levelOf, limitMs, METRICS, needsWork, receivers, resolveOf, ruleProblem,
  readAs, scopeQuery, splitEmails, thresholdProblem, type Metric, type Thresholds,
} from "./perf";

const TH: Thresholds = {
  pageLoad: { warning: 2, slow: 3, critical: 4 }, ttfb: { warning: 0.8, slow: 1.2, critical: 1.5 }, lcp: { warning: 2.5, slow: 3.2, critical: 4 },
  api: { warning: 1, slow: 2, critical: 3 }, db: { warning: 0.5, slow: 1, critical: 2 }, errorRate: { warning: 2, slow: 3.5, critical: 5 },
  degradation: { warning: 50, slow: 100, critical: 150 },
};
const form = () => Object.fromEntries(METRICS.map((m) => [m, { warning: String(TH[m].warning), slow: String(TH[m].slow), critical: String(TH[m].critical) }])) as unknown as Record<Metric, Record<string, string>>;

describe("figures", () => {
  it("formats times like the server", () => {
    expect(fmtMs(406)).toBe("406 ms");
    expect(fmtMs(1940)).toBe("1.9 s");
    expect(fmtMs(137_000)).toBe("2 min 17 s");
    expect(fmtMs(3_900_000)).toBe("1 h 05 min");
    expect(fmtMs(null)).toBe("—");
    expect(fmtPct(2.5)).toBe("2.5 %");
    expect(fmtLimit(0.8)).toBe("800 ms");
    expect(fmtLimit(2)).toBe("2 s");
  });

  it("compares milliseconds with limits typed in seconds (a healthy page stays healthy)", () => {
    expect(limitMs(TH, "pageLoad", "warning")).toBe(2000);
    expect(limitMs(TH, "errorRate", "warning")).toBe(2);
    expect(levelOf(406, TH, "pageLoad")).toBe("healthy");
    expect(levelOf(2000, TH, "pageLoad")).toBe("healthy");
    expect(levelOf(2001, TH, "pageLoad")).toBe("warning");
    expect(levelOf(4500, TH, "pageLoad")).toBe("critical");
    expect(levelOf(2.5, TH, "errorRate")).toBe("warning");
  });

  it("says how long ago", () => {
    const now = Date.parse("2026-12-09T12:00:00Z");
    expect(ago("2026-12-09T11:59:50Z", now)).toBe("just now");
    expect(ago("2026-12-09T11:40:00Z", now)).toBe("20 min ago");
    expect(ago("2026-12-09T09:00:00Z", now)).toBe("3 h ago");
    expect(ago(null, now)).toBe("never");
  });
});

describe("how to resolve", () => {
  it("stands in when the server did not work it out, without counting it as a problem", () => {
    const r = resolveOf({ loads: 3 });
    expect(r?.text).toBe("Not worked out on this server");
    expect(needsWork(r)).toBe(false);
    expect(resolveOf({ loads: 0 })).toBeNull();
    expect(needsWork(resolveOf({ loads: 3, resolve: { kind: "db", text: "x", why: "", link: "db", problem: null, action: null } }))).toBe(true);
    expect(needsWork(resolveOf({ loads: 3, resolve: { kind: "ok", text: "x", why: "", link: null, problem: null, action: null } }))).toBe(false);
  });
});

describe("validation", () => {
  it("checks thresholds", () => {
    expect(thresholdProblem(form())).toBeNull();
    const f = form();
    f.pageLoad.warning = "5";
    expect(thresholdProblem(f)).toBe("Page load time: Warning ≤ Slow ≤ Critical.");
    for (const bad of ["", "0", "-1", "abc", "123456789", "1e3"]) {
      const g = form();
      g.ttfb.slow = bad;
      expect(thresholdProblem(g)).toMatch(/Time to first byte/);
    }
  });

  it("checks rules", () => {
    const ok = { windowMinutes: "5", consecutiveMinutes: "5", warningMinutes: "10", minLoads: "5", resolveMinutes: "15", cooldownMinutes: "30", escalationMinutes: "60" };
    expect(ruleProblem(ok)).toBeNull();
    for (const bad of ["0", "1.5", "", "abc", "123456"]) expect(ruleProblem({ ...ok, cooldownMinutes: bad })).toBe("Notification cooldown must be a whole number of at least 1.");
  });

  it("reads limits in plain words", () => {
    expect(readAs("pageLoad", "2")).toBe("over 2 seconds");
    expect(readAs("ttfb", "0.8")).toBe("over 0.8 s = 800 ms");
    expect(readAs("errorRate", "5")).toBe("over 5 of 100 opens");
    expect(readAs("degradation", "50")).toBe("1.5× as slow as usual");
    expect(readAs("pageLoad", "x")).toBe("—");
  });
});

describe("recipients", () => {
  it("splits pasted lists and drops duplicates", () => {
    expect(splitEmails("a@x.com, b@x.com;c@x.com\n<d@x.com>  ")).toEqual(["a@x.com", "b@x.com", "c@x.com", "d@x.com"]);
    expect(addEmails(["a@x.com"], ["A@X.com", "b@x.com", "b@x.com"])).toEqual(["a@x.com", "b@x.com"]);
    expect(emailOk("ops@example.com")).toBe(true);
    expect(emailOk("nope")).toBe(false);
    expect(emailOk("a@b.c")).toBe(false);
  });

  it("works out who receives each kind like the server", () => {
    const r = { adminRecipients: ["ops@x.com"], copyAdmins: "critical" as const, copySuperAdmins: true };
    expect(receivers(r, ["sa@x.com"], "warning")).toEqual(["sa@x.com"]);
    expect(receivers(r, ["sa@x.com"], "critical")).toEqual(["ops@x.com", "sa@x.com"]);
    expect(receivers({ ...r, copyAdmins: "escalation" }, [], "critical")).toEqual([]);
    expect(receivers({ ...r, copyAdmins: "all", copySuperAdmins: false }, ["sa@x.com"], "recovery")).toEqual(["ops@x.com"]);
  });

  it("puts the scope in the query", () => {
    expect(scopeQuery({ organization: "all", period: "7d", compare: "week", tz: "Asia/Kolkata" }, { route: "/jobs", q: "", n: 0 }))
      .toBe("organization=all&period=7d&compare=week&tz=Asia%2FKolkata&route=%2Fjobs&n=0");
  });
});
