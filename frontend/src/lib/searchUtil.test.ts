/* featureos:global-header@1.0.0 */
import { describe, expect, it } from "vitest";
import { displayName, firstMatch, initials, normalize, score, SCORE, typingInField } from "./searchUtil";
import { relativeTime } from "./notifications";

describe("palette ranking (same fixed order as the server)", () => {
  it("ranks equals > starts with > title contains > context contains > every word", () => {
    expect(score("dashboard", "Dashboard")).toBe(SCORE.exact);
    expect(score("12", "Someone", "", "#12")).toBe(SCORE.exact);
    expect(score("#12", "Someone", "", "#12")).toBe(SCORE.exact);
    expect(score("dash", "Dashboard")).toBe(SCORE.prefix);
    expect(score("board", "Dashboard")).toBe(SCORE.title);
    expect(score("glance", "Dashboard", "Hiring at a glance")).toBe(SCORE.sub);
    expect(score("dashboard glance", "Dashboard", "Hiring at a glance")).toBe(SCORE.words);
    expect(score("zebra", "Dashboard", "Hiring at a glance")).toBe(0);
    expect(score("   ", "Dashboard")).toBe(0);
  });
  it("ignores case and accents", () => {
    expect(normalize("  José   FERNÁNDEZ ")).toBe("jose fernandez");
    expect(score("jose", "José Fernández")).toBe(SCORE.prefix);
  });
});

describe("highlighting the first match", () => {
  it("marks only the first match, in the original spelling", () => {
    expect(firstMatch("Dark mode for the reports page", "re")).toEqual(["Dark mode for the ", "re", "ports page"]);
    expect(firstMatch("José Fernández", "jose")).toEqual(["", "José", " Fernández"]);
    expect(firstMatch("FERNÁNDEZ", "nan")).toEqual(["FER", "NÁN", "DEZ"]);
    expect(firstMatch("Asha Rao", "zz")).toBeNull();
    expect(firstMatch("Asha Rao", "")).toBeNull();
  });
});

describe("profile initials", () => {
  it("takes the first letter of the first two words, ignoring brackets", () => {
    expect(initials("Alex Dev (User)")).toBe("AD");
    expect(initials("priya sharma")).toBe("PS");
    expect(initials("Madonna")).toBe("M");
    expect(initials("(Bot) [x]", "zed@example.com")).toBe("Z");
    expect(initials(null, null)).toBe("?");
    expect(initials("...", "siddhartha@example.com")).toBe("S");
  });
  it("treats a name with no letters as missing", () => {
    expect(displayName("...")).toBeNull();
    expect(displayName("   ")).toBeNull();
    expect(displayName(null)).toBeNull();
    expect(displayName("  Asha Rao ")).toBe("Asha Rao");
  });
});

describe("relative times on notifications", () => {
  const now = new Date(2026, 10, 30, 12, 0, 0).getTime();
  it("reads naturally", () => {
    expect(relativeTime(new Date(now - 20_000).toISOString(), now)).toBe("Just now");
    expect(relativeTime(new Date(now - 5 * 60_000).toISOString(), now)).toBe("5 min ago");
    expect(relativeTime(new Date(now - 3 * 3_600_000).toISOString(), now)).toBe("3 hours ago");
    expect(relativeTime(new Date(2026, 10, 29, 18, 0).toISOString(), now)).toBe("Yesterday");
    expect(relativeTime(new Date(2026, 10, 27, 9, 0).toISOString(), now)).toBe("3 days ago");
    expect(relativeTime("not a date", now)).toBe("");
  });
});

describe('"/" opens search only outside text fields', () => {
  it("knows a text field", () => {
    expect(typingInField({ tagName: "INPUT", type: "text" } as unknown as EventTarget)).toBe(true);
    expect(typingInField({ tagName: "INPUT", type: "checkbox" } as unknown as EventTarget)).toBe(false);
    expect(typingInField({ tagName: "TEXTAREA" } as unknown as EventTarget)).toBe(true);
    expect(typingInField({ tagName: "DIV", isContentEditable: true } as unknown as EventTarget)).toBe(true);
    expect(typingInField({ tagName: "BUTTON" } as unknown as EventTarget)).toBe(false);
    expect(typingInField(null)).toBe(false);
  });
});
