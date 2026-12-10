import { Fragment, useEffect, useRef, useState, type CSSProperties, type MouseEvent as ReactMouseEvent, type RefObject } from "react";
import { Link, useNavigate, useNavigationType } from "react-router-dom";
import { ArrowDown, ArrowRight, Briefcase, Check, Lock, Menu, Paperclip, Pause, Play, Search, UserRound, X } from "lucide-react";
import iconUrl from "@/assets/brand/candihub-icon.png";
import logoUrl from "@/assets/brand/candihub-logo-dark.svg";
import { APP_NAME } from "@/components/Brand";
import { LandingField } from "@/components/LandingField";
import { LandingFooter } from "@/components/LandingFooter";
import { LandingSwarm } from "@/components/LandingSwarm";
import { useAuth } from "@/lib/auth";
import { prefersReducedMotion, useCountUp } from "@/lib/motion";
import "@/landing.css";

/*
 * The landing page. The hero is a scene (LandingSwarm.tsx): a pile of CVs is read by a beam and flies into one
 * ranked line. Under it a walkthrough plays on its own: one CV on paper is read, turned into a structured record,
 * split into per-section vectors, flipped over into its score and placed in a ranking. It runs on a clock, not on
 * the scroll position, and the four steps under it show where it is, jump to a step on click and hold while the
 * pointer rests on them. Below it: what surrounds the score (inbox, evidence, search, export, roles) and the
 * fixed scoring model. The model's criteria, weights and rules are not shown anywhere on this page, and must not be
 * written into this file: it is public, and so is the script built from it. Only what the formula guarantees is
 * said (the same for everyone, no AI at scoring time, evidence behind every score). All people and CVs are sample data.
 */

const v = (vars: Record<string, string | number>) => vars as CSSProperties;
const clamp01 = (n: number) => Math.min(1, Math.max(0, n));
const seg = (t: number, from: number, to: number) => clamp01((t - from) / (to - from));
const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

/** The walkthrough's clock, in milliseconds: how long each of the four steps holds the stage. */
const STEP_MS = [6400, 5600, 6200, 7800];
const STEP_AT = STEP_MS.map((_, i) => STEP_MS.slice(0, i).reduce((n, ms) => n + ms, 0));
const TOUR_MS = STEP_MS.reduce((n, ms) => n + ms, 0);
const within = (step: number, from: number, to: number): [number, number] => [STEP_AT[step]! + from, STEP_AT[step]! + to];
/** When each stage of the board plays, on that clock. */
const STAGE = {
  a: within(0, 300, 1300), // the tilted sheet turns to face the reader
  b: within(0, 1300, 4700), // the beam reads it; the structured record fills in
  c: within(1, 200, 2500), // the sheet splits into sections, each becomes a vector
  d1: within(2, 200, 1300), // the sheet flips over
  d2: within(2, 1300, 3700), // the score adds up
  e1: within(3, 200, 1500), // the ranking arrives
  e2: within(3, 1900, 4100), // and sorts itself
};
const stepOf = (t: number) => (t >= STEP_AT[3]! ? 3 : t >= STEP_AT[2]! ? 2 : t >= STEP_AT[1]! ? 1 : 0);
const stepEnd = (step: number) => STEP_AT[step]! + STEP_MS[step]! - 1;
/** The sheet lands before the clock starts; a jump fades the board out, moves the clock and fades it back in. */
const LEAD_IN = 1100;
const CUT_MS = 260;

const STEPS = [
  {
    title: "Each CV is read one time",
    body: "Text is extracted and AI turns it into validated, structured data. Uploads and e-mailed CVs take the same path.",
  },
  {
    title: "Kept section by section",
    body: "Summary, experience, skills and education are embedded separately, so a job is compared with the part that matters.",
  },
  {
    title: "Scored with one fixed formula",
    body: "The same formula for every candidate and every job. No AI calls at scoring time, so the same CV and job always give the same score.",
  },
  {
    title: "Ranked, with the evidence",
    body: "Every candidate is scored against a confirmed job. Each score opens to the CV lines that earned it, and nobody is rejected automatically.",
  },
];

/** The sample candidate's score, and the lines of the CV it rests on (what the score card lists). */
const SCORE = 91;
const EVIDENCE = [
  "40 services moved onto Kubernetes",
  "Platform on-call rotation, two years",
  "Terraform modules used by 30 teams",
  "MSc Computer Science",
  "Certified Kubernetes Administrator",
];
const JOB = "Senior platform engineer";

/** Sample candidates in ranked order. */
const RANKING = [
  { name: "Sara Lindqvist", role: "Staff engineer · 8 yr", score: SCORE, band: "Strong match", from: 2, to: 0 },
  { name: "Aiko Tanaka", role: "ML engineer · 5 yr", score: 88, band: "Strong match", from: 4, to: 1 },
  { name: "Ananya Rao", role: "Backend engineer · 6 yr", score: 86, band: "Strong match", from: 1, to: 2 },
  { name: "Ravi Shankar", role: "DevOps engineer · 6 yr", score: 82, band: "Strong match", from: 3, to: 3 },
  { name: "Daniel Okafor", role: "Platform engineer · 4 yr", score: 74, band: "Good match", from: 0, to: 4 },
];
const initials = (n: string) => n.split(" ").map((p) => p[0]).slice(0, 2).join("");

