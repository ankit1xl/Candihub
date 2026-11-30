/* featureos:export-anywhere@1.0.1 */
/** PDF with pdf-lib, A4. Every page carries the Candihub logo, the title, the filter summary and who exported it, the
 *  header row repeats, rows are banded, numbers and dates sit right, and the foot says "Page n of m". Landscape when
 *  the table is too wide for portrait.
 *
 *  Column widths: each column first gets what it cannot do without (its longest piece that must stay whole: a whole
 *  number, a word, an e-mail half); the rest of the width goes, slice by slice, to the column where it saves the most
 *  lines. When even the minimums do not fit, only the widest columns give way, so short values never break.
 *  Text is Liberation Sans (embedded, subset), so accents survive. */
import type { Column, Dataset, ExportOptions } from "../types";
import { alignRight, asText, readableDate } from "../values";
import { BRAND_NAME, loadBrand } from "../brand";

export interface PdfFonts {
  regular: Uint8Array;
  bold: Uint8Array;
}

let fontSource: (() => Promise<PdfFonts>) | null = null;
/** Where the font files come from (the worker fetches them; tests read them from disk). */
export function setPdfFonts(load: () => Promise<PdfFonts>) {
  fontSource = load;
}

const A4: [number, number] = [595.28, 841.89];
const A3: [number, number] = [841.89, 1190.55];
const MARGIN = 34;
const SIZES = [8.5, 7.5, 6.5]; // the type steps down before columns get too narrow to read
const PAD_X = 4.5;
const PAD_Y = 4;
const MAX_COL = 280;
const MIN_COL = 28;
const MAX_PIECE = 64; // a piece wider than this may still break by characters
const SHORT_WORD = 46; // a word up to this wide never breaks inside itself (Completed, hr@1xl.com)
const lineFor = (size: number) => Math.round(size * 1.32 * 10) / 10;
const CELL_PAD = PAD_X * 2 + 1;

type Font = { widthOfTextAtSize(t: string, s: number): number };

/** A word cut where a line may break inside it: after @ / - _ : ; , (an e-mail breaks after the @, a path after a /). */
export function pieces(word: string): string[] {
  return word.split(/(?<=[@/\-_:;,])/).filter(Boolean);
}

/** Text wrapped to a width: between words first, then at the break points inside a long word, characters last. */
export function wrap(text: string, font: Font, size: number, width: number): string[] {
  const fits = (s: string) => font.widthOfTextAtSize(s, size) <= width;
  const out: string[] = [];
  for (const para of text.replace(/\t/g, " ").split(/\r?\n/)) {
    let line = "";
    for (const word of para.split(/ +/).filter(Boolean)) {
      const joined = line ? `${line} ${word}` : word;
      if (fits(joined)) {
        line = joined;
        continue;
      }
      if (fits(word)) {
        out.push(line);
        line = word;
        continue;
      }
      pieces(word).forEach((p, k) => {
        const glue = k === 0 && line ? " " : "";
        if (fits(line + glue + p)) {
          line += glue + p;
          return;
        }
        if (line) out.push(line);
        line = "";
        if (fits(p)) {
          line = p;
          return;
        }
        for (const ch of p) {
          if (line && !fits(line + ch)) {
            out.push(line);
            line = "";
          }
          line += ch;
        }
      });
    }
    out.push(line);
  }
  return out.length ? out : [""];
}

/** How tall the sampled rows are at these widths, in lines: a row is as tall as its tallest cell. Each value is the
 *  widths of its own lines (a value with line breaks keeps them). The cells' own line counts are added at a fifth of
 *  the weight, so width still goes to a long column when another column ties it for the tallest cell. */
export function tableLines(cols: { lengths: number[][] }[], widths: number[], pad: number): number {
  const rows = cols[0]?.lengths.length ?? 0;
  let total = 0;
  for (let r = 0; r < rows; r++) {
    let tallest = 1;
    let all = 0;
    for (let c = 0; c < cols.length; c++) {
      const inner = Math.max(1, widths[c]! - pad);
      let n = 0;
      for (const w of cols[c]!.lengths[r]!) n += Math.max(1, Math.ceil(w / inner));
      tallest = Math.max(tallest, n);
      all += n;
    }
    total += tallest + all / 5;
  }
  return total;
}

/** When the minimums are wider than the page, the widest give way first: every minimum above a common ceiling is cut
 *  to it, so a status, a date or an ID keeps its width and only long values break inside a word. */
