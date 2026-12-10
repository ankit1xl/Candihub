/* featureos:multi-smtp@1.0.0 */
// The connection check (connect, encrypt, sign in; nothing is sent) and the test email (one real email through one
// server, or through the settings typed in the form).
import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Button, Dialog, Input, Progress, Textarea } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { prefersReducedMotion } from "@/lib/motion";
import { formatDate } from "@/lib/utils";
import {
  CLASS_LINE, ENCRYPTION_SHORT, mailApi, maskUsername, payloadOf, testOutcome, validEmail,
  type CheckResult, type MailServer, type ServerForm, type TestResult,
} from "@/lib/outgoingMail";
import { Fact, Field, fieldAria, ResultBox, StepList, type Step } from "./parts";

const NETWORK = "Couldn't reach the server. Check your connection and try again.";
const TICK = 650;

function requestProblem(err: unknown): string {
  if (err instanceof ApiError && err.status > 0 && err.status !== 502 && err.status < 500) return err.message;
  if (err instanceof ApiError && err.status >= 500 && err.message && !/^Request failed/.test(err.message)) return err.message;
  return NETWORK;
}

/* ---------------------------------------------------------------- connection check */
export function CheckDialog({ server, onClose }: { server: MailServer | null; onClose: (changed: boolean) => void }) {
  const [tick, setTick] = useState(0);
  const [result, setResult] = useState<CheckResult | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const ran = useRef(false);
  const run = useMutation({
    mutationFn: (id: number) => mailApi.check(id),
    onSuccess: (r) => setResult(r),
    onError: (e) => setProblem(requestProblem(e)),
  });
  const start = (id: number) => {
    setResult(null);
    setProblem(null);
    setTick(0);
    run.mutate(id);
  };
  useEffect(() => {
    if (!server) {
      ran.current = false;
      return;
    }
    if (ran.current) return;
    ran.current = true;
    start(server.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per opening
  }, [server]);
  const pending = run.isPending;
  useEffect(() => {
    if (!pending) return;
    const t = window.setInterval(() => setTick((n) => n + 1), prefersReducedMotion() ? 200 : TICK);
    return () => clearInterval(t);
  }, [pending]);

  if (!server) return null;
  const encrypted = server.encryption !== "NONE";
  const signIn = !!server.username;
  const labels = [
    "Looking up the host",
    `Opening a connection to ${server.host}:${server.port}`,
    encrypted ? `Starting encryption (${ENCRYPTION_SHORT[server.encryption]})` : "No encryption (this machine only)",
    signIn ? `Signing in as ${maskUsername(server.username)}` : "No sign-in needed",
    "Connection verified",
  ];
  const failAt = result && !result.ok ? (result.failedStep === "sign_in" ? 3 : result.failedStep === "encryption" ? 2 : 1) : -1;
  const steps: Step[] = labels.map((label, i) => {
    const skipped = (i === 2 && !encrypted) || (i === 3 && !signIn);
    if (result?.ok) return { label, state: skipped ? "skipped" : "done" };
    if (result) return { label, state: i < failAt ? (skipped ? "skipped" : "done") : i === failAt ? "failed" : "waiting" };
    if (problem) return { label, state: "waiting" };
    const at = Math.min(tick, 3);
    return { label, state: i < at ? (skipped ? "skipped" : "done") : i === at ? "running" : "waiting" };
  });
  const doneCount = steps.filter((s) => s.state === "done" || s.state === "skipped").length;

  return (
    <Dialog open onClose={() => onClose(!!result)} title={`Test connection — ${server.name}`}
      description="Connects, starts encryption and signs in, then disconnects. No email is sent."
      footer={<>
        <Button variant="outline" onClick={() => onClose(!!result)}>Close</Button>
        <Button loading={pending} onClick={() => start(server.id)}>Check again</Button>
      </>}>
      <div className="space-y-4">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-xl bg-sunken px-4 py-3 shadow-[inset_0_0_0_1px_var(--border)]">
          <Fact label="Server" title={server.name}>{server.name}</Fact>
          <Fact label="Host" mono title={`${server.host}:${server.port}`}>{server.host}:{server.port}</Fact>
          <Fact label="Encryption">{ENCRYPTION_SHORT[server.encryption]}</Fact>
          <Fact label="Username" mono>{maskUsername(server.username)}</Fact>
          <Fact label="Password">{server.passwordUnreadable ? "Unreadable — enter it again" : server.hasPassword ? "Stored (not shown)" : server.username ? "Not set" : "Not needed"}</Fact>
        </dl>
        <Progress value={result ? 100 : (doneCount / labels.length) * 100} tone={result && !result.ok ? "danger" : result ? "success" : "primary"} />
        <StepList steps={steps} />
        {result?.ok && <ResultBox ok title="Connection successful" at={result.checkedAt}>Connection verified.</ResultBox>}
        {result && !result.ok && (
          <ResultBox ok={false} title="Connection failed" at={result.checkedAt}>
            <p>{result.reason}</p>
            {result.classification && <p className="text-muted-foreground">{CLASS_LINE[result.classification]}</p>}
          </ResultBox>
        )}
        {problem && <ResultBox ok={false} title="The check did not run"><p>{problem}</p></ResultBox>}
      </div>
    </Dialog>
  );
}

/* ---------------------------------------------------------------- test email */
export type TestTarget = { kind: "server"; server: MailServer } | { kind: "config"; form: ServerForm };

export function TestEmailDialog({ target, defaultTo, onClose }: {
  target: TestTarget | null;
  defaultTo: string;
  onClose: (changed: boolean) => void;
}) {
  const [to, setTo] = useState(defaultTo);
  const [subject, setSubject] = useState("");
  const [message, setMessage] = useState("");
  const [touched, setTouched] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  const [tick, setTick] = useState(0);
  const key = target ? (target.kind === "server" ? `s${target.server.id}` : "config") : null;
  useEffect(() => {
    if (!key) return;
    setTo(defaultTo);
    setSubject("");
    setMessage("");
    setTouched(false);
    setResult(null);
    setProblem(null);
    setSent(false);
  }, [key, defaultTo]);

  const send = useMutation({
    mutationFn: () => {
      const body = { to: to.trim(), ...(subject.trim() ? { subject: subject.trim() } : {}), ...(message.trim() ? { message: message.trim() } : {}) };
      if (target?.kind === "server") return mailApi.test(target.server.id, body);
      return mailApi.testConfig({ ...payloadOf((target as { form: ServerForm }).form), ...body, name: undefined, enabled: undefined });
    },
    onSuccess: (r) => { setResult(r); setSent(true); },
    onError: (e) => {
      const r = testOutcome(e);
      if (r) setResult(r);
      else setProblem(requestProblem(e));
      setSent(true);
    },
  });
  const pending = send.isPending;
  useEffect(() => {
    if (!pending) return;
    setTick(0);
    const t = window.setInterval(() => setTick((n) => n + 1), prefersReducedMotion() ? 200 : TICK);
    return () => clearInterval(t);
  }, [pending]);

  if (!target) return null;
  const name = target.kind === "server" ? target.server.name : "these settings";
  const host = target.kind === "server" ? `${target.server.host}:${target.server.port}` : `${target.form.host.trim()}:${target.form.port}`;
  const toError = !to.trim() ? "Enter an address to send the test to." : !validEmail(to) ? "That does not look like an email address." : undefined;
  const shownError = touched ? toError : undefined;
  const submit = () => {
    setTouched(true);
    if (toError || pending) {
      if (toError) document.getElementById("smtp-test-to")?.focus();
      return;
    }
    setResult(null);
    setProblem(null);
    send.mutate();
  };
  const steps: Step[] = [
    { label: `Connecting to ${host}`, state: tick >= 1 ? "done" : "running" },
    { label: `Sending to ${to.trim()}`, state: tick >= 1 ? "running" : "waiting" },
  ];

  return (
    <Dialog open onClose={() => !pending && onClose(sent && target.kind === "server")} title="Send a test email"
      description={target.kind === "server"
        ? `This goes through ${name} only, ignoring the sending order — so it tests this one server and nothing else.`
        : "This sends one real email with the settings in the form, without saving them. Nothing is recorded against a server."}
      footer={result || problem ? <>
        <Button variant="outline" onClick={() => onClose(target.kind === "server")}>Close</Button>
        <Button onClick={() => { setResult(null); setProblem(null); }}>Send another</Button>
      </> : <>
        <Button variant="outline" disabled={pending} onClick={() => onClose(sent && target.kind === "server")}>Cancel</Button>
        <Button loading={pending} onClick={submit}>Send test email</Button>
      </>}>
      {result || problem ? (
        <div className="space-y-3" aria-live="polite">
          {result?.ok && (
            <ResultBox ok title="Test email sent">
              <dl className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 gap-y-1">
                <dt className="text-muted-foreground">Server</dt><dd>{result.server.name} <span className="font-mono text-xs text-muted-foreground">{result.server.host}:{result.server.port}</span></dd>
                <dt className="text-muted-foreground">Recipient</dt><dd>{result.to}</dd>
                <dt className="text-muted-foreground">Subject</dt><dd>{result.subject}</dd>
                <dt className="text-muted-foreground">Time</dt><dd>{formatDate(result.sentAt, true)}</dd>
              </dl>
            </ResultBox>
          )}
          {result && !result.ok && (
            <ResultBox ok={false} title="The server refused it" at={result.sentAt}>
              <p>{result.reason}</p>
              <p className="text-muted-foreground">{result.classification === "MESSAGE_FATAL"
                ? "Check the address — another server would refuse it too."
                : "Check this server's settings, then try again."}</p>
            </ResultBox>
          )}
          {problem && <ResultBox ok={false} title="The test email was not sent"><p>{problem}</p></ResultBox>}
        </div>
      ) : (
        <form className="space-y-4 text-sm" noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
          <Field id="smtp-test-to" label="Send to" error={shownError}>
            <Input {...fieldAria("smtp-test-to", shownError)} type="email" value={to} autoFocus spellCheck={false} autoCapitalize="none"
              disabled={pending} onChange={(e) => setTo(e.target.value)} onBlur={() => setTouched(true)} />
          </Field>
          <Field id="smtp-test-subject" label="Subject" hint="(optional)">
            <Input id="smtp-test-subject" value={subject} maxLength={200} placeholder="Candihub test email" disabled={pending}
              onChange={(e) => setSubject(e.target.value)} />
          </Field>
          <Field id="smtp-test-message" label="Message" hint="(optional)">
            <Textarea id="smtp-test-message" rows={3} value={message} maxLength={2000} disabled={pending} onChange={(e) => setMessage(e.target.value)} />
          </Field>
          {pending && <StepList steps={steps} />}
          <button type="submit" hidden aria-hidden tabIndex={-1} />
        </form>
      )}
    </Dialog>
  );
}