/** A stable pseudo-random strength per cell, so an embedding strip looks the same on every render. */
const cell = (i: number, seed: number) => {
  const x = Math.sin(i * 12.9898 + seed * 78.233) * 43758.5453;
  return (0.12 + 0.88 * (x - Math.floor(x))).toFixed(2);
};

const MAILS = [
  { subject: "Application: platform engineer", from: "Tomás Ferreira", file: "Ferreira_CV.pdf", verdict: "CV · imported" },
  { subject: "Invoice 2291 for October", from: "Northwind billing", file: "INV-2291.pdf", verdict: "Not a CV · ignored", skip: true },
  { subject: "Applying for the data engineer role", from: "Priya Nair", file: "Priya-Nair.docx", verdict: "CV · imported" },
];
const FORMATS = ["Excel", "CSV", "TSV", "JSON", "NDJSON", "XML", "PDF", "HTML", "Markdown", "SQL", "Parquet", "Zip"];
const LOG = [
  ["10:41", "auth.login", "method: email_code"],
  ["10:42", "job.confirmed", JOB],
  ["10:42", "candidate.viewed", "Sara Lindqvist"],
  ["10:44", "export.prepared", "candidates.xlsx · 128 rows"],
  ["10:44", "export.downloaded", "candidates.xlsx"],
  ["10:47", "candidate.merged", "2 records into 1"],
  ["10:52", "user.created", "role: recruiter"],
];
const PHRASES = ["Read once", "Scored against every open job", "Ranked with evidence", "Nobody rejected automatically"];
/** The closing section's backdrop: columns of blank CV sheets, each drifting at its own pace. */
const DRIFT = [58, 44, 66, 50];

/** Words that rise out of their own line, one after another. */
function Words({ text, from = 0 }: { text: string; from?: number }) {
  return (
    <>
      {text.split(" ").map((w, i) => (
        <Fragment key={i}>
          <span className="lp-w">
            <i style={v({ "--i": from + i })}>{w}</i>
          </span>{" "}
        </Fragment>
      ))}
    </>
  );
}

function useInView(ref: RefObject<HTMLElement | null>) {
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => setInView(!!e?.isIntersecting), { threshold: 0.35 });
    io.observe(el);
    return () => io.disconnect();
  }, [ref]);
  return inView;
}

/**
 * A number that goes up every `ms` while `on`; used as a React key to replay a demo, or as a position. It also goes
 * up the moment `on` turns true, so a demo that comes back on screen starts from its beginning, never half-way.
 */
function useCycle(on: boolean, ms: number) {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!on || prefersReducedMotion()) return;
    setN((x) => x + 1);
    const id = window.setInterval(() => setN((x) => x + 1), ms);
    return () => clearInterval(id);
  }, [on, ms]);
  return n;
}

/** What the pause button and the engine share: the walkthrough is paused, and how far it may still play. */
interface TourState {
  paused: boolean;
  /** While paused, a clicked step still plays to its end; -1 when nothing may play. */
  playTo: number;
}

/**
 * The motion engine. One animation frame loop runs the walkthrough's clock and turns it into CSS variables on the
 * board (--a to --e2) and on the four steps (--p), and eases the pointer position for the board's parallax. It only
 * runs while the hero is on screen, and nothing in it causes a React render.
 */