export function capLeast(least: number[], usable: number, floor = MIN_COL): number[] {
  const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
  if (sum(least) <= usable) return least;
  if (floor * least.length >= usable) return least.map(() => usable / least.length);
  let lo = floor;
  let hi = Math.max(...least);
  for (let i = 0; i < 40; i++) {
    const mid = (lo + hi) / 2;
    if (sum(least.map((l) => Math.min(l, mid))) > usable) hi = mid;
    else lo = mid;
  }
  return least.map((l) => Math.min(l, lo));
}

/** Widths that fit the page and keep rows short. Every column first gets its minimum; then the room left is handed out
 *  a slice at a time to the column whose extra width saves the most lines across the sampled rows. */
export function fitColumns(cols: { natural: number; least: number; lengths: number[][] }[], usable: number, pad: number): number[] {
  const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
  const natural = cols.map((c) => c.natural);
  const least = capLeast(cols.map((c) => c.least), usable);
  if (sum(natural) <= usable) {
    const spare = usable - sum(natural);
    return natural.map((w) => w + (spare * w) / sum(natural));
  }
  const widths = least.slice();
  const height = (ws: number[]) => tableLines(cols, ws, pad);
  let room = usable - sum(widths);
  const slice = Math.max(4, room / 60);
  let current = height(widths);
  while (room > 0.5) {
    const step = Math.min(slice, room);
    let best = -1;
    let bestHeight = current;
    for (let c = 0; c < widths.length; c++) {
      if (widths[c]! >= natural[c]!) continue;
      const trial = widths.slice();
      trial[c] = Math.min(natural[c]!, trial[c]! + step);
      const h = height(trial);
      if (h < bestHeight) {
        bestHeight = h;
        best = c;
      }
    }
    if (best < 0) break; // no single slice shortens a row any more
    const gained = Math.min(natural[best]!, widths[best]! + step) - widths[best]!;
    widths[best]! += gained;
    room -= gained;
    current = bestHeight;
  }
  // What is left goes to the columns that still want more, in proportion, then to all of them
  if (room > 0.5) {
    const want = natural.map((w, i) => Math.max(0, w - widths[i]!));
    const totalWant = sum(want);
    if (totalWant > 0) widths.forEach((_, i) => (widths[i]! += Math.min(want[i]!, (room * want[i]!) / totalWant)));
    const left = usable - sum(widths);
    const base = sum(widths);
    if (left > 0.5) widths.forEach((w, i) => (widths[i] = w + (left * w) / base));
  }
  return widths;
}

