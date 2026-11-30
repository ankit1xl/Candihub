/* featureos:export-anywhere@1.0.1 */
/** The Candihub logo for the files that can carry one (PDF, Excel, HTML). The icon is the app's PNG; the wordmark is
 *  the app's SVG, drawn once to a PNG for PDF and Excel and inlined as SVG in HTML. Any piece that cannot be loaded
 *  falls back to the name set in type, so an export never fails over its logo. */

export const BRAND_NAME = "Candihub";
export const BRAND_NAVY = "#062653";
export const BRAND_TEAL = "#00AFAE";

export interface Brand {
  icon: Uint8Array | null; // PNG
  wordmark: { png: Uint8Array; width: number; height: number } | null;
  wordmarkSvg: string | null; // the SVG markup, for HTML
}

let source: (() => Promise<Brand>) | null = null;
let cached: Promise<Brand | null> | null = null;

/** Where the logo comes from (the worker fetches the app's files; tests read them from disk). */
export function setBrand(load: () => Promise<Brand>) {
  source = load;
  cached = null;
}

export function loadBrand(): Promise<Brand | null> {
  if (!source) return Promise.resolve(null);
  cached ??= source().catch(() => null);
  return cached;
}

/** The wordmark SVG as an inline element of the given height (HTML export). */
export function inlineWordmark(svg: string, height: number): string {
  const vb = /viewBox="0 0 ([\d.]+) ([\d.]+)"/.exec(svg);
  const width = vb ? Math.round((Number(vb[1]) / Number(vb[2])) * height) : height * 5;
  return svg
    .replace(/<\?xml[^>]*\?>\s*/, "")
    .replace(/\sxmlns="[^"]*"/, "") // inline SVG in HTML needs no namespace, and the file then names no outside address
    .replace(/<svg([^>]*?)\swidth="[^"]*"/, "<svg$1")
    .replace(/<svg([^>]*?)\sheight="[^"]*"/, "<svg$1")
    .replace(/<svg/, `<svg width="${width}" height="${height}" class="wordmark"`)
    .trim();
}

/** Draws the wordmark SVG (one path with a horizontal gradient) to a PNG, where the runtime has OffscreenCanvas. */
export async function renderWordmark(svg: string, height = 96): Promise<Brand["wordmark"]> {
  if (typeof OffscreenCanvas === "undefined" || typeof Path2D === "undefined") return null;
  const vb = /viewBox="0 0 ([\d.]+) ([\d.]+)"/.exec(svg);
  const d = /<path[^>]*\sd="([^"]+)"/.exec(svg);
  if (!vb || !d) return null;
  const [vw, vh] = [Number(vb[1]), Number(vb[2])];
  const scale = height / vh;
  const width = Math.ceil(vw * scale);
  const canvas = new OffscreenCanvas(width, height);
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.scale(scale, scale);
  const gradient = ctx.createLinearGradient(0, 0, vw, 0);
  const stops = [...svg.matchAll(/<stop[^>]*offset="([\d.]+)%"[^>]*stop-color="([^"]+)"/g)];
  if (stops.length) for (const [, at, colour] of stops) gradient.addColorStop(Number(at) / 100, colour!);
  else gradient.addColorStop(0, BRAND_NAVY);
  ctx.fillStyle = gradient;
  ctx.fill(new Path2D(d[1]!));
  const blob = await canvas.convertToBlob({ type: "image/png" });
  return { png: new Uint8Array(await blob.arrayBuffer()), width, height };
}

export function base64(bytes: Uint8Array): string {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
