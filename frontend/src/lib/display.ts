/* featureos:global-header@1.0.0 */
/**
 * Display settings (the sliders button in the global header): theme, accent colour, custom colour, text size and
 * spacing. Saved per device in localStorage, applied to <html> before first paint by the inline script in
 * index.html (keep its accent table in step with ACCENTS; a test checks it) and live by `applyDisplay`.
 *
 * <html> gets data-theme / data-size / data-density, the project's own `dark` class, and the accent as
 * --acc-light / --acc-dark with the readable text colour for each (--acc-fg-light / --acc-fg-dark). index.css turns
 * those into --acc, --acc-ink, --acc-soft, --acc-line, --acc-fg and every brand token (--primary, --ring, ...).
 */

export type Theme = "light" | "dark";
export type Size = "s" | "m" | "l";
export type Density = "compact" | "default" | "roomy";

export const ACCENTS = [
  { name: "candihub", label: "Candihub teal", light: "#0c8276", dark: "#2fc4b2" },
  { name: "blue", label: "Blue", light: "#3d71d6", dark: "#7fa6ef" },
  { name: "indigo", label: "Indigo", light: "#7e62d2", dark: "#ab9beb" },
  { name: "violet", label: "Violet", light: "#9b58c0", dark: "#c295df" },
  { name: "fuchsia", label: "Fuchsia", light: "#b84c9a", dark: "#db8dc2" },
  { name: "rose", label: "Rose", light: "#c84769", dark: "#e88b9c" },
  { name: "coral", label: "Coral", light: "#c84d24", dark: "#e88f74" },
  { name: "amber", label: "Amber", light: "#a26900", dark: "#d49b4f" },
  { name: "citron", label: "Citron", light: "#7f7700", dark: "#afa94c" },
  { name: "lime", label: "Lime", light: "#37850a", dark: "#7eb46c" },
  { name: "emerald", label: "Emerald", light: "#008653", dark: "#5cb886" },
  { name: "teal", label: "Teal", light: "#008379", dark: "#2eb9ab" },
  { name: "cyan", label: "Cyan", light: "#008096", dark: "#30b5cf" },
] as const;

export type AccentName = (typeof ACCENTS)[number]["name"];

export interface Display {
  theme: Theme;
  accent: AccentName | "custom";
  custom: string | null; // "#1B57B3" when accent is "custom" (kept when switching back to a preset)
  size: Size;
  density: Density;
}

export const DEFAULT_DISPLAY: Display = { theme: "light", accent: "candihub", custom: null, size: "m", density: "default" };

export const KEYS = {
  display: "candihub.display",
  recentColours: "candihub.recentColours",
  recentSearches: "candihub.recentSearches",
  sidebarCollapsed: "candihub.sidebarCollapsed",
  sidebarWidth: "candihub.sidebarWidth",
} as const;
/** Keys of the old header, migrated once and removed. */
export const OLD_KEYS = { theme: "ats-theme", sidebar: "ats-sidebar" } as const;

export const SIZE_LABEL: Record<Size, string> = { s: "Small", m: "Medium", l: "Large" };
export const DENSITY_LABEL: Record<Density, string> = { compact: "Compact", default: "Default", roomy: "Roomy" };
/** The page behind the accent in each theme (the panel), for the readability check. */
export const PAGE_BG: Record<Theme, string> = { light: "#ffffff", dark: "#131315" };
const DARK_TEXT = "#0c0c0e";
const LIGHT_TEXT = "#ffffff";

