/* featureos:sign-in-code@1.0.0 */
import { forwardRef, useImperativeHandle, useRef, type ClipboardEvent, type KeyboardEvent } from "react";
import { cn } from "@/lib/utils";

export interface CodeInputHandle {
  focus: () => void;
  shake: () => void;
}

/**
 * A row of single-digit boxes for a one-time code. Typing moves on, Backspace on an empty box goes back and clears
 * it, the arrow keys move between boxes, and pasting anywhere in the row (or a phone's code autofill, which puts the
 * whole code into the first box) fills every box. `onComplete` fires when the last digit arrives.
 */
export const CodeInput = forwardRef<CodeInputHandle, {
  value: string;
  onChange: (value: string) => void;
  onComplete: (code: string) => void;
  length?: number;
  disabled?: boolean;
  tone?: "default" | "error" | "success";
  label?: string;
}>(function CodeInput({ value, onChange, onComplete, length = 6, disabled, tone = "default", label = "Sign-in code" }, ref) {
  const boxes = useRef<(HTMLInputElement | null)[]>([]);
  const row = useRef<HTMLDivElement>(null);
  const digits = Array.from({ length }, (_, i) => value[i] ?? "");

  useImperativeHandle(ref, () => ({
    focus: () => boxes.current[Math.min(value.length, length - 1)]?.focus(),
    shake: () => {
      if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
      row.current?.animate(
        [{ translate: "0" }, { translate: "-8px" }, { translate: "6px" }, { translate: "-4px" }, { translate: "2px" }, { translate: "0" }],
        { duration: 400, easing: "cubic-bezier(0.23, 1, 0.32, 1)" },
      );
    },
  }), [value.length, length]);

  const commit = (next: string) => {
    const clean = next.replace(/\D/g, "").slice(0, length);
    onChange(clean);
    if (clean.length === length) onComplete(clean);
    return clean;
  };

  const setAt = (i: number, raw: string) => {
    let typed = raw.replace(/D/g, "");
    // Typing into a box that already holds a digit (the caret was after it): keep only the new digit.
    if (typed.length === 2 && digits[i] && typed.includes(digits[i])) typed = typed.replace(digits[i], "");
    if (!typed) return;
    if (typed.length > 1) {
      // A phone's code autofill (or a paste into one box): the whole code, written from this box on.
      const clean = commit(value.slice(0, i) + typed);
      boxes.current[Math.min(clean.length, length - 1)]?.focus();
      return;
    }
    // The code stays contiguous: a digit typed past the end lands in the first empty box.
    const clean = commit(i >= value.length ? value + typed : value.slice(0, i) + typed + value.slice(i + 1));
    boxes.current[Math.min(i >= value.length ? clean.length : i + 1, length - 1)]?.focus();
  };

  const onKeyDown = (i: number, e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Backspace") {
      e.preventDefault();
      if (digits[i]) {
        onChange(value.slice(0, i) + value.slice(i + 1));
      } else if (i > 0) {
        onChange(value.slice(0, i - 1) + value.slice(i));
        boxes.current[i - 1]?.focus();
      }
    } else if (e.key === "ArrowLeft" && i > 0) {
      e.preventDefault();
      boxes.current[i - 1]?.focus();
    } else if (e.key === "ArrowRight" && i < length - 1) {
      e.preventDefault();
      boxes.current[Math.min(i + 1, value.length)]?.focus();
    }
  };

  const onPaste = (e: ClipboardEvent<HTMLDivElement>) => {
    const pasted = e.clipboardData.getData("text").replace(/\D/g, "");
    if (!pasted) return;
    e.preventDefault();
    const clean = commit(pasted);
    boxes.current[Math.min(clean.length, length - 1)]?.focus();
  };

  return (
    <div ref={row} role="group" aria-label={label} className="code-row" onPaste={onPaste}>
      {digits.map((d, i) => (
        <input
          key={i}
          ref={(el) => void (boxes.current[i] = el)}
          value={d}
          onChange={(e) => setAt(i, e.target.value)}
          onKeyDown={(e) => onKeyDown(i, e)}
          onFocus={(e) => e.target.select()}
          disabled={disabled}
          inputMode="numeric"
          pattern="[0-9]*"
          autoComplete={i === 0 ? "one-time-code" : "off"}
          aria-label={`Digit ${i + 1} of ${length}`}
          aria-invalid={tone === "error" || undefined}
          className={cn("code-box", d && "code-box-filled")}
          data-tone={tone}
        />
      ))}
    </div>
  );
});
