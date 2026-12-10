/* featureos:mail-summary@1.0.0 */
// The time zone view on its own, opened from the "Times in {city}" pill (§6.4). Picking a zone calls onPick and then
// onClose; Escape, the close button and a click outside only close. Focus goes back to the pill.
import { useId } from "react";
import { Shell } from "./Shell";
import { ZoneView } from "./ZoneView";

export interface ZoneDialogProps {
  open: boolean;
  value: string;
  onPick: (zone: string) => void;
  onClose: () => void;
  /** Under the title; "Used for all your summaries" when not given. */
  subtitle?: string;
}

export function ZoneDialog(props: ZoneDialogProps) {
  if (!props.open) return null;
  return <ZoneDialogBody {...props} />;
}

function ZoneDialogBody({ value, onPick, onClose, subtitle }: ZoneDialogProps) {
  const titleId = `${useId()}-title`;
  return (
    <Shell labelledBy={titleId} onEscape={onClose} onDismiss={onClose} size="narrow" view="zone">
      <div className="sd-view" data-still>
        <ZoneView
          value={value}
          titleId={titleId}
          subtitle={subtitle}
          onClose={onClose}
          onPick={(z) => {
            onPick(z);
            onClose();
          }}
        />
      </div>
    </Shell>
  );
}