function useLandingMotion(rootRef: RefObject<HTMLDivElement | null>, tour: RefObject<TourState>) {
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const reduced = prefersReducedMotion();
    const q = <T extends HTMLElement>(s: string) => root.querySelector<T>(s);
    const qa = <T extends HTMLElement>(s: string) => Array.from(root.querySelectorAll<T>(s));
    const hero = q("[data-tour]")!;
    const slot = q("[data-slot]")!;
    const board = q("[data-board]")!;
    const nav = q("[data-nav]")!;
    const scoreEl = q("[data-score]")!;
    const stepsEl = q("[data-steps]")!;
    const steps = qa("[data-step]");
    const stepBtns = qa("[data-step-btn]");

    // The board is drawn at a fixed size and scaled to its slot
    const measure = () => {
      if (!slot.clientWidth || !slot.clientHeight) return;
      const k = Math.min(slot.clientWidth / 440, slot.clientHeight / 540, 1.3);
      board.style.setProperty("--k", k.toFixed(3));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(slot);

    const onScroll = () => nav.toggleAttribute("data-solid", window.scrollY > 16);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });

    // Pointer: the board's layers shift a little with the cursor, buttons lean towards it, cards light up under it
    let tx = 0;
    let ty = 0;
    let mx = 0;
    let my = 0;
    const onMove = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      tx = (e.clientX / window.innerWidth - 0.5) * 2;
      ty = (e.clientY / window.innerHeight - 0.5) * 2;
      const target = e.target as HTMLElement | null;
      const btn = target?.closest<HTMLElement>("[data-magnetic]");
      if (btn && !reduced) {
        const r = btn.getBoundingClientRect();
        btn.style.setProperty("--tx", `${(((e.clientX - r.left) / r.width - 0.5) * 10).toFixed(1)}px`);
        btn.style.setProperty("--ty", `${(((e.clientY - r.top) / r.height - 0.5) * 8).toFixed(1)}px`);
      }
      const card = target?.closest<HTMLElement>(".lp-card");
      if (card) {
        const r = card.getBoundingClientRect();
        card.style.setProperty("--sx", `${e.clientX - r.left}px`);
        card.style.setProperty("--sy", `${e.clientY - r.top}px`);
      }
    };
    const onOut = (e: PointerEvent) => {
      const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-magnetic]");
      if (btn && !btn.contains(e.relatedTarget as Node | null)) {
        btn.style.setProperty("--tx", "0px");
        btn.style.setProperty("--ty", "0px");
      }
    };
    root.addEventListener("pointermove", onMove);
    root.addEventListener("pointerout", onOut);

    // Things that appear once, and loops that only run on screen
    const counters = new Set<number>();
    const countUp = (el: HTMLElement) => {
      const to = Number(el.dataset.count);
      if (reduced) {
        el.textContent = String(to);
        return;
      }
      const t0 = performance.now() + 250;
      const tick = (now: number) => {
        const t = clamp01((now - t0) / 1400);
        el.textContent = String(Math.round(to * (1 - Math.pow(1 - t, 4))));
        if (t < 1) counters.add(requestAnimationFrame(tick));
      };
      counters.add(requestAnimationFrame(tick));
    };
    const once = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (!e.isIntersecting) continue;
          const el = e.target as HTMLElement;
          el.setAttribute("data-in", "");
          once.unobserve(el);
          for (const n of el.matches("[data-count]") ? [el] : Array.from(el.querySelectorAll<HTMLElement>("[data-count]"))) countUp(n);
        }
      },
      { rootMargin: "0px 0px -12% 0px", threshold: 0.12 },
    );
    qa("[data-reveal]").forEach((el) => once.observe(el));
    const live = new IntersectionObserver((entries) => {
      for (const e of entries) (e.target as HTMLElement).dataset.live = e.isIntersecting ? "on" : "off";
    });
    qa("[data-live]").forEach((el) => live.observe(el));

    // The walkthrough
    let clock = reduced ? stepEnd(0) : -LEAD_IN;
    let step = -1;
    let lastScore = -1;
    let hold = false; // the pointer or the keyboard is on the steps: finish this step, then wait
    let cut: { to: number; at: number } | null = null;
    const memo = new Map<string, string>();
    const put = (el: HTMLElement, id: string, name: string, value: number) => {
      const s = value.toFixed(4);
      if (memo.get(id) === s) return;
      memo.set(id, s);
      el.style.setProperty(name, s);
    };

    const render = () => {
      const d2 = seg(clock, ...STAGE.d2);
      const stage = {
        a: ease(seg(clock, ...STAGE.a)),
        b: seg(clock, ...STAGE.b),
        c: ease(seg(clock, ...STAGE.c)),
        d1: ease(seg(clock, ...STAGE.d1)),
        d2,
        e1: ease(seg(clock, ...STAGE.e1)),
        e2: ease(seg(clock, ...STAGE.e2)),
      };
      for (const [k, val] of Object.entries(stage)) put(board, k, `--${k}`, val);
      const score = Math.round(SCORE * (1 - Math.pow(1 - d2, 3)));
      if (score !== lastScore) scoreEl.textContent = String((lastScore = score));
      const st = stepOf(clock);
      steps.forEach((li, i) => {
        const p = i < st ? 1 : i > st ? 0 : reduced ? 1 : clamp01((clock - STEP_AT[i]!) / STEP_MS[i]!);
        put(li, `p${i}`, "--p", p);
      });
      if (st !== step) {
        step = st;
        steps.forEach((li, i) => (li.dataset.state = i === st ? "on" : i < st ? "past" : "next"));
        stepBtns.forEach((b, i) => (i === st ? b.setAttribute("aria-current", "step") : b.removeAttribute("aria-current")));
      }
    };

    let raf = 0;
    let lastT = 0;
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      // Real time, so a slow frame rate does not slow the walkthrough; capped so a sleeping tab cannot skip a step
      const dt = Math.min(250, now - lastT);
      lastT = now;
      if (cut) {
        if (now >= cut.at) {
          clock = cut.to;
          cut = null;
          board.removeAttribute("data-cut");
          render();
        }
      } else {
        const state = tour.current;
        const limit = state.paused ? state.playTo : hold ? stepEnd(stepOf(clock)) : Infinity;
        const next = Math.min(clock + dt, Math.max(clock, limit));
        if (next >= TOUR_MS) {
          // The last step is over: back to the first one
          cut = { to: 0, at: now + CUT_MS };
          board.setAttribute("data-cut", "");
        } else if (next !== clock) {
          clock = next;
          render();
        }
      }
      mx += (tx - mx) * 0.08;
      my += (ty - my) * 0.08;
      put(board, "mx", "--mx", mx);
      put(board, "my", "--my", my);
    };
    const wake = () => {
      if (raf || reduced) return;
      lastT = performance.now();
      raf = requestAnimationFrame(frame);
    };
    const sleep = () => {
      cancelAnimationFrame(raf);
      raf = 0;
    };
    render();
    // Started right away; the observer then stops it whenever the hero is off screen
    wake();
    const heroInView = new IntersectionObserver(([e]) => (e?.isIntersecting ? wake() : sleep()));
    heroInView.observe(hero);

    const onStepClick = (e: MouseEvent) => {
      const btn = (e.target as HTMLElement | null)?.closest<HTMLElement>("[data-step-btn]");
      if (!btn) return;
      const i = Number(btn.dataset.stepBtn);
      if (reduced) {
        clock = stepEnd(i);
        render();
        return;
      }
      tour.current.playTo = stepEnd(i);
      cut = { to: STEP_AT[i]!, at: performance.now() + CUT_MS };
      board.setAttribute("data-cut", "");
      wake();
    };
    const onStepsEnter = (e: PointerEvent) => {
      if (e.pointerType === "mouse") hold = true;
    };
    const onStepsLeave = () => {
      hold = false;
    };
    const onStepsFocus = (e: FocusEvent) => {
      hold = (e.target as HTMLElement).matches(":focus-visible");
    };
    stepsEl.addEventListener("click", onStepClick);
    stepsEl.addEventListener("pointerenter", onStepsEnter);
    stepsEl.addEventListener("pointerleave", onStepsLeave);
    stepsEl.addEventListener("focusin", onStepsFocus);
    stepsEl.addEventListener("focusout", onStepsLeave);

    return () => {
      sleep();
      counters.forEach(cancelAnimationFrame);
      ro.disconnect();
      once.disconnect();
      live.disconnect();
      heroInView.disconnect();
      board.removeAttribute("data-cut");
      window.removeEventListener("scroll", onScroll);
      root.removeEventListener("pointermove", onMove);
      root.removeEventListener("pointerout", onOut);
      stepsEl.removeEventListener("click", onStepClick);
      stepsEl.removeEventListener("pointerenter", onStepsEnter);
      stepsEl.removeEventListener("pointerleave", onStepsLeave);
      stepsEl.removeEventListener("focusin", onStepsFocus);
      stepsEl.removeEventListener("focusout", onStepsLeave);
    };
  }, [rootRef, tour]);
}

