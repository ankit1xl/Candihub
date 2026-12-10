/* featureos:mail-summary@1.0.0 */
// The time zone view (§6.4): a large search box, Suggested first, then one heading per region. It replaces the content
// of the schedule dialog, and is also the whole of ZoneDialog. The search box keeps the focus; arrow keys move through
// the list and Enter picks. Clearing the search never clears the chosen zone.
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Check, Search, X } from "lucide-react";
import { byRegion, canonicalZone, MAX_RESULTS, searchZones, suggestedZones, zoneRows, type ZoneRow } from "@/lib/emailSchedule";
import { Header } from "./Shell";
import { useNow } from "./parts";

interface Group { id: string; label: string | null; rows: ZoneRow[] }

export function ZoneView({ value, onPick, onBack, onClose, titleId, subtitle = "Used for all your summaries" }: {
  value: string;
  onPick: (zone: string) => void;
  /** Shows the back arrow (opened from the schedule dialog). */
  onBack?: () => void;
  onClose: () => void;
  titleId: string;
  subtitle?: string;
}) {
  const id = useId();
  const now = useNow();
  const minute = Math.floor(now.getTime() / 60_000);
  const chosen = canonicalZone(value);
  const [query, setQuery] = useState("");
  const q = query.trim();
  const input = useRef<HTMLInputElement>(null);
  const body = useRef<HTMLDivElement>(null);

  const { groups, total } = useMemo(() => {
    const at = new Date(minute * 60_000);
    if (q) {
      const found = searchZones(q, at);
      return { groups: found.rows.length ? [{ id: "found", label: null, rows: found.rows }] as Group[] : [], total: found.total };
    }
    const regions = byRegion(zoneRows(at)).map((g) => ({ id: g.region, label: g.region, rows: g.rows }));
    return { groups: [{ id: "suggested", label: "Suggested", rows: suggestedZones(chosen, at) }, ...regions] as Group[], total: 0 };
  }, [q, chosen, minute]);

  const flat = useMemo(() => groups.flatMap((g) => g.rows), [groups]);
  const [active, setActive] = useState(0);
  // A new search starts at the first row; the empty search starts at the chosen zone (first in Suggested).
  useEffect(() => {
    setActive(0);
    if (body.current) body.current.scrollTop = 0;
  }, [q]);
  const activeIndex = Math.min(active, Math.max(flat.length - 1, 0));
  const optionId = (i: number) => `${id}-o${i}`;

  useEffect(() => {
    const el = document.getElementById(optionId(activeIndex));
    el?.scrollIntoView?.({ block: "nearest" });
  }, [activeIndex]);

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (!flat.length || e.nativeEvent.isComposing) return;
    const move: Record<string, number> = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 };
    if (e.key in move) {
      e.preventDefault();
      setActive(Math.max(0, Math.min(flat.length - 1, activeIndex + move[e.key])));
    } else if (e.key === "Enter") {
      e.preventDefault();
      onPick(flat[activeIndex].zone);
    }
  };

  let index = -1;
  return (
    <>
      <Header
        back={onBack ? { label: "Back to the schedule", onClick: onBack } : undefined}
        title="Time zone"
        subtitle={subtitle}
        titleId={titleId}
        onClose={onClose}
      />
      <div className="sd-search">
        <Search aria-hidden />
        <input
          ref={input}
          autoFocus
          type="text"
          inputMode="search"
          role="combobox"
          aria-expanded="true"
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          aria-activedescendant={flat.length ? optionId(activeIndex) : undefined}
          aria-label="Search time zones"
          placeholder="Search city, country or +5:30"
          autoComplete="off"
          autoCorrect="off"
          autoCapitalize="off"
          spellCheck={false}
          enterKeyHint="go"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
        />
        {query && (
          <button
            type="button"
            className="sd-icon-btn sd-clear sd-focus"
            aria-label="Clear the search"
            onClick={() => {
              setQuery("");
              input.current?.focus();
            }}
          >
            <X aria-hidden />
          </button>
        )}
      </div>
      <p className={q && !total ? "sd-empty" : "sd-found"} role="status" aria-live="polite">
        {!q ? "" : total
          ? `${total} found${total > MAX_RESULTS ? `. Showing the first ${MAX_RESULTS}; type more to narrow it down.` : ""}`
          : "No time zone found. Try a city, a country or a number like +5:30."}
      </p>
      <div ref={body} className="sd-body">
        <div id={`${id}-list`} role="listbox" aria-label="Time zones" className="sd-list" hidden={!flat.length}>
          {groups.map((g) => (
            <div key={g.id} role="group" aria-labelledby={g.label ? `${id}-g-${g.id}` : undefined} aria-label={g.label ? undefined : "Results"} className="sd-group">
              {g.label && <div id={`${id}-g-${g.id}`} className="sd-group-head" role="presentation">{g.label}</div>}
              {g.rows.map((r) => {
                index += 1;
                const i = index;
                const selected = r.zone === chosen;
                return (
                  <div
                    key={`${g.id}-${r.zone}`}
                    id={optionId(i)}
                    role="option"
                    aria-selected={selected}
                    data-active={i === activeIndex ? "true" : undefined}
                    className="sd-option"
                    onMouseDown={(e) => e.preventDefault() /* keep the focus in the search box */}
                    onClick={() => onPick(r.zone)}
                  >
                    <span className="sd-option-check" aria-hidden>{selected && <Check className="h-4 w-4" />}</span>
                    <span className="min-w-0">
                      <span className="sd-option-city">{r.city}</span>
                      <span className="sd-option-place">{r.country || r.region}</span>
                    </span>
                    <span className="sd-option-time">
                      <b>{r.time}</b>
                      {r.offset}
                    </span>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