/* ---------------------------------------------------------------- storage (private windows can refuse it) */
export const store = {
  get(key: string): string | null {
    try {
      return window.localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  set(key: string, value: string): void {
    try {
      window.localStorage.setItem(key, value);
    } catch {
      /* not saved; the choice still applies until the page closes */
    }
  },
  remove(key: string): void {
    try {
      window.localStorage.removeItem(key);
    } catch {
      /* ignore */
    }
  },
};

/* ---------------------------------------------------------------- colour maths */
const HEX_RE = /^#?[0-9a-fA-F]{6}$/;

/** "#1b57b3", "1B57B3" -> "#1B57B3"; anything else -> null. */
export function normalizeHex(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const v = value.trim();
  if (!HEX_RE.test(v)) return null;
  return `#${v.replace("#", "").toUpperCase()}`;
}

function rgb(hex: string): [number, number, number] {
  const h = hex.replace("#", "");
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}

function toHex(r: number, g: number, b: number): string {
  const c = (n: number) => Math.round(Math.min(255, Math.max(0, n))).toString(16).padStart(2, "0");
  return `#${c(r)}${c(g)}${c(b)}`.toUpperCase();
}

/** WCAG relative luminance. */
export function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** Text on the accent: white when it reads at least as well as the dark text, otherwise the dark text. */
export function readableText(accent: string): string {
  return contrast(LIGHT_TEXT, accent) >= contrast(DARK_TEXT, accent) ? LIGHT_TEXT : DARK_TEXT;
}

/** The ✓ on a picker swatch: dark on light colours, white on dark ones. */
export function tickColour(hex: string): "dark" | "light" {
  const [r, g, b] = rgb(hex);
  return (r * 299 + g * 587 + b * 114) / 1000 > 150 ? "dark" : "light";
}

/** Null when the colour reads on the page (3:1), otherwise the warning to show. */
export function readabilityWarning(hex: string, theme: Theme): string | null {
  if (contrast(hex, PAGE_BG[theme]) >= 3) return null;
  return theme === "light" ? "Hard to see on a light background. Try a darker one." : "Hard to see on a dark background. Try a lighter one.";
}

/** `pct` of `hex` mixed with `target` (sRGB), like CSS color-mix. */
export function mix(hex: string, target: string, pct: number): string {
  const a = rgb(hex);
  const b = rgb(target);
  const t = pct / 100;
  return toHex(a[0] * t + b[0] * (1 - t), a[1] * t + b[1] * (1 - t), a[2] * t + b[2] * (1 - t));
}

export interface Hsv {
  h: number; // 0-360
  s: number; // 0-100
  v: number; // 0-100
}

export function hexToHsv(hex: string): Hsv {
  const [r, g, b] = rgb(hex).map((x) => x / 255);
  const max = Math.max(r, g, b);
  const d = max - Math.min(r, g, b);
  let h = 0;
  if (d) {
    if (max === r) h = ((g - b) / d) % 6;
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h *= 60;
    if (h < 0) h += 360;
  }
  return { h, s: max ? (d / max) * 100 : 0, v: max * 100 };
}

export function hsvToHex({ h, s, v }: Hsv): string {
  const S = s / 100;
  const V = v / 100;
  const c = V * S;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = V - c;
  const [r, g, b] = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x];
  return toHex((r + m) * 255, (g + m) * 255, (b + m) * 255);
}

/* ---------------------------------------------------------------- the picker's swatches */
const GREYS = ["#111111", "#3A3A3A", "#666666", "#999999", "#C4C4C4", "#E6E6E6", "#F5F5F5", "#FFFFFF"];
const HUES = ["#E53935", "#FB8C00", "#FDD835", "#43A047", "#00897B", "#1E88E5", "#5E35B1", "#D81B60"];
const PASTELS = ["#F0ABFC", "#A5F3FC", "#FDE68A", "#BBF7D0", "#FECACA", "#C7D2FE", "#E9D5FF", "#FED7AA"];

/** Rows of 8: greys, hues, hues 75% / 45% toward white, 30% / 55% toward black; `more` adds three rows. */
export function pickerRows(more: boolean): string[][] {
  const rows = [
    GREYS,
    HUES,
    HUES.map((h) => mix(h, "#FFFFFF", 25)), // 75% toward white
    HUES.map((h) => mix(h, "#FFFFFF", 55)), // 45% toward white
    HUES.map((h) => mix(h, "#000000", 70)), // 30% toward black
    HUES.map((h) => mix(h, "#000000", 45)), // 55% toward black
  ];
  if (more) rows.push(HUES.map((h) => mix(h, "#FFFFFF", 10)), HUES.map((h) => mix(h, "#000000", 25)), PASTELS);
  return rows;
}

/* ---------------------------------------------------------------- reading, saving, applying */
const THEMES: Theme[] = ["light", "dark"];
const SIZES: Size[] = ["s", "m", "l"];
const DENSITIES: Density[] = ["compact", "default", "roomy"];
const ACCENT_NAMES = ACCENTS.map((a) => a.name) as string[];

function systemTheme(): Theme {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  } catch {
    return "light";
  }
}

