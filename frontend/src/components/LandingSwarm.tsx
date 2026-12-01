import { useEffect, useRef } from "react";
import { prefersReducedMotion } from "@/lib/motion";

/*
 * The landing hero's scene: a storm of CVs tumbling in depth. A beam sweeps across and reads each one, which stops
 * it, turns it to face the reader and gives it its score. Then every sheet flies into one ranked line, best match
 * in front, held for a few seconds before the pile is let go again. That is what the product does, shown in one
 * loop. Sheets near the cursor move out of its way and the whole scene shifts a little with it.
 *
 * One canvas. Every CV is a designed page (a name, two jobs with what was done there, skills, education) painted
 * once onto its own small canvas; a frame then only places those pages, far ones first, each with its own
 * transform (position, size for depth and three turns). The score and the highlighter mark are drawn on top as
 * they appear. It reads two things from the section it sits in: the block marked data-swarm-quiet, behind which
 * sheets are dimmed so the copy stays readable, and the element marked data-swarm-caption, which it fills with
 * what is happening. With reduced motion it is one still frame of the ranked line.
 * All people, employers and scores are sample data.
 */

/** How fast the whole loop runs (1 = 17 seconds a loop), and how much faster than that the pile tumbles and drifts. */
const PACE = 1.3;
const TUMBLE = 1.7;
const LOOP = 17;
const T_READ = 4.2;
const T_RANK = 7.4;
const T_HOLD = 10.2;
const T_RELEASE = 15;
const W = 200;
const H = 270;
const JOB = "Senior platform engineer";
const BG = [7, 11, 18];
const PAPER = [251, 250, 247];
const BACK = [201, 197, 188];
const SANS = '"Google Sans Variable", "Google Sans", system-ui, sans-serif';
const MONO = '"Google Sans Code Variable", "Google Sans Code", ui-monospace, Consolas, monospace';

/* ------------------------------------------------------------------ the sample people and their CVs */

type Track = "platform" | "data" | "web" | "people" | "quality";
const TRACKS: Record<Track, { was: string; done: string[]; skills: string[]; study: string; cert: string }> = {
  platform: {
    was: "Software engineer",
    done: [
      "Moved 40 services onto Kubernetes in one year",
      "Ran the platform on-call rotation for two years",
      "Wrote the Terraform modules used by 30 teams",
      "Cut p95 latency by 40% with caching",
      "Built the Kafka order pipeline for 14 warehouses",
      "Kept 99.98% uptime across three regions",
    ],
    skills: ["Kubernetes", "Go", "PostgreSQL", "Terraform", "Kafka", "Prometheus"],
    study: "MSc Computer Science",
    cert: "Certified Kubernetes Administrator",
  },
  data: {
    was: "Data analyst",
    done: [
      "Trained ranking models on 20M events",
      "Served models behind a gRPC API at 4 ms",
      "Owned a 6 TB PostgreSQL cluster",
      "Built churn forecasts used weekly by sales",
      "Ran A/B tests on pricing for 3 markets",
      "Moved nightly batch jobs to streaming",
    ],
    skills: ["Python", "SQL", "Spark", "Airflow", "dbt", "PyTorch"],
    study: "MSc Data Science",
    cert: "Professional Data Engineer",
  },
  web: {
    was: "Web developer",
    done: [
      "Moved a 200k-line app to TypeScript",
      "Cut bundle size by 35%",
      "Led the onboarding redesign, activation up 18%",
      "Built a design system of 60 components",
      "Shipped marketing pages for 3 brands",
      "Raised test coverage from 40 to 75%",
    ],
    skills: ["TypeScript", "React", "CSS", "Node.js", "Figma", "Playwright"],
    study: "BSc Software Engineering",
    cert: "Web Accessibility Specialist",
  },
  people: {
    was: "HR coordinator",
    done: [
      "Ran hiring for 120 roles a year",
      "Rolled out structured interviews in 4 offices",
      "Managed vendor contracts for 2 sites",
      "Cut time to hire from 46 to 31 days",
      "Organised onboarding for 80 new staff",
      "Kept payroll records for 300 employees",
    ],
    skills: ["Recruiting", "Onboarding", "HRIS", "Payroll", "Employment law", "Excel"],
    study: "BA Human Resources",
    cert: "CIPD Level 5 Diploma",
  },
  quality: {
    was: "QA engineer",
    done: [
      "Built the Playwright test suite for 3 apps",
      "Cut release regressions by half",
      "Set up CI with GitHub Actions",
      "Wrote 400 API contract tests",
      "Led a team of six testers",
      "Automated the mobile smoke tests",
    ],
    skills: ["Playwright", "Cypress", "Jest", "Postman", "CI/CD", "Jira"],
    study: "BSc Computer Science",
    cert: "ISTQB Advanced Test Analyst",
  },
};
const EMPLOYERS = ["Halden Systems", "Northwind Logistics", "Brightline Health", "Orbit Retail", "Kestrel Bank", "Alder Analytics", "Fjord Mobility", "Lumen Works"];

