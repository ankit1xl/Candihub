import { useEffect, useRef, type MutableRefObject } from "react";
import { prefersReducedMotion } from "@/lib/motion";

/*
 * The sign-in backdrop: a tilted wall of CVs streaming past in the dark, and a reading lens that follows the
 * cursor. Inside the lens the same CVs are shown as paper, with their score and the evidence lines marked, which is
 * what Candihub does to every application. The lens looks away while the password field has focus, speeds the
 * wall up while credentials are checked, and opens over the whole screen on success. All CVs are sample data.
 */

export type LensMode = "idle" | "private" | "busy" | "success";

type Line = [string, string, string];
interface Cv {
  name: string;
  role: string;
  score: number;
  lines: [Line, Line];
}

const CVS: Cv[] = [
  { name: "Ananya Rao", role: "Backend engineer · 6 yr", score: 86, lines: [["Led the team that ", "designed the payments REST API", " serving 3M requests a day"], ["Cut p95 latency by 40% with ", "query plans and caching", ""]] },
  { name: "Sara Lindqvist", role: "Staff engineer · 8 yr", score: 91, lines: [["Moved ", "40 services onto Kubernetes", " in one year"], ["Ran the ", "platform on-call rotation", " for two years"]] },
  { name: "Priya Nair", role: "Data engineer · 5 yr", score: 83, lines: [["Owned ", "a 6 TB PostgreSQL cluster", " across three regions"], ["Shipped ", "zero-downtime upgrades", " twice a year"]] },
  { name: "Tomás Ferreira", role: "Backend engineer · 4 yr", score: 79, lines: [["Built ", "the Kafka order pipeline", " for 14 warehouses"], ["Replaced ", "nightly batch jobs", " with streams"]] },
  { name: "Daniel Okafor", role: "Platform engineer · 4 yr", score: 74, lines: [["Wrote ", "Terraform modules", " used by 30 teams"], ["Cut cloud spend by ", "22% in two quarters", ""]] },
  { name: "Meera Iyer", role: "Software developer · 2 yr", score: 58, lines: [["Maintained ", "internal Django tools", " for finance"], ["Raised ", "test coverage from 40 to 75%", ""]] },
  { name: "Jonas Weber", role: "Web developer · 2 yr", score: 52, lines: [["Built ", "marketing pages in React", " for 3 brands"], ["Set up ", "CI with GitHub Actions", ""]] },
  { name: "Aiko Tanaka", role: "ML engineer · 5 yr", score: 88, lines: [["Trained ", "ranking models on 20M events", ""], ["Served ", "models behind a gRPC API", " at 4 ms p50"]] },
  { name: "Lucas Moreau", role: "HR generalist · 7 yr", score: 81, lines: [["Ran ", "hiring for 120 roles a year", ""], ["Rolled out ", "structured interviews", " in 4 offices"]] },
  { name: "Fatima Zahra", role: "Product designer · 6 yr", score: 77, lines: [["Led ", "the onboarding redesign", ", raising activation 18%"], ["Built ", "a design system of 60 components", ""]] },
  { name: "Kwame Mensah", role: "Junior developer · 1 yr", score: 47, lines: [["Fixed ", "bugs in a Vue storefront", ""], ["Wrote ", "unit tests in Jest", " for checkout"]] },
  { name: "Elena Petrova", role: "QA lead · 9 yr", score: 84, lines: [["Built ", "the Playwright test suite", " for 3 apps"], ["Cut ", "release regressions by half", ""]] },
  { name: "Ravi Shankar", role: "DevOps engineer · 6 yr", score: 82, lines: [["Migrated ", "CI to self-hosted runners", ""], ["Kept ", "99.98% uptime for 2 years", ""]] },
  { name: "Hannah Becker", role: "Office administrator · 3 yr", score: 61, lines: [["Managed ", "vendor contracts for 2 sites", ""], ["Organised ", "travel for 80 staff", ""]] },
  { name: "Diego Alvarez", role: "Frontend engineer · 5 yr", score: 85, lines: [["Moved ", "a 200k-line app to TypeScript", ""], ["Cut ", "bundle size by 35%", ""]] },
  { name: "Grace Liu", role: "Data scientist · 4 yr", score: 76, lines: [["Built ", "churn forecasts in Python", " used weekly by sales"], ["Ran ", "A/B tests on pricing", ""]] },
];