/** Every field checked against its allowed set; anything unknown falls back to its default. */
export function parseDisplay(raw: unknown, fallbackTheme: Theme = DEFAULT_DISPLAY.theme): Display {
  const o = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const custom = normalizeHex(o.custom);
  let accent: Display["accent"] = ACCENT_NAMES.includes(o.accent as string) ? (o.accent as AccentName) : DEFAULT_DISPLAY.accent;
  if (o.accent === "custom") accent = custom ? "custom" : DEFAULT_DISPLAY.accent;
  return {
    theme: THEMES.includes(o.theme as Theme) ? (o.theme as Theme) : fallbackTheme,
    accent,
    custom,
    size: SIZES.includes(o.size as Size) ? (o.size as Size) : DEFAULT_DISPLAY.size,
    density: DENSITIES.includes(o.density as Density) ? (o.density as Density) : DEFAULT_DISPLAY.density,
  };
}

/** The saved choice; on the first visit after this header shipped, the old dark-mode key is moved across. */
export function loadDisplay(): Display {
  const saved = store.get(KEYS.display);
  if (saved !== null) {
    try {
      return parseDisplay(JSON.parse(saved));
    } catch {
      return parseDisplay(null, systemTheme());
    }
  }
  const old = store.get(OLD_KEYS.theme);
  const theme: Theme = old === "dark" ? "dark" : old === "light" ? "light" : systemTheme();
  const d = { ...DEFAULT_DISPLAY, theme };
  if (old !== null) {
    saveDisplay(d);
    store.remove(OLD_KEYS.theme);
  }
  return d;
}

export function saveDisplay(d: Display): void {
  store.set(KEYS.display, JSON.stringify({ theme: d.theme, accent: d.accent, custom: d.custom, size: d.size, density: d.density }));
}

export function accentPair(d: Pick<Display, "accent" | "custom">): { light: string; dark: string } {
  if (d.accent === "custom" && d.custom) return { light: d.custom, dark: d.custom };
  const a = ACCENTS.find((x) => x.name === d.accent) ?? ACCENTS[0];
  return { light: a.light, dark: a.dark };
}

/** The accent in use for a theme (the preset's value for that theme, or the custom colour). */
export function accentFor(d: Pick<Display, "accent" | "custom">, theme: Theme): string {
  return normalizeHex(accentPair(d)[theme])!;
}

export function accentLabel(d: Pick<Display, "accent" | "custom">): string {
  if (d.accent === "custom" && d.custom) return `Custom ${d.custom}`;
  return (ACCENTS.find((x) => x.name === d.accent) ?? ACCENTS[0]).label;
}

export function applyDisplay(d: Display, root: HTMLElement = document.documentElement): void {
  const { light, dark } = accentPair(d);
  root.dataset.theme = d.theme;
  root.dataset.size = d.size;
  root.dataset.density = d.density;
  root.classList.toggle("dark", d.theme === "dark");
  root.style.setProperty("--acc-light", light);
  root.style.setProperty("--acc-dark", dark);
  root.style.setProperty("--acc-fg-light", readableText(light));
  root.style.setProperty("--acc-fg-dark", readableText(dark));
  root.style.colorScheme = d.theme;
}