/* ------------------------------------------------------------------ the sheet and what it turns into */

function VecStrip({ label, rows, seed }: { label: string; rows: number; seed: number }) {
  return (
    <div className="lp-blk-vec">
      <div className="lp-vec-head lp-mono">
        <span>{label}</span>
        <span>1536 dims</span>
      </div>
      <div className="lp-cells">
        {Array.from({ length: rows * 28 }, (_, i) => (
          <i key={i} style={v({ "--o": cell(i, seed) })} />
        ))}
      </div>
    </div>
  );
}

function Board() {
  return (
    <div className="lp-board" data-board aria-hidden>
      <div className="lp-doc-in">
        <div className="lp-doc">
          <div className="lp-deck">
            <i />
            <i />
            <i />
          </div>

          <div className="lp-front">
            <div className="lp-paper-bg" />
            <div className="lp-blks">
              <div className="lp-blk" style={v({ "--dy": "-24px" })}>
                <div className="lp-blk-card" />
                <div className="lp-blk-txt lp-cv-head">
                  <span className="lp-av">SL</span>
                  <div>
                    <p className="lp-cv-name">Sara Lindqvist</p>
                    <p className="lp-cv-role">Staff engineer · Stockholm · 8 years</p>
                  </div>
                </div>
                <VecStrip label="summary" rows={1} seed={1} />
              </div>

              <div className="lp-blk" style={v({ "--dy": "-12px" })}>
                <div className="lp-blk-card" />
                <div className="lp-blk-txt">
                  <p className="lp-cv-label">Experience</p>
                  <ul className="lp-cv-list">
                    <li>
                      Moved <mark className="lp-cv-mark" style={v({ "--t": 0.15 })}>40 services onto Kubernetes</mark> in one year
                    </li>
                    <li>
                      Ran the <mark className="lp-cv-mark" style={v({ "--t": 0.2 })}>platform on-call rotation</mark> for two years
                    </li>
                    <li>
                      Wrote the <mark className="lp-cv-mark" style={v({ "--t": 0.24 })}>Terraform modules</mark> used by 30 teams
                    </li>
                    <li>Mentored six engineers through promotion</li>
                  </ul>
                </div>
                <VecStrip label="experience" rows={8} seed={2} />
              </div>

              <div className="lp-blk" style={v({ "--dy": "0px" })}>
                <div className="lp-blk-card" />
                <div className="lp-blk-txt">
                  <p className="lp-cv-label">Skills</p>
                  <p>Kubernetes, Go, PostgreSQL, Terraform, Kafka, Prometheus, incident response</p>
                </div>
                <VecStrip label="skills" rows={1} seed={3} />
              </div>

              <div className="lp-blk" style={v({ "--dy": "12px" })}>
                <div className="lp-blk-card" />
                <div className="lp-blk-txt">
                  <p className="lp-cv-label">Education</p>
                  <p>MSc Computer Science, 2016</p>
                </div>
                <VecStrip label="education" rows={1} seed={4} />
              </div>

              <div className="lp-blk" style={v({ "--dy": "24px" })}>
                <div className="lp-blk-card" />
                <div className="lp-blk-txt">
                  <p className="lp-cv-label">Certificates</p>
                  <p>Certified Kubernetes Administrator</p>
                </div>
                <VecStrip label="certificates" rows={1} seed={5} />
              </div>
            </div>
            <div className="lp-beam" />
          </div>

          <div className="lp-back">
            <div className="lp-back-job">
              <span>{JOB}</span>
              <span>
                <Lock /> Fixed model
              </span>
            </div>
            <p className="lp-back-name">Sara Lindqvist</p>
            <div className="lp-score">
              <b className="lp-mono" data-score>
                0
              </b>
              <span className="lp-band">Strong match</span>
            </div>
            <p className="lp-crit-label">Based on these lines of the CV</p>
            <ul className="lp-crit">
              {EVIDENCE.map((line, i) => (
                <li key={line} style={v({ "--t": i * 0.12 })}>
                  <Check />
                  {line}
                </li>
              ))}
            </ul>
            <p className="lp-back-foot">Same CV, same job, same score</p>
          </div>
        </div>
      </div>

      <div className="lp-data">
        <div className="lp-data-head">
          Structured record
          <span>
            <Check /> Validated
          </span>
        </div>
        <dl className="lp-mono">
          {[
            ["name", "Sara Lindqvist", 0.12],
            ["title", "Staff engineer", 0.26],
            ["experience", "96 months", 0.42],
            ["skills", "Kubernetes, Go, PostgreSQL +4", 0.6],
            ["education", "MSc Computer Science", 0.76],
          ].map(([k, val, t]) => (
            <div key={k} style={v({ "--t": t as number })}>
              <dt>{k}</dt>
              <dd>{val}</dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="lp-rank">
        <div className="lp-rank-head">
          <span>{JOB}</span>
          <span className="lp-mono">5 candidates</span>
        </div>
        <div className="lp-rank-no lp-mono">
          {RANKING.map((_, i) => (
            <span key={i}>{i + 1}</span>
          ))}
        </div>
        {RANKING.map((r) => (
          <div key={r.name} className="lp-row" data-top={r.to === 0 || undefined} style={v({ "--from": r.from, "--to": r.to })}>
            <span className="lp-av">{initials(r.name)}</span>
            <div>
              <p className="lp-row-name">{r.name}</p>
              <p className="lp-row-role">{r.role}</p>
            </div>
            <span className="lp-row-score lp-mono">{r.score}</span>
          </div>
        ))}
        <div className="lp-why">
          <div className="lp-why-head">
            <span>Why this score</span>
            <span>from the CV</span>
          </div>
          <p>
            “Moved <mark>40 services onto Kubernetes</mark> in one year”
          </p>
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ feature demos */

function InboxDemo() {
  const ref = useRef<HTMLDivElement>(null);
  const run = useCycle(useInView(ref), 9000);
  return (
    <div ref={ref} className="lp-demo" aria-hidden>
      <div key={run} className="lp-inbox">
        {MAILS.map((m, i) => (
          <div key={m.file} className="lp-mail" style={v({ "--i": i })}>
            <div className="lp-mail-main">
              <p>{m.subject}</p>
              <p>
                <Paperclip />
                {m.from} · {m.file}
              </p>
            </div>
            <div className="lp-verdict" data-skip={m.skip || undefined}>
              <span>Checking</span>
              <span>{m.verdict}</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function EvidenceDemo() {
  const ref = useRef<HTMLDivElement>(null);
  const run = useCycle(useInView(ref), 9000);
  return (
    <div ref={ref} className="lp-demo" aria-hidden>
      <div key={run} className="lp-ev">
        <div className="lp-ev-head">
          <span>Sara Lindqvist</span>
          <span className="lp-mono">{SCORE}</span>
        </div>
        <blockquote>
          Moved <mark style={v({ "--i": 0 })}>40 services onto Kubernetes</mark> in one year
          <footer>Matches “Run production workloads on Kubernetes”</footer>
        </blockquote>
        <blockquote>
          Ran the <mark style={v({ "--i": 1 })}>platform on-call rotation</mark> for two years
          <footer>Matches “Own incident response for the platform”</footer>
        </blockquote>
      </div>
    </div>
  );
}

function SearchDemo() {
  const ref = useRef<HTMLDivElement>(null);
  const run = useCycle(useInView(ref), 7000);
  return (
    <div ref={ref} className="lp-demo" aria-hidden>
      <div key={run} className="lp-search">
        <div className="lp-search-in">
          <Search />
          <span className="lp-type">kube</span>
          <span className="lp-keys">
            <kbd>Ctrl</kbd>
            <kbd>K</kbd>
          </span>
        </div>
        <div className="lp-hit" data-on style={v({ "--i": 0 })}>
          <UserRound />
          <div>
            <p>Sara Lindqvist</p>
            <p>
              Moved 40 services onto <b>Kube</b>rnetes
            </p>
          </div>
        </div>
        <div className="lp-hit" style={v({ "--i": 1 })}>
          <Briefcase />
          <div>
            <p>{JOB}</p>
            <p>
              Job · requires <b>Kube</b>rnetes
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}

function AuditLog() {
  const ref = useRef<HTMLDivElement>(null);
  const n = useCycle(useInView(ref), 1900);
  const at = n % LOG.length;
  // The list is written twice so the ticker can run past its end, then jump back unseen
  return (
    <div ref={ref} className="lp-demo lp-log lp-mono" aria-hidden>
      <ol style={{ transform: `translateY(${-at * 32}px)`, transitionDuration: at === 0 ? "0ms" : undefined }}>
        {[...LOG, ...LOG].map(([time, action, detail], i) => (
          <li key={i}>
            <span>{time}</span>
            <span>{action}</span>
            <span>{detail}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

/** A score that counts up from zero each time it is mounted. */
function Count({ value }: { value: number }) {
  return <>{useCountUp(value, { duration: 1000 })}</>;
}

/**
 * The formula at work, without the formula: five sample candidates for one job on the same scale. One after
 * another is measured again, and always lands on the same score. How the score is made is not shown.
 */
function ScoreDemo() {
  const ref = useRef<HTMLDivElement>(null);
  const n = useCycle(useInView(ref), 2600);
  const at = n % RANKING.length;
  return (
    <div ref={ref} className="lp-sd" aria-hidden>
      <div className="lp-sd-head">
        <p>Five sample candidates for one job: {JOB}</p>
        <p className="lp-sd-seal">
          <Lock /> One fixed formula, the same for all five
        </p>
      </div>
      <ol>
        {RANKING.map((who, i) => (
          <li key={who.name} className="lp-sd-row" data-on={i === at || undefined}>
            <div className="lp-sd-who">
              <span className="lp-av">{initials(who.name)}</span>
              <div>
                <p className="lp-sd-name">{who.name}</p>
                <p className="lp-sd-role">
                  {who.role} · {who.band}
                </p>
              </div>
            </div>
            {/* Keyed by the turn, so the scale fills and the score counts again when this row's turn comes */}
            <div className="lp-sd-meter">
              <i key={i === at ? n : -1} style={v({ "--r": who.score / 100 })} />
            </div>
            <p className="lp-sd-score lp-mono">{i === at ? <Count key={n} value={who.score} /> : who.score}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}

/* ------------------------------------------------------------------ the page */

export default function LandingPage() {
  const root = useRef<HTMLDivElement>(null);
  const { user } = useAuth();
  const navigate = useNavigate();
  // "PUSH" means a link inside the site brought the visitor here; a load, a reload and Back are "POP"
  const cameByLink = useNavigationType() === "PUSH";
  const enter = user ? { to: "/dashboard", label: "Open dashboard" } : { to: "/login", label: "Sign in" };
  const [menu, setMenu] = useState(false);
  const [paused, setPaused] = useState(false);
  const tour = useRef<TourState>({ paused: false, playTo: -1 });
  useLandingMotion(root, tour);

  const togglePause = () => {
    tour.current = { paused: !paused, playTo: -1 };
    setPaused(!paused);
  };

  useEffect(() => {
    const before = document.title;
    document.title = `${APP_NAME} · Every CV scored against every open job`;
    return () => {
      document.title = before;
    };
  }, []);

  // Where the page starts. Opened, reloaded or reached with Back, it is the main page from the top, and a section
  // name left in the address is taken out, so the address never claims a section the visitor is not looking at.
  // Reached through a link inside the site that names a section (the footer of a legal page), it starts there.
  // Once only: a second run would find the name gone and jump back to the top.
  const arrived = useRef(false);
  useEffect(() => {
    if (arrived.current) return;
    arrived.current = true;
    const id = window.location.hash.slice(1);
    const target = cameByLink && id ? document.getElementById(id) : null;
    if (target) {
      target.scrollIntoView({ behavior: "instant" });
      return;
    }
    window.scrollTo({ top: 0, behavior: "instant" });
    if (window.location.hash) navigate({ pathname: window.location.pathname, search: window.location.search }, { replace: true });
  }, [navigate, cameByLink]);

  /**
   * A link to a section of this page: scroll there and put the section's name in the address ("/#how"). The logo
   * goes to the top and clears it. The entry in the browser's history is replaced, not added, so Back leaves the
   * page instead of stepping through every section that was visited.
   */
  const onSectionLink = (e: ReactMouseEvent<HTMLDivElement>) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const link = (e.target as HTMLElement).closest<HTMLAnchorElement>('a[href^="#"]');
    const id = link?.getAttribute("href")?.slice(1);
    const target = id ? document.getElementById(id) : null;
    if (!id || !target) return;
    e.preventDefault();
    const top = id === "top";
    navigate({ pathname: window.location.pathname, search: window.location.search, hash: top ? "" : `#${id}` }, { replace: true });
    // Smooth or instant follows the page's own setting, which is instant for people who ask for reduced motion
    if (top) window.scrollTo({ top: 0 });
    else target.scrollIntoView();
    // Keyboard and screen-reader users continue from the section they went to
    if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
    target.focus({ preventScroll: true });
  };

  useEffect(() => {
    if (!menu) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenu(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menu]);

  return (
    <div ref={root} className="lp-root" onClick={onSectionLink}>
      <header className="lp-nav" data-nav data-menu={menu || undefined}>
        <div className="lp-wrap lp-nav-in">
          <a href="#top" className="lp-brand" aria-label={APP_NAME}>
            <img className="lp-brand-mark" src={iconUrl} alt="" width={28} height={28} />
            <img className="lp-brand-word" src={logoUrl} alt="" />
          </a>
          <button
            type="button"
            className="lp-menu-btn"
            aria-expanded={menu}
            aria-controls="lp-menu"
            aria-label={menu ? "Close menu" : "Open menu"}
            onClick={() => setMenu((open) => !open)}
          >
            {menu ? <X /> : <Menu />}
          </button>
          <nav
            id="lp-menu"
            className="lp-links"
            aria-label="Sections"
            data-open={menu || undefined}
            onClick={(e) => {
              if ((e.target as HTMLElement).closest("a")) setMenu(false);
            }}
          >
            <a href="#how">How it works</a>
            <a href="#features">Features</a>
            <a href="#scoring">Scoring</a>
          </nav>
          <Link to={enter.to} className="lp-btn" data-size="sm" data-magnetic>
            {enter.label}
          </Link>
        </div>
      </header>

      <main id="top">
        {/* ---------------------------------------------------------------- hero: a pile of CVs becomes a ranking */}
        <section className="lp-hero">
          <LandingSwarm />
          <div className="lp-wrap lp-hero-in">
            <div className="lp-hero-copy" data-swarm-quiet>
              <h1 className="lp-h1">
                <Words text="Every CV, scored against" />
                <mark className="lp-hl">
                  <Words text="every open job" from={4} />
                </mark>
              </h1>
              <p className="lp-sub">
                {APP_NAME} reads each CV once, scores it with one fixed formula and shows the lines from the CV behind
                every number
              </p>
              <div className="lp-cta">
                <Link to={enter.to} className="lp-btn" data-magnetic>
                  {enter.label} <ArrowRight />
                </Link>
                <a href="#how" className="lp-btn" data-kind="quiet">
                  See how it works <ArrowDown />
                </a>
              </div>
            </div>
            {/* What the scene is doing right now, written by LandingSwarm */}
            <p className="lp-hud lp-mono" aria-hidden>
              <i />
              <span data-swarm-caption />
            </p>
          </div>
        </section>

        {/* ---------------------------------------------------------------- how it works: the walkthrough plays itself */}
        <section id="how" className="lp-tour" data-tour>
          <LandingField />
          <div className="lp-lamp" aria-hidden />
          <div className="lp-wrap lp-tour-in">
            <div className="lp-tour-copy">
              <h2 className="lp-h2" data-reveal>
                <Words text="Follow one CV from the inbox to" />
                <mark className="lp-hl">
                  <Words text="the shortlist" from={7} />
                </mark>
              </h2>
              <p className="lp-lede" data-reveal style={v({ "--i": 2 })}>
                The same four steps run for every CV, whether it was uploaded or e-mailed to the HR inbox.
              </p>
            </div>

            <div className="lp-slot" data-slot>
              <Board />
              <button
                type="button"
                className="lp-pause"
                onClick={togglePause}
                aria-label={paused ? "Play the walkthrough" : "Pause the walkthrough"}
              >
                {paused ? <Play /> : <Pause />}
              </button>
            </div>

            <div className="lp-how">
              <ol className="lp-steps" data-steps>
                {STEPS.map((s, i) => (
                  <li key={s.title} className="lp-step" data-step={i} data-state={i === 0 ? "on" : "next"}>
                    <button type="button" data-step-btn={i} aria-labelledby={`lp-step-${i}`}>
                      <span className="lp-step-bar">
                        <i />
                      </span>
                      <span className="lp-step-no lp-mono" aria-hidden>
                        0{i + 1}
                      </span>
                    </button>
                    <div className="lp-step-cap">
                      <h3 id={`lp-step-${i}`}>{s.title}</h3>
                      <p>{s.body}</p>
                    </div>
                  </li>
                ))}
              </ol>
            </div>
          </div>
        </section>

        {/* ---------------------------------------------------------------- marquee */}
        <section className="lp-marq-sec" data-live aria-hidden>
          <div className="lp-marq">
            <div className="lp-marq-in">
              {[0, 1].map((copy) =>
                PHRASES.map((p, i) => (
                  <span key={`${copy}-${p}`} data-on={i === 2 || undefined}>
                    <b>{p}</b>
                  </span>
                )),
              )}
            </div>
          </div>
        </section>

        {/* ---------------------------------------------------------------- features, on paper */}
        <section id="features" className="lp-sheet-sec" data-live>
          <div className="lp-wrap">
            <div className="lp-sec-head">
              <h2 className="lp-h2" data-reveal>
                <Words text="Everything around the score is" />
                <mark className="lp-hl">
                  <Words text="already handled" from={5} />
                </mark>
              </h2>
              <p className="lp-lede" data-reveal style={v({ "--i": 2 })}>
                Intake, evidence, search, export and access rules come with the product, so the team spends its time on
                the shortlist.
              </p>
            </div>

            <div className="lp-grid">
              <article className="lp-card lp-span-7" data-reveal data-live>
                <h3>CVs arrive on their own</h3>
                <p>
                  Connect the HR Gmail inbox once. It is checked every 2 minutes with read-only access, and CVs are told
                  apart from invoices and contracts before any AI is involved.
                </p>
                <InboxDemo />
              </article>

              <article className="lp-card lp-span-5" data-reveal data-live style={v({ "--i": 1 })}>
                <h3>Every number opens to its evidence</h3>
                <p>A score is never a black box. It opens to the lines of the CV that earned it.</p>
                <EvidenceDemo />
              </article>

              <article className="lp-card lp-span-5" data-reveal data-live>
                <h3>Find anyone from the keyboard</h3>
                <p>
                  Candidates, jobs and pages in one search. Results follow your role, so a record you may not open is
                  never sent.
                </p>
                <SearchDemo />
              </article>

              <article className="lp-card lp-span-7" data-reveal data-live style={v({ "--i": 1 })}>
                <h3>Take any list with you</h3>
                <p>
                  Export exactly what a list shows, in its sort order, as one format or several in a zip. Preview shows
                  the very file that will be written.
                </p>
                <div className="lp-formats" aria-hidden>
                  {FORMATS.map((f, i) => (
                    <span key={f} style={v({ "--i": i })}>
                      {f}
                    </span>
                  ))}
                </div>
                <p className="lp-export-note">
                  <span>Every file states its filters, row count and who exported it</span>
                  <span>Built in the browser, so the page never freezes</span>
                </p>
              </article>

              <article className="lp-card lp-roles lp-span-12" data-reveal data-live>
                <div className="lp-card-copy">
                  <h3>Every company sealed off, every action logged</h3>
                  <p>
                    Each company's candidates stay with that company. Its developer runs it, recruiters work the
                    candidates and employees follow along. Sign-ins, exports and changes are recorded.
                  </p>
                  <ul className="lp-role-list">
                    <li>
                      Developer <span>accounts, inboxes and settings</span>
                    </li>
                    <li>
                      Recruiter <span>CVs, jobs and shortlists</span>
                    </li>
                    <li>
                      Employee <span>read-only</span>
                    </li>
                  </ul>
                </div>
                <AuditLog />
              </article>
            </div>
          </div>
        </section>

        {/* ---------------------------------------------------------------- the scoring model */}
        <section id="scoring" className="lp-score-sec" data-live>
          <div className="lp-lamp" aria-hidden />
          <div className="lp-wrap">
            <div className="lp-sec-head" style={{ marginBottom: 0 }}>
              <h2 className="lp-h2" data-reveal>
                <Words text="One formula, the same for every job" />
              </h2>
              <p className="lp-lede" data-reveal style={v({ "--i": 2 })}>
                The model is fixed and calibrated against recruiter-judged cases. It cannot be edited per job, so two
                candidates are always measured the same way.
              </p>
            </div>

            <div data-reveal>
              <ScoreDemo />
            </div>

            <div className="lp-notes">
              <div data-reveal>
                <h3>The same for everyone</h3>
                <p>Every candidate for a job is measured by the same formula. It cannot be tuned for one job or one person.</p>
              </div>
              <div data-reveal style={v({ "--i": 1 })}>
                <h3>No AI at scoring time</h3>
                <p>AI reads each CV once. The score itself is plain arithmetic, so the same CV and job always give the same result.</p>
              </div>
              <div data-reveal style={v({ "--i": 2 })}>
                <h3>Nobody is rejected automatically</h3>
                <p>A score ranks, it does not decide. It opens to the CV lines behind it, and people make every decision.</p>
              </div>
            </div>

            <div className="lp-figs" data-reveal>
              <div>
                <b className="lp-mono" data-count="1">
                  1
                </b>
                <p>time each CV is read</p>
              </div>
              <div>
                <b className="lp-mono">0</b>
                <p>AI calls at scoring time</p>
              </div>
              <div>
                <b className="lp-mono" data-count="12">
                  12
                </b>
                <p>export formats for any list</p>
              </div>
              <div>
                <b className="lp-mono">
                  <span data-count="2">2</span>
                  <small>min</small>
                </b>
                <p>between inbox checks</p>
              </div>
            </div>
          </div>
        </section>

        {/* ---------------------------------------------------------------- closing */}
        <section className="lp-end" data-live>
          <div className="lp-drift" aria-hidden>
            {DRIFT.map((seconds, c) => (
              <div key={c} className="lp-drift-col" style={v({ "--d": `${seconds}s` })}>
                {[0, 1].map((copy) => (
                  <div key={copy} className="lp-drift-set">
                    {[0, 1, 2, 3].map((j) => (
                      <i key={j} data-hot={(c + j) % 3 === 0 || undefined} />
                    ))}
                  </div>
                ))}
              </div>
            ))}
          </div>
          <div className="lp-wrap">
            <div className="lp-end-in">
              <h2 className="lp-h2" data-reveal>
                <Words text="See your candidates ranked" />
              </h2>
              <p className="lp-lede" data-reveal style={v({ "--i": 2 })}>
                Sign in with the account your company created for you.
              </p>
              <div className="lp-end-cta" data-reveal style={v({ "--i": 3 })}>
                <Link to={enter.to} className="lp-btn" data-magnetic>
                  {enter.label} <ArrowRight />
                </Link>
              </div>
            </div>
            {/* The wordmark is read by the same beam that reads the CV in the hero */}
            <div className="lp-giant" aria-hidden>
              <img src={logoUrl} alt="" draggable={false} />
              <div className="lp-giant-lit">
                <img src={logoUrl} alt="" draggable={false} />
              </div>
              <i className="lp-giant-beam" />
            </div>
          </div>
        </section>
      </main>
      <LandingFooter onLanding />
    </div>
  );
}
