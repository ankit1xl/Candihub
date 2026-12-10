/* featureos:scheduled-reports-module@1.0.10 */
// "Send a test to me" (parts 15, 17, 97): available at any time, before the report is saved or turned on. It goes only
// to the signed-in person, marked [Test], is never counted as a scheduled send, and carries no report link. A refusal
// (a rule said no) and a failure (the mail server said no) read differently and offer different ways on (part 61).
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Send } from "lucide-react";
import { Button, Dialog } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { reportsApi, reportsHref, stepOfField, type ReportDefinition, type ReportOptions, type TestOut } from "@/lib/reports";
import { fieldsOf, type FieldErrors } from "@/lib/reportsForm";
import { Note } from "../common";

export function TestDialog({ open, onClose, def, options, email, onFieldErrors, onGoTo }: {
  open: boolean;
  onClose: () => void;
  def: ReportDefinition;
  options: ReportOptions;
  email: string;
  onFieldErrors: (e: FieldErrors) => void;
  onGoTo: (field: string) => void;
}) {
  const qc = useQueryClient();
  const [fields, setFields] = useState<FieldErrors>({});
  const send = useMutation({
    mutationFn: () => reportsApi.test(def),
    onMutate: () => setFields({}),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["reports", "runs"] }),
    onError: (e) => {
      const f = e instanceof ApiError ? fieldsOf(e.data) : {};
      if (Object.keys(f).length) {
        setFields(f);
        onFieldErrors(f);
      }
    },
  });
  useEffect(() => {
    if (open) {
      send.reset();
      setFields({});
    }
  }, [open]); // the dialog starts fresh each time it opens

  const files = [def.formats.pdf && "the PDF", def.formats.xlsx && "the Excel file"].filter(Boolean) as string[];
  const result: TestOut | undefined = send.data;
  const e = send.error;
  const code = e instanceof ApiError ? e.code : undefined;

  return (
    <Dialog
      open={open}
      onClose={() => !send.isPending && onClose()}
      title="Send a test to me"
      description={`It goes only to you, at ${email}, with “[Test]” in front of the subject. Nobody else gets it, it is not counted as a scheduled email, and it has no report link.`}
      footer={result ? (
        <Button className="rp-target" onClick={onClose}>Done</Button>
      ) : (
        <>
          <Button variant="outline" className="rp-target" disabled={send.isPending} onClick={onClose}>Cancel</Button>
          <Button className="rp-target" loading={send.isPending} onClick={() => send.mutate()}>
            <Send aria-hidden /> {e && !Object.keys(fields).length && code !== "NO_MAIL_SERVER" ? "Try again" : "Send the test"}
          </Button>
        </>
      )}
    >
      <div className="space-y-3" aria-live="polite">
        {!result && (
          <p className="text-[0.8125rem] leading-5 text-muted-foreground">
            It is made from the form as it is now, saved or not{files.length ? `, with ${files.join(" and ")} ${def.formats.attach ? "attached" : "as links"}` : ""}.
          </p>
        )}
        {!result && !options.mail.configured && (
          <Note tone="warning">{options.mail.note ?? `No mail server is set up for ${options.product} yet, so nothing can be sent until one is.`}</Note>
        )}
        {!result && options.mail.configured && !options.mail.tested && (
          <Note>{options.mail.note ?? "The mail server has not been tested yet. This test checks it."}</Note>
        )}

        {result && (
          <div role="status" className="flex items-start gap-3 rounded-xl bg-success-soft px-4 py-3 text-sm text-success">
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <p className="min-w-0">
              The test was {result.status === "sent" ? "sent" : "handed to the mail server"}: check {result.to}.{" "}
              <Link to={reportsHref.sentRun(result.run_id)} className="font-medium underline underline-offset-2" onClick={onClose}>See it in Sent history</Link>
            </p>
          </div>
        )}

        {e && Object.keys(fields).length > 0 && (
          <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-[0.8125rem] leading-5 text-destructive">
            <p className="font-medium">The test was not sent, because the report is not complete yet:</p>
            <ul className="mt-2 space-y-1.5">
              {Object.entries(fields).map(([k, msg]) => (
                <li key={k} className="flex flex-wrap items-baseline gap-x-2">
                  <span className="min-w-0 [overflow-wrap:anywhere]">{msg}</span>
                  <button type="button" className="rp-linkbtn" onClick={() => { onClose(); onGoTo(k); }}>Go to step {stepOfField(k)}</button>
                </li>
              ))}
            </ul>
          </div>
        )}
        {e && !Object.keys(fields).length && (
          code === "NO_MAIL_SERVER" || (e instanceof ApiError && e.status === 429) || (e instanceof ApiError && e.status === 403) ? (
            <div role="alert" className="rounded-xl bg-warning-soft px-4 py-3 text-[0.8125rem] leading-5 text-warning">
              The test was not sent, because {e instanceof ApiError && e.status === 429
                ? "tests were asked for many times in the last hour. Wait a while, then try again."
                : e.message.replace(/^\w/, (c) => c.toLowerCase())}
            </div>
          ) : (
            <div role="alert" className="rounded-xl bg-destructive-soft px-4 py-3 text-[0.8125rem] leading-5 text-destructive">
              <p className="font-medium">Could not send the test.</p>
              {e instanceof ApiError && code === "SEND_FAILED" ? (
                <p className="mt-0.5 [overflow-wrap:anywhere]">The mail server said: <span className="font-mono">{e.message}</span></p>
              ) : (
                <p className="mt-0.5">{e instanceof ApiError && e.status ? e.message : "The connection dropped before Candihub answered."}</p>
              )}
            </div>
          )
        )}
      </div>
    </Dialog>
  );
}