/* ---------------------------------------------------------------- sidebar */
export function loadSidebarCollapsed(): boolean {
  const v = store.get(KEYS.sidebarCollapsed);
  if (v !== null) return v === "true";
  const old = store.get(OLD_KEYS.sidebar);
  if (old === null) return false;
  const collapsed = old === "collapsed";
  store.set(KEYS.sidebarCollapsed, String(collapsed));
  store.remove(OLD_KEYS.sidebar);
  return collapsed;
}

export function saveSidebarCollapsed(collapsed: boolean): void {
  store.set(KEYS.sidebarCollapsed, String(collapsed));
}

/**
 * The sidebar's width when open, set by dragging its edge. Kept in rem, so it grows with the Text size setting like
 * the rest of the app. Below SIDEBAR_SNAP while dragging, the sidebar folds into the icon rail.
 */
export const SIDEBAR = { min: 12.5, default: 15.75, max: 25, rail: 4.25, snap: 9 } as const; // rem: 200 / 252 / 400 / 68 / 144px

export function clampSidebarWidth(rem: number): number {
  if (!Number.isFinite(rem)) return SIDEBAR.default;
  return Math.round(Math.min(SIDEBAR.max, Math.max(SIDEBAR.min, rem)) * 100) / 100;
}

export function loadSidebarWidth(): number {
  const v = store.get(KEYS.sidebarWidth);
  return v === null ? SIDEBAR.default : clampSidebarWidth(parseFloat(v));
}

export function saveSidebarWidth(rem: number): void {
  store.set(KEYS.sidebarWidth, String(clampSidebarWidth(rem)));
}

/* ---------------------------------------------------------------- recent lists */
function readList(key: string): unknown[] {
  try {
    const v = JSON.parse(store.get(key) ?? "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

export const MAX_RECENT_COLOURS = 8;
export const MAX_RECENT_SEARCHES = 5;

/** Up to 8 valid colours, newest first, no duplicates. */
export function cleanRecentColours(list: unknown[]): string[] {
  const out: string[] = [];
  for (const v of list) {
    const h = normalizeHex(v);
    if (h && !out.includes(h)) out.push(h);
    if (out.length === MAX_RECENT_COLOURS) break;
  }
  return out;
}

export function loadRecentColours(): string[] {
  return cleanRecentColours(readList(KEYS.recentColours));
}

export function pushRecentColour(hex: string): string[] {
  const list = cleanRecentColours([hex, ...loadRecentColours()]);
  store.set(KEYS.recentColours, JSON.stringify(list));
  return list;
}

/** Up to 5 searches, newest first, duplicates removed regardless of case. */
export function cleanRecentSearches(list: unknown[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const v of list) {
    if (typeof v !== "string") continue;
    const t = v.trim().slice(0, 200);
    if (!t || seen.has(t.toLowerCase())) continue;
    seen.add(t.toLowerCase());
    out.push(t);
    if (out.length === MAX_RECENT_SEARCHES) break;
  }
  return out;
}

export function loadRecentSearches(): string[] {
  return cleanRecentSearches(readList(KEYS.recentSearches));
}

export function pushRecentSearch(q: string): string[] {
  const list = cleanRecentSearches([q, ...loadRecentSearches()]);
  store.set(KEYS.recentSearches, JSON.stringify(list));
  return list;
}

export function clearRecentSearches(): void {
  store.remove(KEYS.recentSearches);
}

/* ---------------------------------------------------------------- the bell */
/** The badge's text: nothing at zero, the number up to 99, then "99+". */
export function badgeText(count: number): string | null {
  if (!Number.isFinite(count) || count <= 0) return null;
  return count > 99 ? "99+" : String(Math.floor(count));
}
