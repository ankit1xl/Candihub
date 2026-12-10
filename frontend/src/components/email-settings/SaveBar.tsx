/* featureos:mail-summary@1.0.0 */
// Shown only while there are unsaved changes; sticks to the bottom of the page.
import { Button, Dot } from "@/components/ui";
import { cn } from "@/lib/utils";

export function SaveBar({ saving, error, onDiscard, onSave }: { saving: boolean; error: string | null; onDiscard: () => void; onSave: () => void }) {
  return (
    <div className="es-savebar mt-4" role="region" aria-label="Unsaved changes">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-[14px] bg-panel px-4 py-3 shadow-pop">
        <p className={cn("flex min-w-0 flex-[1_1_14rem] items-center gap-2.5 text-[0.8125rem] leading-5", error ? "text-destructive" : "text-foreground")}
          role={error ? "alert" : "status"}>
          <Dot tone={error ? "danger" : "warning"} className="h-2 w-2" />
          <span className="min-w-0 [overflow-wrap:anywhere]">{error ?? "You have unsaved changes"}</span>
        </p>
        <div className="flex flex-1 justify-end gap-2 max-[420px]:[&>*]:flex-1">
          <Button variant="outline" className="es-target" disabled={saving} onClick={onDiscard}>Discard</Button>
          <Button className="es-target" loading={saving} onClick={onSave}>Save changes</Button>
        </div>
      </div>
    </div>
  );
}