/** Name, role, city, years of experience, kind of work. The first eight are the top of the ranking, in order. */
const PEOPLE: [string, string, string, number, Track][] = [
  ["Sara Lindqvist", "Staff engineer", "Stockholm", 8, "platform"],
  ["Aiko Tanaka", "ML engineer", "Osaka", 5, "data"],
  ["Ananya Rao", "Backend engineer", "Bengaluru", 6, "platform"],
  ["Omar Farouk", "Reliability engineer", "Cairo", 7, "platform"],
  ["Tomás Ferreira", "Backend engineer", "Porto", 4, "platform"],
  ["Priya Nair", "Data engineer", "Kochi", 5, "data"],
  ["Ravi Shankar", "DevOps engineer", "Chennai", 6, "platform"],
  ["Diego Alvarez", "Frontend engineer", "Madrid", 5, "web"],
  ["Elena Petrova", "QA lead", "Sofia", 9, "quality"],
  ["Lucas Moreau", "HR generalist", "Lyon", 7, "people"],
  ["Daniel Okafor", "Platform engineer", "Lagos", 4, "platform"],
  ["Meera Iyer", "Software developer", "Pune", 2, "web"],
  ["Jonas Weber", "Web developer", "Leipzig", 2, "web"],
  ["Fatima Zahra", "Product designer", "Rabat", 6, "web"],
  ["Kwame Mensah", "Junior developer", "Accra", 1, "web"],
  ["Hannah Becker", "Office administrator", "Bremen", 3, "people"],
  ["Grace Liu", "Data scientist", "Taipei", 4, "data"],
  ["Noor Haddad", "Recruiter", "Amman", 5, "people"],
  ["Mateus Costa", "Test engineer", "Recife", 3, "quality"],
  ["Ingrid Solberg", "Data analyst", "Bergen", 4, "data"],
];
const TOP_SCORES = [91, 88, 86, 85, 84, 83, 82, 81];
const THIS_YEAR = 2026;

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}
/** One CV, painted: the page, and where its four lines of evidence are (for the highlighter). */
interface Face {
  page: HTMLCanvasElement;
  marks: Box[];
}