const COLS = 10;
const PER_COL = 7;
const COPIES = 3;
const GAP = 16;
// px per second; negative columns run downwards
const SPEEDS = [14, -19, 11, -15, 21, -12, 17, -20, 13, -16];
const RING = 136;
// The outer ring sits this far outside the lens edge, so the two circles never touch
const RING_GAP = 14;
const RING_BOX = RING + RING_GAP;
const MAG = 1.22;

const COLUMNS: Cv[][] = Array.from({ length: COLS }, (_, ci) => Array.from({ length: PER_COL }, (_, j) => CVS[(ci * 5 + j * 3) % CVS.length]!));

const bandOf = (s: number) => (s >= 80 ? "strong" : s >= 65 ? "good" : s >= 50 ? "partial" : "weak");
const initials = (n: string) => n.split(" ").map((p) => p[0]).slice(0, 2).join("");
const BAR_W = ["92%", "74%", "58%"];

function CvCard({ cv }: { cv: Cv }) {
  return (
    <div className="cvw-card" data-band={bandOf(cv.score)}>
      <div className="cvw-head">
        <span className="cvw-av">{initials(cv.name)}</span>
        <div className="min-w-0 flex-1">
          <p className="cvw-name">{cv.name}</p>
          <p className="cvw-role">{cv.role}</p>
        </div>
        <span className="cvw-score">{cv.score}</span>
      </div>
      <ul className="cvw-lines">
        {cv.lines.map(([a, b, c], i) => (
          <li key={i}>
            {a}
            <mark>{b}</mark>
            {c}
          </li>
        ))}
      </ul>
      <div className="cvw-bars">
        {BAR_W.map((w) => (
          <i key={w} style={{ width: w }} />
        ))}
      </div>
    </div>
  );
}

