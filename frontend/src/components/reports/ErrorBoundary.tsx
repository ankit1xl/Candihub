/* featureos:scheduled-reports-module@1.0.10 */
// Part 44: a crash inside Scheduled reports shows a message and a way back instead of a white page. The console still
// carries the stack (React logs it); this only stops one broken panel taking the app down with it.
import { Component, type ReactNode } from "react";
import { AlertTriangle } from "lucide-react";
import { Button, Card } from "@/components/ui";

interface Props {
  children: ReactNode;
  /** Changing it (the address) clears the error, so moving to another screen of the module tries again. */
  resetKey: string;
  onHome: () => void;
}

export class ReportsErrorBoundary extends Component<Props, { error: Error | null; key: string }> {
  state = { error: null as Error | null, key: this.props.resetKey };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  static getDerivedStateFromProps(props: Props, state: { error: Error | null; key: string }) {
    return props.resetKey !== state.key ? { error: null, key: props.resetKey } : null;
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <Card className="px-5 py-6" role="alert">
        <div className="flex items-start gap-3">
          <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-destructive-soft text-destructive" aria-hidden>
            <AlertTriangle className="h-[1.125rem] w-[1.125rem]" />
          </span>
          <div className="min-w-0">
            <h2 className="text-[1.0625rem] font-medium leading-6">This part of Scheduled reports stopped working</h2>
            <p className="mt-1 text-[0.8125rem] leading-5 text-muted-foreground">
              Nothing was sent or changed by this. Go back to the reports, or reload the page to try again.
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <Button className="rp-target" onClick={this.props.onHome}>Back to the reports</Button>
              <Button variant="outline" className="rp-target" onClick={() => window.location.reload()}>Reload the page</Button>
            </div>
          </div>
        </div>
      </Card>
    );
  }
}