export async function pdf(ds: Dataset, opts: ExportOptions): Promise<Uint8Array> {
  const { PDFDocument, rgb } = await import("pdf-lib");
  const fontkit = (await import("@pdf-lib/fontkit")).default;
  if (!fontSource) throw new Error("PDF fonts are not set up");
  const fonts = await fontSource();
  const doc = await PDFDocument.create();
  doc.registerFontkit(fontkit);
  const regular = await doc.embedFont(fonts.regular, { subset: true });
  const bold = await doc.embedFont(fonts.bold, { subset: true });
  const tz = ds.summary.timezone;

  // Colours: neutral ink and hairlines, the brand teal for the one rule under the logo
  const ink = rgb(0.067, 0.078, 0.098);
  const muted = rgb(0.36, 0.38, 0.42);
  const hair = rgb(0.886, 0.894, 0.91);
  const headRule = rgb(0.76, 0.78, 0.81);
  const headBg = rgb(0.937, 0.953, 0.961);
  const band = rgb(0.976, 0.98, 0.984);
  const teal = rgb(0, 0.686, 0.682);
  const navy = rgb(0.024, 0.149, 0.325);

  doc.setTitle(`${ds.source.name} · ${BRAND_NAME}`);
  doc.setAuthor(ds.summary.exportedBy);
  doc.setSubject(`${ds.summary.scope} · ${ds.summary.rows} row${ds.summary.rows === 1 ? "" : "s"}`);
  doc.setCreator(BRAND_NAME);
  doc.setProducer(BRAND_NAME);
  doc.setCreationDate(new Date(ds.summary.generatedAt));

  const brand = await loadBrand();
  const icon = brand?.icon ? await doc.embedPng(brand.icon).catch(() => null) : null;
  const wordmark = brand?.wordmark ? await doc.embedPng(brand.wordmark.png).catch(() => null) : null;

  // A PDF is read, not parsed: the time zone is printed once at the top, so ISO dates drop the "T" and the offset
  const dateText = (v: string) => readableDate(v, opts.dateFormat, tz);
  const cells = ds.rows.map((r) => ds.columns.map((c, i) => {
    const v = r[i] ?? null;
    return c.type === "datetime" && typeof v === "string" ? dateText(v) : asText(v, c, opts.dateFormat, tz);
  }));
  const sample = cells.slice(0, 400);
  const portraitWidth = A4[0] - MARGIN * 2;

  /** Per column: the width it would like (its longest line) and the least it can take without breaking what must
   *  stay whole. Numbers, IDs and yes/no never wrap; a date wraps between the day and the time; text wraps between
   *  words and, inside a long word, after @ / - _ : ; , */
  const words = (t: string) => t.split(/\s+/).filter(Boolean);
  const measure = (size: number) => ds.columns.map((c, i) => {
    let natural = bold.widthOfTextAtSize(c.label, size);
    let least = Math.max(0, ...words(c.label).map((w) => Math.min(MAX_PIECE, bold.widthOfTextAtSize(w, size))));
    const solid = c.type !== "text" && c.type !== "list" && c.type !== "datetime";
    const unbreakable = (l: string) => {
      if (solid) return regular.widthOfTextAtSize(l, size);
      // a short word stays whole (hr@1xl.com, Completed); only a long one may break at its break points
      const parts = c.type === "datetime" ? words(l) : words(l).flatMap((w) => (regular.widthOfTextAtSize(w, size) <= SHORT_WORD ? [w] : pieces(w)));
      return Math.min(MAX_PIECE, Math.max(0, ...parts.map((x) => regular.widthOfTextAtSize(x, size))));
    };
    const lengths: number[][] = []; // the widths of each sampled value's lines, for the row-height estimate
    sample.forEach((row, r) => {
      const lines = row[i]!.split(/\r?\n/).map((l) => {
        least = Math.max(least, unbreakable(l));
        return regular.widthOfTextAtSize(l, size);
      });
      natural = Math.max(natural, ...lines);
      if (r < 150) lengths.push(lines); // enough rows to judge the layout, few enough to stay quick
    });
    const lo = Math.max(MIN_COL, Math.min(MAX_COL, least + CELL_PAD));
    return { natural: Math.max(lo, Math.min(MAX_COL, natural + CELL_PAD)), least: lo, lengths };
  });

  const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
  const first = measure(SIZES[0]!);
  const landscape = opts.orientation === "landscape" || (opts.orientation === "auto" && sum(first.map((x) => x.natural)) > portraitWidth);
  // The type size: the largest whose minimums fit side by side, one step smaller when that makes a table of long text
  // more than a quarter shorter, and the smallest (with the widest columns giving way) when nothing fits
  const plansFor = (usable: number) => {
    const plan = (sz: number, m = measure(sz)) => {
      const ws = fitColumns(m, usable, CELL_PAD);
      return { size: sz, widths: ws, fits: sum(m.map((x) => x.least)) <= usable, height: tableLines(m, ws, CELL_PAD) * lineFor(sz) };
    };
    return [plan(SIZES[0]!, first), plan(SIZES[1]!), plan(SIZES[2]!)];
  };
  // The paper: A4, turned to landscape when the table is too wide for portrait; a table that is too wide for A4
  // landscape at a readable size (8.5 or 7.5pt) moves to A3 landscape, which prints on A4 with "fit to page"
  let [pw, ph] = landscape ? [A4[1], A4[0]] : A4;
  let plans = plansFor(pw - MARGIN * 2);
  if (landscape && !plans[0]!.fits && !plans[1]!.fits) {
    [pw, ph] = [A3[1], A3[0]];
    plans = plansFor(pw - MARGIN * 2);
  }
  const usable = pw - MARGIN * 2;
  let chosen = plans.find((p) => p.fits) ?? plans[plans.length - 1]!;
  const next = plans[plans.indexOf(chosen) + 1];
  if (chosen.fits && next?.fits && next.height < chosen.height * 0.75) chosen = next;
  const SIZE = chosen.size;
  const LINE = lineFor(SIZE);
  const widths = chosen.widths;

  // The block at the top of every page: logo, teal rule, title, the summary
  const title = ds.source.name;
  const meta: string[] = [];
  if (opts.cover) {
    const s = ds.summary;
    const filters = s.filters.length ? s.filters.map((f) => `${f.label}: ${f.value}`).join(" · ") : "No filters";
    meta.push(`${s.scope} · ${filters} · Sorted: ${s.sort} · ${s.rows} row${s.rows === 1 ? "" : "s"}`);
  }
  meta.push(`Exported by ${ds.summary.exportedBy} on ${dateText(ds.summary.generatedAt)} (${tz})`);
  const metaLines = meta.flatMap((m) => wrap(m, regular, 8, usable));
  const BRAND_ROW = 30;
  const topBlock = BRAND_ROW + 22 + metaLines.length * 10.5 + 8;
  const FOOT = 18;

  const headLines = ds.columns.map((c, i) => wrap(c.label, bold, SIZE, widths[i]! - PAD_X * 2));
  const headHeight = Math.max(...headLines.map((l) => l.length), 1) * LINE + PAD_Y * 2;

  const drawBrand = (page: ReturnType<typeof doc.addPage>, top: number) => {
    let x = MARGIN;
    if (icon) {
      page.drawImage(icon, { x, y: top - 20, width: 20, height: 20 });
      x += 26;
    }
    if (wordmark && brand?.wordmark) {
      const h = 13;
      page.drawImage(wordmark, { x, y: top - 16.5, width: (brand.wordmark.width / brand.wordmark.height) * h, height: h });
    } else page.drawText(BRAND_NAME, { x, y: top - 15, size: 13, font: bold, color: navy });
    page.drawLine({ start: { x: MARGIN, y: top - BRAND_ROW + 3 }, end: { x: MARGIN + usable, y: top - BRAND_ROW + 3 }, thickness: 1.2, color: teal });
  };

  const pages: ReturnType<typeof doc.addPage>[] = [];
  let page = doc.addPage([pw, ph]);
  let y = 0;
  const startPage = () => {
    page = pages.length ? doc.addPage([pw, ph]) : page;
    pages.push(page);
    y = ph - MARGIN;
    drawBrand(page, y);
    y -= BRAND_ROW;
    page.drawText(title, { x: MARGIN, y: y - 15, size: 14, font: bold, color: ink });
    y -= 22;
    for (const m of metaLines) {
      page.drawText(m, { x: MARGIN, y: y - 8, size: 8, font: regular, color: muted });
      y -= 10.5;
    }
    y -= 8;
    // header row
    page.drawRectangle({ x: MARGIN, y: y - headHeight, width: usable, height: headHeight, color: headBg });
    let x = MARGIN;
    ds.columns.forEach((c, i) => {
      headLines[i]!.forEach((l, k) => {
        const w = bold.widthOfTextAtSize(l, SIZE);
        const tx = alignRight(c) ? x + widths[i]! - PAD_X - w : x + PAD_X;
        page.drawText(l, { x: tx, y: y - PAD_Y - (k + 1) * LINE + 2.2, size: SIZE, font: bold, color: ink });
      });
      x += widths[i]!;
    });
    y -= headHeight;
    page.drawLine({ start: { x: MARGIN, y }, end: { x: MARGIN + usable, y }, thickness: 0.8, color: headRule });
  };
  startPage();
  const bottom = MARGIN + 6;
  const fullPage = ph - MARGIN * 2 - topBlock - headHeight - 6;

  const drawLines = (lines: string[][], from: number, count: number, banded: boolean) => {
    const h = count * LINE + PAD_Y * 2;
    if (banded) page.drawRectangle({ x: MARGIN, y: y - h, width: usable, height: h, color: band });
    let x = MARGIN;
    ds.columns.forEach((c: Column, i) => {
      lines[i]!.slice(from, from + count).forEach((l, k) => {
        const w = regular.widthOfTextAtSize(l, SIZE);
        const tx = alignRight(c) ? x + widths[i]! - PAD_X - w : x + PAD_X;
        page.drawText(l, { x: tx, y: y - PAD_Y - (k + 1) * LINE + 2.2, size: SIZE, font: regular, color: ink });
      });
      x += widths[i]!;
    });
    y -= h;
    page.drawLine({ start: { x: MARGIN, y }, end: { x: MARGIN + usable, y }, thickness: 0.4, color: hair });
  };

  cells.forEach((row, index) => {
    const lines = ds.columns.map((_, i) => wrap(row[i]!, regular, SIZE, widths[i]! - PAD_X * 2));
    const n = Math.max(...lines.map((l) => l.length), 1);
    let done = 0;
    while (done < n) {
      const fit = Math.floor((y - bottom - PAD_Y * 2) / LINE);
      if (fit < 1 || (done === 0 && fit < n && n * LINE + PAD_Y * 2 <= fullPage)) {
        startPage(); // the row fits on a fresh page: move it whole rather than splitting it
        continue;
      }
      const take = Math.min(fit, n - done);
      drawLines(lines, done, take, index % 2 === 1);
      done += take;
    }
  });
  if (!cells.length) page.drawText("No rows match this export", { x: MARGIN + PAD_X, y: y - 16, size: 9, font: regular, color: muted });

  pages.forEach((p, i) => {
    const label = `Page ${i + 1} of ${pages.length}`;
    const fy = MARGIN - FOOT;
    p.drawText(label, { x: pw - MARGIN - regular.widthOfTextAtSize(label, 7.5), y: fy, size: 7.5, font: regular, color: muted });
    p.drawText(`${BRAND_NAME} · ${title}`, { x: MARGIN, y: fy, size: 7.5, font: regular, color: muted, maxWidth: usable - 90 });
  });
  return doc.save();
}
