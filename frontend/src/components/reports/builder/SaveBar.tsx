/* featureos:scheduled-reports-module@1.0.10 */
// The save bar (part 55): a status line, Cancel, Send a test…, and Save and turn on / Save changes. No Next. The
// primary is disabled only while a save is in flight and on an existing report with nothing changed, and then the
// status line beside it says so (part 51). It sits in the flow, so the content above is never hidden behind it.
import { AlertCircle, Send } from "lucide-react";
import { Button, Dot } from "@/components/ui";

export interface SaveProblem {
  /** "Not saved, because …" (a rule said no) or "Could not save …" (it broke). */
  text: string;
  /** The thing that clears it, one press away (part 53). */
  action?: { label: string; onClick: () => void };
}

export function SaveBar({ isNew, dirty, saving, status, problem, onCancel, onTest, onSave }: {
  isNew: boolean;
  dirty: boolean;
  saving: boolean;
  status: string;
  problem: SaveProblem | null;
  onCancel: () => void;
  onTest: () => void;
  onSave: () => void;
}) {
  const unchanged = !isNew && !dirty;
  return (
    <div className="rp-savebar" role="region" aria-label="Save this report">
      <div className="rp-savebar-in">
        <div className="rp-savebar-status" data-quiet={(!problem && !unchanged) || undefined} role={problem ? "alert" : "status"}>
          {problem ? <AlertCircle className="h-4 w-4 shrink-0 text-destructive" aria-hidden /> : <Dot tone={dirty ? "warning" : "neutral"} className="h-2 w-2" />}
          <span className={problem ? "min-w-0 text-destructive [overflow-wrap:anywhere]" : "min-w-0 [overflow-wrap:anywhere]"}>
            {problem ? problem.text : saving ? "Saving…" : status}
            {problem?.action && <> <button type="button" className="rp-linkbtn" onClick={problem.action.onClick}>{problem.action.label}</button></>}
          </span>
        </div>
        <div className="rp-savebar-actions">
          <Button variant="ghost" className="rp-target" disabled={saving} onClick={onCancel}>Cancel</Button>
          <Button variant="outline" className="rp-target" onClick={onTest}><Send aria-hidden /> Send a test…</Button>
          <Button className="rp-target" loading={saving} disabled={unchanged} onClick={onSave}
            aria-describedby={unchanged ? "rp-save-why" : undefined}>
            {isNew ? "Save and turn on" : "Save changes"}
          </Button>
        </div>
        {unchanged && <span id="rp-save-why" className="sr-only">Nothing has changed since it was saved.</span>}
      </div>
    </div>
  );
}