/** Paints one person's CV at `scale` times the sheet's own size. */
function paintFace(index: number, scale: number): Face | null {
  const [name, role, city, years, track] = PEOPLE[index]!;
  const t = TRACKS[track];
  const page = document.createElement("canvas");
  page.width = Math.round(W * scale);
  page.height = Math.round(H * scale);
  const g = page.getContext("2d");
  if (!g) return null;
  g.scale(page.width / W, page.height / H);
  const ink = "#1b1a17";
  const ink2 = "#57534b";
  const ink3 = "#8a857a";
  const rule = "rgba(27,26,23,0.1)";
  const text = (s: string, x: number, y: number, font: string, colour: string, align: CanvasTextAlign = "left", max?: number) => {
    g.font = font;
    g.fillStyle = colour;
    g.textAlign = align;
    g.fillText(s, x, y, max);
  };
  const label = (s: string, y: number) => text(s, 16, y, `600 6.5px ${SANS}`, ink3);

  g.fillStyle = "#fbfaf7";
  g.fillRect(0, 0, W, H);
  g.textBaseline = "middle";

  // Who
  g.fillStyle = "#e7e3da";
  g.beginPath();
  g.arc(27, 28, 11, 0, Math.PI * 2);
  g.fill();
  const initials = name.split(" ").map((p) => p[0]).slice(0, 2).join("");
  text(initials, 27, 28.5, `600 8px ${SANS}`, ink2, "center");
  text(name, 45, 23, `500 12.5px ${SANS}`, ink);
  text(`${role} · ${city}`, 45, 35.5, `400 7.5px ${SANS}`, ink3, "left", 104);
  g.fillStyle = rule;
  g.fillRect(16, 49, 168, 1);

  // Two jobs, two things done in each
  label("Experience", 61);
  text(`${years} ${years === 1 ? "year" : "years"}`, 184, 61, `400 6.5px ${SANS}`, ink3, "right");
  const split = THIS_YEAR - Math.max(1, Math.ceil(years / 2));
  const jobs: [string, string, string][] = [
    [role, EMPLOYERS[index % EMPLOYERS.length]!, `${split} to now`],
    [years <= 2 ? "Intern" : t.was, EMPLOYERS[(index + 3) % EMPLOYERS.length]!, `${THIS_YEAR - years - (years <= 2 ? 1 : 0)} to ${split}`],
  ];
  const marks: Box[] = [];
  jobs.forEach(([title, employer, period], j) => {
    const y = 73 + j * 43;
    text(title, 16, y, `500 8px ${SANS}`, ink);
    text(`${employer} · ${period}`, 16, y + 9.5, `400 6.5px ${SANS}`, ink3);
    for (let k = 0; k < 2; k++) {
      const line = t.done[(index + j * 2 + k) % t.done.length]!;
      const ly = y + 20 + k * 9.5;
      g.fillStyle = ink3;
      g.beginPath();
      g.arc(19, ly, 1, 0, Math.PI * 2);
      g.fill();
      text(line, 24, ly, `400 7px ${SANS}`, ink2, "left", 160);
      marks.push({ x: 22, y: ly - 5, w: Math.min(160, g.measureText(line).width) + 4, h: 10 });
    }
  });

  // Skills, as small tags that wrap
  label("Skills", 161);
  let cx = 16;
  let cy = 173;
  for (const skill of t.skills) {
    g.font = `400 6.5px ${SANS}`;
    const w = g.measureText(skill).width + 9;
    if (cx + w > 184) {
      cx = 16;
      cy += 14;
    }
    g.fillStyle = "rgba(27,26,23,0.06)";
    g.beginPath();
    if (g.roundRect) g.roundRect(cx, cy - 5.5, w, 11, 3);
    else g.rect(cx, cy - 5.5, w, 11);
    g.fill();
    text(skill, cx + 4.5, cy + 0.3, `400 6.5px ${SANS}`, ink2);
    cx += w + 4;
  }

  label("Education", 207);
  text(`${t.study}, ${THIS_YEAR - years - 1}`, 16, 217.5, `400 7.5px ${SANS}`, ink);
  label("Certificates", 234);
  text(t.cert, 16, 244.5, `400 7.5px ${SANS}`, ink);
  return { page, marks };
}

/* ------------------------------------------------------------------ the scene */

interface Sheet {
  rx: number;
  ry: number;
  depth: number;
  p1: number;
  p2: number;
  p3: number;
  a0: number;
  b0: number;
  c0: number;
  wa: number;
  wb: number;
  spin: number;
  rank: number;
  score: number;
  face: number;
  mark: number;
  jit: number;
  tilt: number;
  // This frame
  x: number;
  y: number;
  sc: number;
  a: number;
  b: number;
  c: number;
  set: number;
  flash: number;
}

const clamp01 = (n: number) => Math.min(1, Math.max(0, n));
const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const smooth = (t: number) => {
  const c = clamp01(t);
  return c * c * (3 - 2 * c);
};
const wrap = (x: number) => x - Math.PI * 2 * Math.round(x / (Math.PI * 2));

