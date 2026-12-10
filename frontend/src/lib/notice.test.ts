import { describe, expect, it } from "vitest";
import { leaveNotice, takeNotice } from "./notice";

const memory = () => {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) };
};

describe("notices across a page load", () => {
  it("is shown once", () => {
    const s = memory();
    leaveNotice({ title: "Viewing Acme", description: "Read-only" }, s);
    expect(takeNotice(s)).toEqual({ title: "Viewing Acme", description: "Read-only" });
    expect(takeNotice(s)).toBeNull();
  });

  it("ignores what it did not write and survives no storage", () => {
    const s = memory();
    s.setItem("candihub:notice", "{not json");
    expect(takeNotice(s)).toBeNull();
    s.setItem("candihub:notice", JSON.stringify({ title: 3 }));
    expect(takeNotice(s)).toBeNull();
    expect(takeNotice(undefined)).toBeNull();
    expect(() => leaveNotice({ title: "x" }, undefined)).not.toThrow();
    s.setItem("candihub:notice", JSON.stringify({ title: "t".repeat(500) }));
    expect(takeNotice(s)?.title).toHaveLength(200);
  });
});
