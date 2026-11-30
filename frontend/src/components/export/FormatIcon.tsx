/* featureos:export-anywhere@1.0.1 */
import { FORMAT } from "@/lib/export/formats";
import type { FormatKey } from "@/lib/export/types";
import { cn } from "@/lib/utils";

/** A file with a folded corner and the format's tag. Decorative: the card's label names the format. At rest every icon
 *  is the same slate; the accent on the icon is what "selected" looks like, not a per-format brand colour. */
export function FormatIcon({ format, selected, locked, className }: { format: FormatKey; selected?: boolean; locked?: boolean; className?: string }) {
  const tag = FORMAT[format].tag;
  return (
    <svg viewBox="0 0 32 40" aria-hidden="true" className={cn("xp-icon", selected && "is-on", locked && "is-locked", className)}>
      <title>{FORMAT[format].label}</title>
      <path className="body" d="M3 0h18l11 11v26a3 3 0 0 1-3 3H3a3 3 0 0 1-3-3V3a3 3 0 0 1 3-3Z" />
      <path className="fold" d="M21 0v8a3 3 0 0 0 3 3h8Z" />
      <text x="16" y="30" textAnchor="middle" className="tag" fontSize={tag.length > 3 ? 7.5 : 9.5}>{tag}</text>
    </svg>
  );
}