export function LandingSwarm() {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    const host = canvas?.parentElement;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !host || !ctx) return;
    const reduced = prefersReducedMotion();
    const quiet = host.querySelector<HTMLElement>("[data-swarm-quiet]");
    const caption = host.querySelector<HTMLElement>("[data-swarm-caption]");

    let w = 0;
    let h = 0;
    let dpr = 1;
    let unit = 1;
    let sheets: Sheet[] = [];
    let faces: (Face | null)[] = [];
    let anchorX = 0;
    let anchorY = 0;
    let vanishX = 0;
    let vanishY = 0;
    let zone = { l: -1, t: -1, r: -1, b: -1 };

    // The top of the ranking is seen large, so those pages are painted finer than the rest
    const paint = () => {
      faces = PEOPLE.map((_, i) => paintFace(i, i < TOP_SCORES.length ? 2.4 : 1.5));
    };

    const seed = (n: number) => {
      let state = 20261201;
      const rand = () => {
        state = (state * 1664525 + 1013904223) >>> 0;
        return state / 4294967296;
      };
      const ranks = Array.from({ length: n }, (_, i) => i);
      for (let i = n - 1; i > 0; i--) {
        const j = Math.floor(rand() * (i + 1));
        [ranks[i], ranks[j]] = [ranks[j]!, ranks[i]!];
      }
      const top = TOP_SCORES.length;
      sheets = ranks.map((rank) => ({
        rx: rand() * 2 - 1,
        ry: rand() * 2 - 1,
        depth: 0.28 + Math.pow(rand(), 1.6) * 0.78,
        p1: rand() * 6.28,
        p2: rand() * 6.28,
        p3: rand() * 6.28,
        a0: rand() * 6.28,
        b0: rand() * 6.28,
        c0: (rand() - 0.5) * 1.2,
        wa: (0.14 + rand() * 0.34) * (rand() < 0.5 ? -1 : 1),
        wb: (0.1 + rand() * 0.26) * (rand() < 0.5 ? -1 : 1),
        spin: rand() * 40,
        rank,
        score: rank < top ? TOP_SCORES[rank]! : Math.max(31, 80 - Math.floor(((rank - top) * 49) / Math.max(1, n - top))),
        // The best eight are themselves; everyone else is one of the other sample people
        face: rank < top ? rank : top + ((rank - top) % (PEOPLE.length - top)),
        mark: rank < 3 || rand() < 0.5 ? Math.floor(rand() * 4) : -1,
        jit: rand(),
        tilt: rank === 0 ? 0 : (rand() - 0.5) * 0.05,
        x: 0,
        y: 0,
        sc: 0,
        a: 0,
        b: 0,
        c: 0,
        set: 0,
        flash: 0,
      }));
    };

    const layout = () => {
      w = host.clientWidth;
      h = host.clientHeight;
      if (!w || !h) return;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      unit = Math.min(1.3, Math.max(0.62, Math.min(w / 1280, h / 800)));
      const box = host.getBoundingClientRect();
      const q = quiet?.getBoundingClientRect();
      zone = q ? { l: q.left - box.left, t: q.top - box.top, r: q.right - box.left, b: q.bottom - box.top } : { l: -1, t: -1, r: -1, b: -1 };
      const cardH = H * unit;
      if (w < 1024) {
        // Copy on top, the ranked line under it
        anchorX = w * 0.38;
        anchorY = Math.max(zone.b + cardH * 0.6 + 40, h - cardH / 2 - 88);
        vanishX = w * 1.12;
        vanishY = zone.b + 24;
      } else {
        anchorX = w * 0.66;
        anchorY = h * 0.64;
        vanishX = w;
        vanishY = h * 0.04;
      }
      const n = Math.min(110, Math.max(48, Math.round((w * h) / 14000)));
      if (n !== sheets.length) seed(n);
    };

    const pointer = { cx: 0, cy: 0, at: -1e9, x: 0, y: 0, k: 0, mx: 0, my: 0 };
    const onMove = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      pointer.cx = e.clientX;
      pointer.cy = e.clientY;
      pointer.at = performance.now();
    };

    let time = 0;
    let said = "";
    const say = (text: string) => {
      if (caption && text !== said) caption.textContent = said = text;
    };

    const frame = (dt: number, now: number) => {
      const n = sheets.length;
      if (!n || !w || !h) return;
      const step = dt * PACE;
      time += step;
      const t = time % LOOP;
      const readSpan = T_RANK - 0.3 - T_READ;
      const readP = clamp01((t - T_READ) / readSpan);
      const scanX = -0.1 * w + readP * 1.2 * w;
      const scanning = t > T_READ && readP < 1;

      if (t < T_READ || t >= T_RELEASE) say(`${n} CVs in the inbox`);
      else if (scanning) say(`Reading ${Math.min(n, Math.round(readP * n))} of ${n}`);
      else if (t < T_HOLD) say(`Scoring against ${JOB}`);
      else say("Ranked, best match first");

      // Pointer, in the canvas's own coordinates
      const box = host.getBoundingClientRect();
      const px = pointer.cx - box.left;
      const py = pointer.cy - box.top;
      const near = now - pointer.at < 2500 && px >= 0 && px <= w && py >= 0 && py <= h;
      if (pointer.k < 0.01) {
        pointer.x = px;
        pointer.y = py;
      } else {
        pointer.x += (px - pointer.x) * 0.2;
        pointer.y += (py - pointer.y) * 0.2;
      }
      pointer.k += ((near ? 1 : 0) - pointer.k) * (1 - Math.exp(-dt / 0.25));
      pointer.mx += ((near ? (px / w - 0.5) * 2 : 0) - pointer.mx) * (1 - Math.exp(-dt / 0.5));
      pointer.my += ((near ? (py / h - 0.5) * 2 : 0) - pointer.my) * (1 - Math.exp(-dt / 0.5));
      const reach = 150 * unit + 70;

      for (const s of sheets) {
        // In the pile: adrift
        const cx = w / 2 + s.rx * w * 0.56 + Math.sin(time * 0.21 * TUMBLE + s.p1) * 40 * unit;
        const cy = h / 2 + s.ry * h * 0.56 + Math.cos(time * 0.17 * TUMBLE + s.p2) * 34 * unit;
        // Read: the moment the beam reaches this sheet
        const pass = T_READ + ((cx / w + 0.1) / 1.2) * readSpan;
        const read = t < T_READ ? 0 : ease(clamp01((t - pass) / 0.45));
        const go = ease(clamp01((t - T_RANK - Math.min(s.rank * 0.012, 1.4)) / 1.2));
        const back = ease(clamp01((t - T_RELEASE - s.jit * 0.55) / 1.3));
        const placed = go * (1 - back);
        const set = Math.max(read, go) * (1 - back);
        if (set === 0) s.spin += step * TUMBLE;
        s.flash = t >= pass && t < pass + 0.5 && t < T_RANK ? 1 - (t - pass) / 0.5 : 0;

        // In the line: each place is the same share smaller than the one before, towards one vanishing point, so
        // every header stays clear of the card in front
        const far = Math.pow(0.915, s.rank);
        const tx = anchorX + (vanishX - anchorX) * (1 - far);
        const ty = anchorY + (vanishY - anchorY) * (1 - far) + Math.sin(time * 1.1 + s.rank * 0.5) * 2.5 * unit;

        let x = cx + (tx - cx) * placed;
        let y = cy + (ty - cy) * placed - Math.sin(placed * Math.PI) * 70 * unit;
        const sc = s.depth + (far - s.depth) * placed;
        x += pointer.mx * (1 - sc) * 30;
        y += pointer.my * (1 - sc) * 20;
        if (pointer.k > 0.01 && placed < 1) {
          const dx = x - pointer.x;
          const dy = y - pointer.y;
          const dist = Math.hypot(dx, dy) || 1;
          if (dist < reach) {
            const push = Math.pow(1 - dist / reach, 2) * 80 * unit * pointer.k * (1 - placed);
            x += (dx / dist) * push;
            y += (dy / dist) * push;
          }
        }
        s.x = x;
        s.y = y;
        s.sc = sc;
        s.a = wrap(s.a0 + s.spin * s.wa) * (1 - set);
        s.b = wrap(s.b0 + s.spin * s.wb) * (1 - set);
        s.c = (s.c0 + Math.sin(time * 0.3 + s.p3) * 0.35) * (1 - set) + s.tilt * set;
        s.set = set;
      }
      sheets.sort((p, q2) => p.sc - q2.sc);

      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.textBaseline = "middle";
      ctx.imageSmoothingQuality = "high";
      for (const s of sheets) {
        const fog = clamp01((s.sc - 0.16) / 0.5);
        if (fog < 0.03) continue;
        // Dimmed behind the copy
        const dx = Math.max(zone.l - s.x, 0, s.x - zone.r);
        const dy = Math.max(zone.t - s.y, 0, s.y - zone.b);
        const vis = Math.pow(fog, 0.9) * (0.12 + 0.88 * smooth(Math.hypot(dx, dy) / (200 * unit)));

        const ca = Math.cos(s.a);
        const sa = Math.sin(s.a);
        const cb = Math.cos(s.b);
        const sb = Math.sin(s.b);
        const cc = Math.cos(s.c);
        const sn = Math.sin(s.c);
        const ux = cc * ca + sn * sb * sa;
        const uy = sn * cb;
        const vx = -sn * ca + cc * sb * sa;
        const vy = cc * cb;
        const facing = ux * vy - uy * vx;
        const k = s.sc * unit * dpr;
        ctx.setTransform(ux * k, uy * k, vx * k, vy * k, s.x * dpr, s.y * dpr);

        // How much of the sheet's own colour is left after its angle to the light, the distance and the dimming
        const keep = (0.6 + 0.4 * Math.abs(facing)) * vis;
        const size = s.sc * unit;
        const face = facing > 0.08 && size >= 0.2 ? faces[s.face] : null;
        if (!face) {
          // The back of a sheet, or one too far away to read: plain paper
          const tone = facing > 0 ? PAPER : BACK;
          ctx.fillStyle = `rgb(${Math.round(BG[0]! + (tone[0]! - BG[0]!) * keep)},${Math.round(BG[1]! + (tone[1]! - BG[1]!) * keep)},${Math.round(BG[2]! + (tone[2]! - BG[2]!) * keep)})`;
          ctx.fillRect(-W / 2, -H / 2, W, H);
        } else {
          ctx.drawImage(face.page, -W / 2, -H / 2, W, H);
          const mark = s.mark >= 0 && s.set > 0 ? face.marks[s.mark] : undefined;
          if (mark) {
            // The line that earned the score, marked: multiplied in, so the text under it stays dark
            ctx.globalCompositeOperation = "multiply";
            ctx.fillStyle = "rgb(253,224,71)";
            ctx.fillRect(mark.x - W / 2, mark.y - H / 2, mark.w * s.set, mark.h);
            ctx.globalCompositeOperation = "source-over";
          }
          // The score appears once the sheet has been read
          if (s.set > 0.5 && size > 0.3) {
            ctx.textAlign = "right";
            ctx.font = `600 16px ${MONO}`;
            ctx.fillStyle = s.score >= 80 ? "#0a6b61" : "#8a857a";
            ctx.fillText(String(s.score), 84, -107);
          }
          if (keep < 0.995) {
            ctx.fillStyle = `rgba(${BG[0]},${BG[1]},${BG[2]},${(1 - keep).toFixed(3)})`;
            ctx.fillRect(-W / 2, -H / 2, W, H);
          }
        }
        if (s.sc > 0.34) {
          ctx.strokeStyle = `rgba(0,0,0,${0.22 * vis})`;
          ctx.lineWidth = 1;
          ctx.strokeRect(-W / 2, -H / 2, W, H);
        }
        if (face && (s.flash > 0 || (s.rank === 0 && s.set > 0.98 && t >= T_HOLD))) {
          ctx.strokeStyle = `rgba(47,196,178,${s.flash > 0 ? s.flash * vis : 0.9})`;
          ctx.lineWidth = 2 / Math.max(0.3, size);
          ctx.strokeRect(-W / 2, -H / 2, W, H);
        }
      }

      if (scanning) {
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        const fade = Math.min(1, readP * 12, (1 - readP) * 12);
        const trail = ctx.createLinearGradient(scanX - 220, 0, scanX, 0);
        trail.addColorStop(0, "rgba(47,196,178,0)");
        trail.addColorStop(1, `rgba(47,196,178,${0.16 * fade})`);
        ctx.fillStyle = trail;
        ctx.fillRect(scanX - 220, 0, 220, h);
        ctx.fillStyle = `rgba(47,196,178,${0.9 * fade})`;
        ctx.fillRect(scanX - 0.75, 0, 1.5, h);
      }
    };

    /** The still frame: everything in its ranked place. */
    const still = () => {
      time = T_HOLD + 2;
      frame(0, performance.now());
    };

    let raf = 0;
    let last = 0;
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      frame(dt, now);
    };
    const start = () => {
      if (raf) return;
      last = performance.now();
      raf = requestAnimationFrame(tick);
    };
    const stop = () => {
      cancelAnimationFrame(raf);
      raf = 0;
    };

    paint();
    layout();
    if (reduced) still();
    else frame(0, performance.now());
    const ro = new ResizeObserver(() => {
      layout();
      if (reduced) still();
    });
    ro.observe(host);
    // The pages are painted again once the site's own fonts have arrived, so no CV keeps a fallback typeface
    let alive = true;
    const fonts = document.fonts;
    if (fonts) {
      Promise.all([fonts.load(`500 12px ${SANS}`), fonts.load(`600 12px ${MONO}`), fonts.ready])
        .then(() => {
          if (!alive) return;
          paint();
          if (reduced) still();
        })
        .catch(() => undefined);
    }

    let io: IntersectionObserver | undefined;
    if (!reduced) {
      window.addEventListener("pointermove", onMove, { passive: true });
      // Started right away; the observer then stops it whenever the hero is off screen
      start();
      io = new IntersectionObserver(([e]) => (e?.isIntersecting ? start() : stop()));
      io.observe(host);
    }

    return () => {
      alive = false;
      stop();
      ro.disconnect();
      io?.disconnect();
      window.removeEventListener("pointermove", onMove);
    };
  }, []);

  return <canvas ref={ref} className="lp-swarm" aria-hidden />;
}
