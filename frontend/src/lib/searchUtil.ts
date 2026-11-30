/* featureos:global-header@1.0.0 */
/**
 * Global search in the browser: the same normalising and fixed ranking as the server (app/services/search.py), used
 * for the palette's pages and actions, which come from the app itself; and the first-match highlight.
 */

export interface SearchItem {
  id: string;
  module: string;
  type: string;
  title: string;
  sub: string;
  status: string;
  date: string;
  href: string;
}

export interface PaletteGroup {
  module: string;
  label: string;
  total: number;
  items: SearchItem[];
}

export interface PaletteResponse {
  groups: PaletteGroup[];
  total: number;
}

export interface FacetValue {
  value: string;
  count: number;
  label?: string;
}

export interface SearchPageResponse {
  items: SearchItem[];
  total: number;
  page: number;
  pageSize: number;
  facets: { module: FacetValue[]; type: FacetValue[]; status: FacetValue[] };
  withheld: number;
  applied: { module: string[]; type: string[]; status: string[] };
}

export interface SearchModule {
  module: string;
  label: string;
  icon: string;
}

export const MAX_QUERY = 200;
export const SCORE = { exact: 1000, prefix: 500, title: 200, sub: 100, words: 80 } as const;

function foldChar(ch: string): string {
  return ch.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

/** Lower-case, accents removed, whitespace collapsed: "  José  Fernández " -> "jose fernandez". */
export function normalize(value: string | null | undefined): string {
  return (value ?? "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
}

/** The fixed ranking: 1000 equals, 500 starts with, 200 title contains, 100 context contains, 80 every word. */
export function score(q: string, title: string, sub = "", ref = ""): number {
  const qn = normalize(q);
  if (!qn) return 0;
  const t = normalize(title);
  const s = normalize(sub);
  const qr = qn.replace(/^#+/, "").trim();
  const r = normalize(ref).replace(/^#+/, "");
  if ((qr && r === qr) || t === qn) return SCORE.exact;
  if ((qr && r && r.startsWith(qr)) || t.startsWith(qn)) return SCORE.prefix;
  if (t.includes(qn)) return SCORE.title;
  if (s.includes(qn)) return SCORE.sub;
  const words = qn.split(" ");
  if (words.length > 1 && words.every((w) => t.includes(w) || s.includes(w))) return SCORE.words;
  return 0;
}

/**
 * Where the query first matches `text`, ignoring case and accents: [before, match, after], or null.
 * Only the first match is marked.
 */
export function firstMatch(text: string, q: string): [string, string, string] | null {
  const qn = normalize(q);
  if (!qn || !text) return null;
  const chars = Array.from(text);
  let folded = "";
  const owner: number[] = []; // folded index -> index into chars
  chars.forEach((ch, i) => {
    const f = /\s/.test(ch) ? " " : foldChar(ch);
    for (let k = 0; k < f.length; k++) owner.push(i);
    folded += f;
  });
  const at = folded.indexOf(qn);
  if (at < 0) return null;
  const start = owner[at]!;
  const end = owner[at + qn.length - 1]! + 1;
  return [chars.slice(0, start).join(""), chars.slice(start, end).join(""), chars.slice(end).join("")];
}

export const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

/** Is the keyboard focus somewhere you type? ("/" opens search only when it is not.) */
export function typingInField(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  if (el.isContentEditable) return true;
  const tag = el.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") {
    const type = (el as HTMLInputElement).type;
    return !["checkbox", "radio", "button", "submit", "reset", "range", "color", "file"].includes(type);
  }
  return false;
}

/** "Alex Dev (User)" -> "AD": the first letter of the first two words, ignoring anything in brackets. */
export function initials(name: string | null | undefined, email?: string | null): string {
  const words = (name ?? "").replace(/\([^)]*\)|\[[^\]]*\]/g, " ").split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w));
  const out = words.slice(0, 2).map((w) => Array.from(w.match(/[\p{L}\p{N}]/u)![0])[0]!.toUpperCase()).join("");
  return out || (email?.[0]?.toUpperCase() ?? "?");
}

/** A name worth showing: null when it is missing or has no letters or digits (e.g. "..."), so "Signed in" shows. */
export function displayName(name: string | null | undefined): string | null {
  const n = (name ?? "").trim();
  return /[\p{L}\p{N}]/u.test(n) ? n : null;
}
