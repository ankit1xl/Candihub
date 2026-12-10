import { describe, expect, it } from "vitest";
import { chipsThatFit } from "./chipFit";

describe("chipsThatFit", () => {
  it("shows every chip when they all fit, with no room kept for +N", () => {
    expect(chipsThatFit([50, 50, 50], 3, 30, 4, 158)).toBe(3);
  });

  it("keeps room for +N when items are left out", () => {
    // 50 + 4 + 50 = 104; a third chip would need 158 + 4 + 30 for "+N" = 192 > 170
    expect(chipsThatFit([50, 50, 50, 50], 4, 30, 4, 170)).toBe(2);
  });

  it("does not keep room for +N after the last chip", () => {
    // all four: 50*4 + 3*4 = 212, nothing left out, so no "+N"
    expect(chipsThatFit([50, 50, 50, 50], 4, 30, 4, 212)).toBe(4);
    // one pixel short of all four: three chips (158) and "+1" (34) = 192 fit
    expect(chipsThatFit([50, 50, 50, 50], 4, 30, 4, 211)).toBe(3);
  });

  it("counts items that were not sent when deciding on +N", () => {
    // 3 chips fit exactly, but the candidate has 20 skills, so "+17" needs room
    expect(chipsThatFit([50, 50, 50], 20, 30, 4, 158)).toBe(2);
  });

  it("always shows at least one chip", () => {
    expect(chipsThatFit([400, 50], 2, 30, 4, 120)).toBe(1);
    expect(chipsThatFit([50], 9, 30, 4, 10)).toBe(1);
  });

  it("shows nothing for no chips", () => {
    expect(chipsThatFit([], 0, 30, 4, 300)).toBe(0);
  });

  it("allows half a pixel of rounding", () => {
    expect(chipsThatFit([50.4, 50.4], 2, 30, 4, 104.3)).toBe(2);
  });
});