function Wall({ cols }: { cols: MutableRefObject<(HTMLDivElement | null)[]> }) {
  return (
    <div className="cvw-wall">
      {COLUMNS.map((list, ci) => (
        <div key={ci} className="cvw-col" ref={(el) => void (cols.current[ci] = el)}>
          {Array.from({ length: COPIES }, (_, k) => (
            <div key={k} className="cvw-set">
              {list.map((cv, j) => (
                <CvCard key={j} cv={cv} />
              ))}
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

export function CvWall({ mode }: { mode: LensMode }) {
  const lensRef = useRef<HTMLDivElement>(null);
  const magRef = useRef<HTMLDivElement>(null);
  const ringRef = useRef<HTMLDivElement>(null);
  const labelRef = useRef<HTMLDivElement>(null);
  const baseCols = useRef<(HTMLDivElement | null)[]>([]);
  const lensCols = useRef<(HTMLDivElement | null)[]>([]);
  const modeRef = useRef(mode);
  modeRef.current = mode;

  useEffect(() => {
    const reduced = prefersReducedMotion();
    let w = window.innerWidth;
    let h = window.innerHeight;
    const heights: number[] = [];
    const measure = () => {
      w = window.innerWidth;
      h = window.innerHeight;
      baseCols.current.forEach((col, i) => {
        const set = col?.firstElementChild as HTMLElement | null;
        heights[i] = set ? set.offsetHeight + GAP : 0;
      });
    };
    measure();
    window.addEventListener("resize", measure);
    document.fonts?.ready.then(measure).catch(() => undefined);

    const pointer = { x: w * 0.7, y: h * 0.5, at: -1e9 };
    const onMove = (e: PointerEvent) => {
      if (e.pointerType === "touch") return;
      pointer.x = e.clientX;
      pointer.y = e.clientY;
      pointer.at = performance.now();
    };
    window.addEventListener("pointermove", onMove);

    const offs = SPEEDS.map((_, i) => (i * 173) % 500);
    const lens = { x: w * 0.7, y: h * 0.5, r: 0 };
    let speed = 1;
    const start = performance.now();
    let last = start;
    let raf = 0;

    const tick = (now: number) => {
      const dt = Math.min(64, now - last);
      last = now;
      const m = modeRef.current;

      // The stream: busy runs it fast, as if every CV were being checked at once
      const targetSpeed = m === "busy" ? 8 : m === "success" ? 3 : 1;
      speed += (targetSpeed - speed) * (1 - Math.exp(-dt / 280));
      for (let i = 0; i < COLS; i++) {
        const H = heights[i];
        if (!H) continue;
        if (!reduced) offs[i]! += (SPEEDS[i]! * speed * dt) / 1000;
        const y = -((((offs[i]! % H) + H) % H));
        const t = `translate3d(0,${y.toFixed(1)}px,0)`;
        const a = baseCols.current[i];
        const b = lensCols.current[i];
        if (a) a.style.transform = t;
        if (b) b.style.transform = t;
      }

      // The lens: follows the cursor, wanders on its own when the cursor rests
      const lg = w >= 1024;
      const follow = now - pointer.at < 2600;
      const tx = follow ? pointer.x : w * (lg ? 0.7 : 0.5) + Math.sin(now * 0.00031) * w * (lg ? 0.15 : 0.25);
      const ty = follow ? pointer.y : h * 0.5 + Math.sin(now * 0.00047 + 1.3) * h * 0.24;
      const kp = reduced ? 1 : 1 - Math.exp(-dt / (follow ? 80 : 420));
      lens.x += (tx - lens.x) * kp;
      lens.y += (ty - lens.y) * kp;

      const full = Math.hypot(w, h) * 1.05;
      const tr = m === "success" ? full : now - start < 1250 || m === "private" || !lg ? 0 : m === "busy" ? 150 : RING;
      const kr = reduced ? 1 : 1 - Math.exp(-dt / (m === "success" ? 260 : 140));
      lens.r += (tr - lens.r) * kr;
      const r = Math.max(0, lens.r);

      const lensEl = lensRef.current;
      if (lensEl) lensEl.style.clipPath = `circle(${r.toFixed(1)}px at ${lens.x.toFixed(1)}px ${lens.y.toFixed(1)}px)`;
      // Magnify around the lens centre; on success the zoom eases back to 1 as the lens fills the screen
      const mag = magRef.current;
      if (mag) {
        const z = m === "success" ? 1 + (MAG - 1) * Math.max(0, 1 - r / 400) : MAG;
        mag.style.transformOrigin = `${lens.x.toFixed(1)}px ${lens.y.toFixed(1)}px`;
        mag.style.transform = `scale(${z.toFixed(3)})`;
      }
      // The gap opens with the lens, so a closing lens takes its ring with it
      const ringR = r + RING_GAP * Math.min(1, r / 40);
      const ring = ringRef.current;
      if (ring) {
        ring.style.transform = `translate3d(${(lens.x - RING_BOX).toFixed(1)}px,${(lens.y - RING_BOX).toFixed(1)}px,0) scale(${(ringR / RING_BOX).toFixed(3)})`;
        ring.style.opacity = r > 6 && m !== "success" ? "1" : "0";
      }
      const label = labelRef.current;
      if (label) {
        label.style.transform = `translate3d(${lens.x.toFixed(1)}px,${(lens.y + ringR + 12).toFixed(1)}px,0) translateX(-50%)`;
        label.style.opacity = r > 60 && m !== "success" ? "1" : "0";
        const text = m === "busy" ? "Checking" : "Reading";
        if (label.textContent !== text) label.textContent = text;
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", measure);
      window.removeEventListener("pointermove", onMove);
    };
  }, []);

  return (
    <div aria-hidden className="cvw-root" data-mode={mode}>
      <div className="cvw-layer">
        <Wall cols={baseCols} />
      </div>
      <div className="cvw-scrim" />
      <div ref={lensRef} className="cvw-layer cvw-lens" style={{ clipPath: "circle(0px at 0 0)" }}>
        <div ref={magRef} className="cvw-mag">
          <Wall cols={lensCols} />
        </div>
      </div>
      <div ref={ringRef} className="cvw-ring" style={{ width: RING_BOX * 2, height: RING_BOX * 2 }} />
      <div ref={labelRef} className="cvw-label">
        Reading
      </div>
    </div>
  );
}
