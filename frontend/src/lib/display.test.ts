/* featureos:global-header@1.0.0 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import {
  ACCENTS, accentFor, accentLabel, badgeText, cleanRecentColours, cleanRecentSearches, contrast, DEFAULT_DISPLAY, hexToHsv, hsvToHex,
  clampSidebarWidth, KEYS, loadDisplay, loadSidebarCollapsed, loadSidebarWidth, SIDEBAR, mix, normalizeHex, OLD_KEYS, parseDisplay, pickerRows, readabilityWarning, readableText,
  tickColour,
} from "./display";

/** A tiny localStorage for the migration tests (Vitest runs in Node). */
class MemoryStorage {
  data = new Map<string, string>();
  getItem(k: string) {
    return this.data.has(k) ? this.data.get(k)! : null;
  }
  setItem(k: string, v: string) {
    this.data.set(k, String(v));
  }
  removeItem(k: string) {
    this.data.delete(k);
  }
}

beforeEach(() => {
  const storage = new MemoryStorage();
  (globalThis as unknown as { window: unknown }).window = { localStorage: storage, matchMedia: () => ({ matches: false }) };
});
const storage = () => (globalThis as unknown as { window: { localStorage: MemoryStorage } }).window.localStorage;

describe("the unread badge", () => {
  it("is hidden at zero and capped at 99+", () => {
    expect(badgeText(0)).toBeNull();
    expect(badgeText(-3)).toBeNull();
    expect(badgeText(Number.NaN)).toBeNull();
    expect(badgeText(1)).toBe("1");
    expect(badgeText(99)).toBe("99");
    expect(badgeText(100)).toBe("99+");
    expect(badgeText(12345)).toBe("99+");
  });
});

describe("custom colour codes", () => {
  it("accepts six hex digits with or without #, stored upper-case with #", () => {
    expect(normalizeHex("#1b57b3")).toBe("#1B57B3");
    expect(normalizeHex("1B57B3")).toBe("#1B57B3");
    expect(normalizeHex("  #abcdef ")).toBe("#ABCDEF");
  });
  it("refuses everything else", () => {
    for (const bad of ["#1b57b", "#1b57b3f", "1b57bz", "#fff", "", "red", null, undefined, 123, "##1b57b3"]) expect(normalizeHex(bad)).toBeNull();
  });
});

describe("readable text on the accent", () => {
  it("picks whichever of white and the dark text has the higher contrast", () => {
    expect(readableText("#0c8276")).toBe("#ffffff"); // Candihub teal, light theme
    expect(readableText("#2fc4b2")).toBe("#0c0c0e"); // Candihub teal, dark theme
    expect(readableText("#ffffff")).toBe("#0c0c0e");
    expect(readableText("#000000")).toBe("#ffffff");
    expect(readableText("#fdd835")).toBe("#0c0c0e");
  });
  it("always reaches 4.5:1 for every preset in both themes", () => {
    for (const a of ACCENTS) for (const hex of [a.light, a.dark]) expect(contrast(readableText(hex), hex)).toBeGreaterThanOrEqual(4.5);
  });
  it("computes WCAG contrast", () => {
    expect(contrast("#ffffff", "#000000")).toBeCloseTo(21, 5);
    expect(contrast("#777777", "#777777")).toBeCloseTo(1, 5);
  });
});

describe("the picker", () => {
  it("ticks with dark on light colours and white on dark ones", () => {
    expect(tickColour("#ffffff")).toBe("dark");
    expect(tickColour("#fdd835")).toBe("dark");
    expect(tickColour("#111111")).toBe("light");
    expect(tickColour("#1e88e5")).toBe("light");
  });
  it("warns when a colour is hard to see on the page", () => {
    expect(readabilityWarning("#1B57B3", "light")).toBeNull();
    expect(readabilityWarning("#FDE68A", "light")).toBe("Hard to see on a light background. Try a darker one.");
    expect(readabilityWarning("#1B1B1B", "dark")).toBe("Hard to see on a dark background. Try a lighter one.");
    expect(readabilityWarning("#7FA6EF", "dark")).toBeNull();
  });
  it("round-trips colours through HSV", () => {
    for (const hex of ["#1B57B3", "#E53935", "#00897B", "#FFFFFF", "#000000", "#7F7700"]) expect(hsvToHex(hexToHsv(hex))).toBe(hex);
  });
  it("mixes like color-mix", () => {
    expect(mix("#000000", "#FFFFFF", 50)).toBe("#808080");
    expect(mix("#E53935", "#FFFFFF", 100)).toBe("#E53935");
  });
  it("has six rows of eight, nine with More", () => {
    expect(pickerRows(false)).toHaveLength(6);
    expect(pickerRows(true)).toHaveLength(9);
    expect(pickerRows(true).every((r) => r.length === 8 && r.every((c) => normalizeHex(c) === c))).toBe(true);
  });
});

