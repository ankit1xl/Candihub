/**
 * How many chips of a one-line list fit in `available` pixels, keeping room for a "+N" chip when some are left out.
 *
 * `widths`: each chip's width, in order. `total`: how many items there are in all (it can be more than `widths`, when
 * only the first few were sent), so "+N" is needed whenever `total` is more than the chips shown. `plusWidth`: the
 * widest "+N" chip. At least one chip is always shown (the caller shortens it with an ellipsis when it is too wide).
 */
export function chipsThatFit(widths: number[], total: number, plusWidth: number, gap: number, available: number): number {
  if (!widths.length) return 0;
  const all = Math.max(total, widths.length);
  let used = 0;
  let fit = 0;
  for (let i = 0; i < widths.length; i++) {
    const next = used + (i ? gap : 0) + widths[i]!;
    const left = all - (i + 1);
    // Half a pixel of slack: measured widths are fractional and rounding must not drop a chip that fits.
    if (next + (left > 0 ? gap + plusWidth : 0) > available + 0.5) break;
    used = next;
    fit = i + 1;
  }
  return Math.max(1, fit);
}
