/* featureos:mail-summary@1.0.0 */
// The test view (§6.5): the real summary email in a sandboxed frame (no scripts, no same origin) on a tinted
// background, Back, and "Send to {email}". A test takes nothing from the queue; it goes to the signed-in person only.
import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { Send } from "lucide-react";
import { Button, Spinner } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { EMAIL_KEYS, emailSettingsApi, type TestRequest } from "@/lib/emailSettings";
import { Header } from "./Shell";

const TEST_FAILED = "The test could not be sent. Try again.";
const TEST_LIMIT = "You can send 5 tests an hour.";

/** Links in the preview open nothing: with a base target of a new window, the sandbox (no popups) blocks them,
 * instead of the frame navigating away from the email. */
function framed(html: string): string {
  const base = '<base target="_blank">';
  if (/<head[^>]*>/i.test(html)) return html.replace(/<head([^>]*)>/i, `<head$1>${base}`);
  return base + html;
}

function testError(err: unknown): string {
  return err instanceof ApiError && err.status === 429 ? TEST_LIMIT : TEST_FAILED;
}

export function TestView({ kindKey, body, email, onBack, onClose, titleId }: {
  kindKey: string;
  body: TestRequest;
  email: string;
  onBack: () => void;
  onClose: () => void;
  titleId: string;
}) {
  const preview = useQuery({
    queryKey: EMAIL_KEYS.preview(kindKey, body),
    queryFn: () => emailSettingsApi.preview(kindKey, body),
    staleTime: 30_000,
    retry: false,
  });
  const [error, setError] = useState<string | null>(null);
  const send = useMutation({
    mutationFn: () => emailSettingsApi.test(kindKey, body),
    onMutate: () => setError(null),
    onSuccess: (res) => toast.success(`Test sent to ${res?.to || email}`),
    onError: (err) => setError(testError(err)),
  });
  const doc = useMemo(() => (preview.data ? framed(preview.data.html) : ""), [preview.data]);
  const to = preview.data?.to || email;

  return (
    <>
      <Header
        back={{ label: "Back to the schedule", onClick: onBack, focus: true }}
        title="Send me a test"
        subtitle={preview.data ? preview.data.subject : "The summary email as it will look"}
        titleId={titleId}
        onClose={onClose}
      />
      <div className="sd-test-body">
        {preview.data?.example && (
          <p className="sd-note">Nothing happened in the last 24 hours, so the rows are marked “Example”.</p>
        )}
        {preview.isPending ? (
          <div className="sd-test-status" role="status">
            <span className="flex items-center gap-2 text-[0.8125rem] text-muted-foreground"><Spinner /> Loading the email…</span>
          </div>
        ) : preview.isError ? (
          <div className="sd-test-status" role="alert">
            <div>
              <p className="sd-test-error">The email could not be shown.</p>
              <Button variant="outline" size="sm" className="sd-btn mt-3" onClick={() => preview.refetch()}>Try again</Button>
            </div>
          </div>
        ) : (
          <iframe className="sd-frame" title="The summary email" sandbox="" srcDoc={doc} referrerPolicy="no-referrer" />
        )}
        {error && <p className="sd-test-error" role="alert">{error}</p>}
      </div>
      <div className="sd-foot">
        <Button variant="outline" className="sd-btn" onClick={onBack}>Back</Button>
        <div className="sd-foot-main min-w-0">
          <Button className="sd-btn min-w-0 max-w-full shrink" loading={send.isPending} disabled={!preview.data} onClick={() => send.mutate()}>
            {!send.isPending && <Send aria-hidden />}
            <span className="truncate">Send to {to}</span>
          </Button>
        </div>
      </div>
    </>
  );
}