describe("stored settings", () => {
  it("falls back field by field, so a bad value never breaks the page", () => {
    expect(parseDisplay({ theme: "purple", accent: "neon", custom: "nope", size: "xl", density: "tight" })).toEqual(DEFAULT_DISPLAY);
    expect(parseDisplay("garbage")).toEqual(DEFAULT_DISPLAY);
    expect(parseDisplay({ theme: "dark", accent: "rose", size: "l", density: "roomy" })).toMatchObject({ theme: "dark", accent: "rose", size: "l", density: "roomy" });
    // "custom" without a valid colour is the default accent; a valid one is kept
    expect(parseDisplay({ accent: "custom", custom: "#12" }).accent).toBe("candihub");
    expect(parseDisplay({ accent: "custom", custom: "1b57b3" })).toMatchObject({ accent: "custom", custom: "#1B57B3" });
  });
  it("uses each preset's value for the theme, or the custom colour in both", () => {
    expect(accentFor({ accent: "rose", custom: null }, "light")).toBe("#C84769");
    expect(accentFor({ accent: "rose", custom: null }, "dark")).toBe("#E88B9C");
    expect(accentFor({ accent: "custom", custom: "#1B57B3" }, "dark")).toBe("#1B57B3");
    expect(accentLabel({ accent: "custom", custom: "#1B57B3" })).toBe("Custom #1B57B3");
    expect(accentLabel({ accent: "candihub", custom: null })).toBe("Candihub teal");
    expect(ACCENTS).toHaveLength(13);
  });
  it("moves the old header's dark mode across once and removes the old key", () => {
    storage().setItem(OLD_KEYS.theme, "dark");
    expect(loadDisplay().theme).toBe("dark");
    expect(storage().getItem(OLD_KEYS.theme)).toBeNull();
    expect(JSON.parse(storage().getItem(KEYS.display)!).theme).toBe("dark");
  });
  it("moves the old sidebar flag across once", () => {
    storage().setItem(OLD_KEYS.sidebar, "collapsed");
    expect(loadSidebarCollapsed()).toBe(true);
    expect(storage().getItem(OLD_KEYS.sidebar)).toBeNull();
    expect(storage().getItem(KEYS.sidebarCollapsed)).toBe("true");
  });
  it("prefers the saved settings over the old key", () => {
    storage().setItem(KEYS.display, JSON.stringify({ theme: "light", accent: "cyan" }));
    storage().setItem(OLD_KEYS.theme, "dark");
    expect(loadDisplay()).toMatchObject({ theme: "light", accent: "cyan" });
  });
});

describe("recent lists", () => {
  it("keeps 8 valid colours, newest first, without duplicates", () => {
    const list = cleanRecentColours(["#111111", "#111111", "bad", "#aaaaaa", ...Array.from({ length: 10 }, (_, i) => `#00000${i}`)]);
    expect(list).toHaveLength(8);
    expect(list.slice(0, 2)).toEqual(["#111111", "#AAAAAA"]);
  });
  it("keeps 5 searches, duplicates removed regardless of case", () => {
    expect(cleanRecentSearches(["Asha", "asha", "  ", "Jobs", 4, "a", "b", "c", "d"])).toEqual(["Asha", "Jobs", "a", "b", "c"]);
  });
});

describe("the pre-paint script in index.html", () => {
  it("has the same accent table as the app", () => {
    const html = readFileSync(resolve(__dirname, "../../index.html"), "utf8");
    const table = html.match(/var A = (\{[^;]+\});/)?.[1];
    expect(table).toBeTruthy();
    const parsed = JSON.parse(table!.replace(/(\w+):/g, '"$1":')) as Record<string, [string, string]>;
    expect(Object.keys(parsed)).toEqual(ACCENTS.map((a) => a.name));
    for (const a of ACCENTS) expect(parsed[a.name]).toEqual([a.light, a.dark]);
  });
});

describe("the sidebar width", () => {
  it("stays between 200 and 400px (in rem) and falls back to the default", () => {
    expect(clampSidebarWidth(5)).toBe(SIDEBAR.min);
    expect(clampSidebarWidth(99)).toBe(SIDEBAR.max);
    expect(clampSidebarWidth(18.333)).toBe(18.33);
    expect(clampSidebarWidth(Number.NaN)).toBe(SIDEBAR.default);
    expect(loadSidebarWidth()).toBe(SIDEBAR.default);
    storage().setItem(KEYS.sidebarWidth, "garbage");
    expect(loadSidebarWidth()).toBe(SIDEBAR.default);
    storage().setItem(KEYS.sidebarWidth, "20");
    expect(loadSidebarWidth()).toBe(20);
    storage().setItem(KEYS.sidebarWidth, "1000");
    expect(loadSidebarWidth()).toBe(SIDEBAR.max);
  });
});
