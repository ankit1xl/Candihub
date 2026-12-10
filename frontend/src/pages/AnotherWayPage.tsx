/* featureos:sign-in-code@1.0.0 */
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft, ChevronRight, KeyRound, Mail } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useNow, prefersReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";
import { Input } from "@/components/ui";
import { CodeInput, type CodeInputHandle } from "@/components/CodeInput";
import type { LensMode } from "@/components/CvWall";
import { MorphButton, SignInField, stagger, useSignInShell, wait, type SignInStatus } from "@/components/SignInShell";
import type { SignInHandOff } from "@/pages/LoginPage";

/*
 * "Try another way": sign in with a 6-digit code sent by email, or find out how to get the password reset.
 * Step 1 chooses, step 2 asks for the email, step 3 takes the code. The email comes from the sign-in form in router
 * state (never the URL) and goes back the same way.
 */

type Step = "choose" | "email" | "code";
const EMAIL = /^[^@\s<>"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$/;
const OFFLINE = "We could not reach Candihub. Check your connection and try again.";

interface SendResult {
  email: string;
  resendIn: number;
  expiresIn: number;
}

export default function AnotherWayPage() {
  const handOff = (useLocation().state ?? {}) as SignInHandOff;
  const navigate = useNavigate();
  const { loginWithCode } = useAuth();
  const [step, setStep] = useState<Step>("choose");
  const [email, setEmail] = useState(handOff.email ?? "");
  const [sentTo, setSentTo] = useState("");
  const [resendAt, setResendAt] = useState(0);
  const [status, setStatus] = useState<SignInStatus>("idle");
  const availability = useQuery({
    queryKey: ["login-code-available"],
    queryFn: () => api.get<{ available: boolean }>("/auth/login/code"),
    staleTime: 60_000,
  });

  const backToPassword = () => navigate("/login", { state: { email: (sentTo || email).trim() } satisfies SignInHandOff });

  const sent = (r: SendResult) => {
    setSentTo(r.email);
    setResendAt(Date.now() + r.resendIn * 1000);
  };

  const mode: LensMode = status === "success" ? "success" : status === "busy" ? "busy" : "idle";
  useSignInShell(status, mode);
  return (
    <>
      <div className="aw-back-row si-rise si-out" style={stagger(2, 1)}>
        <button type="button" onClick={backToPassword} className="si-back">
          <ArrowLeft className="h-4 w-4" />
          Back to sign in
        </button>
      </div>
      {/* key: each step mounts fresh, with a short fade */}
      <div key={step} className="aw-step">
        {step === "choose" && (
          <ChooseStep
            codeAvailable={availability.data?.available}
            onCode={() => setStep("email")}
            onPassword={backToPassword}
          />
        )}
        {step === "email" && (
          <EmailStep
            email={email}
            setEmail={setEmail}
            onBack={() => setStep("choose")}
            onPassword={backToPassword}
            onSent={(r) => { sent(r); setStep("code"); }}
          />
        )}
        {step === "code" && (
          <CodeStep
            email={sentTo}
            resendAt={resendAt}
            onResent={sent}
            onDifferentEmail={() => { setEmail(sentTo); setStep("email"); }}
            setStatus={setStatus}
            signIn={(code, done) => loginWithCode(sentTo, code, done)}
          />
        )}
      </div>
    </>
  );
}

/* ---------------------------------------------------------------- step 1: choose */
function ChooseStep({ codeAvailable, onCode, onPassword }: { codeAvailable: boolean | undefined; onCode: () => void; onPassword: () => void }) {
  const [resetOpen, setResetOpen] = useState(false);
  return (
    <section className="si-card si-rise max-w-[440px]" style={stagger(3)} aria-labelledby="aw-title">
      <span className="aw-chip"><span className="aw-chip-dot" aria-hidden />Sign in</span>
      <h1 id="aw-title" className="mt-3 text-[22px] font-medium leading-7 tracking-[-0.01em]">
        Try another <span className="text-primary">way</span>
      </h1>
      <p className="mt-1.5 text-sm text-muted-foreground">Choose how you want to get into your account</p>

      <ul className="aw-gap space-y-3">
        <li>
          <OptionCard
            icon={Mail}
            title="Email me a sign-in code"
            body={codeAvailable === false
              ? "Not set up yet. The super admin can turn it on in Settings, under Outgoing email"
              : "We'll send a 6-digit code to your email. No password needed"}
            onClick={onCode}
            disabled={codeAvailable !== true}
            loading={codeAvailable === undefined}
          />
        </li>
        <li>
          <OptionCard
            icon={KeyRound}
            title="Reset my password"
            body="Find out who can set a new password for you"
            onClick={() => setResetOpen((o) => !o)}
            expanded={resetOpen}
            controls="aw-reset"
          />
          {resetOpen && (
            <p id="aw-reset" className="aw-note mt-2 rounded-xl bg-sunken px-4 py-2.5 text-[13px] leading-5 text-muted-foreground shadow-[inset_0_0_0_1px_var(--border)]">
              Your company's <span className="text-foreground">developer</span> can set a new password for you in Settings, under Users,
              and so can the Candihub <span className="text-foreground">super admin</span>. The super admin's own password is set in the
              server's environment.
            </p>
          )}
        </li>
      </ul>

      <p className="aw-gap aw-foot border-t border-border text-sm">
        <button type="button" onClick={onPassword} className="si-link">Sign in with password instead</button>
      </p>
    </section>
  );
}

function OptionCard({ icon: Icon, title, body, onClick, disabled, loading, expanded, controls }: {
  icon: typeof Mail; title: string; body: string; onClick: () => void; disabled?: boolean; loading?: boolean; expanded?: boolean; controls?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-expanded={expanded}
      aria-controls={controls}
      aria-busy={loading || undefined}
      className="aw-option group"
    >
      <span className="aw-option-icon" aria-hidden><Icon className="h-[18px] w-[18px]" /></span>
      <span className="min-w-0 flex-1">
        <span className="block text-[15px] font-medium leading-5 text-foreground">{title}</span>
        <span className={cn("mt-0.5 block text-[13px] leading-5 text-muted-foreground", loading && "opacity-0")}>{body}</span>
      </span>
      <ChevronRight className={cn("aw-option-chev h-4 w-4 shrink-0", expanded && "rotate-90")} aria-hidden />
    </button>
  );
}

/* ---------------------------------------------------------------- step 2: email */
function EmailStep({ email, setEmail, onBack, onPassword, onSent }: {
  email: string; setEmail: (v: string) => void; onBack: () => void; onPassword: () => void; onSent: (r: SendResult) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    // Read the field itself, so what is sent is always exactly what is on screen.
    const field = (e.currentTarget as HTMLFormElement).elements.namedItem("aw-email") as HTMLInputElement | null;
    const clean = (field?.value ?? email).trim();
    if (clean !== email) setEmail(clean);
    if (!EMAIL.test(clean)) {
      setError("Enter a valid email address.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onSent(await api.post<SendResult>("/auth/login/code", { email: clean }));
    } catch (err) {
      setError(err instanceof ApiError && err.status ? err.message : OFFLINE);
      setBusy(false);
    }
  };

  return (
    <form className="si-card si-rise max-w-[440px]" style={stagger(3)} onSubmit={submit} noValidate aria-labelledby="aw-email-title">
      <button type="button" onClick={onBack} className="si-back mb-4">
        <ArrowLeft className="h-4 w-4" />
        See other options
      </button>
      <h1 id="aw-email-title" className="text-[22px] font-medium leading-7 tracking-[-0.01em]">
        Get a sign-in <span className="text-primary">code</span>
      </h1>
      <p className="mt-1.5 text-sm text-muted-foreground">Enter the email you sign in with. We'll send you a 6-digit code.</p>

      <div className="aw-gap space-y-4">
        {error && (
          <p className="error-in flex items-start gap-2 rounded-lg bg-destructive-soft px-3 py-2.5 text-sm text-destructive" role="alert">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            {error}
          </p>
        )}
        <SignInField id="aw-email" label="Email" icon={Mail}>
          <Input
            id="aw-email"
            type="email"
            autoComplete="username"
            className="pl-10"
            value={email}
            onChange={(e) => { setEmail(e.target.value); setError(null); }}
            aria-invalid={!!error || undefined}
            autoFocus={!email}
            maxLength={320}
          />
        </SignInField>
        <MorphButton status={busy ? "busy" : "idle"} idle="Send code" busy="Sending code" done="Code sent" />
      </div>

      <p className="aw-gap aw-foot border-t border-border text-sm">
        <button type="button" onClick={onPassword} className="si-link">Sign in with password instead</button>
      </p>
    </form>
  );
}

/* ---------------------------------------------------------------- step 3: code */
function CodeStep({ email, resendAt, onResent, onDifferentEmail, setStatus, signIn }: {
  email: string;
  resendAt: number;
  onResent: (r: SendResult) => void;
  onDifferentEmail: () => void;
  setStatus: (s: SignInStatus) => void;
  signIn: (code: string, done: () => Promise<void>) => Promise<void>;
}) {
  const [code, setCode] = useState("");
  const [phase, setPhase] = useState<"entry" | "checking" | "success">("entry");
  const [message, setMessage] = useState<{ tone: "note" | "error" | "success"; text: string }>(
    { tone: "note", text: "If this email has an account, the code is on its way." });
  const [needsNew, setNeedsNew] = useState(false);
  const [resending, setResending] = useState(false);
  const boxes = useRef<CodeInputHandle>(null);
  const now = useNow(250);
  const wait_s = Math.max(0, Math.ceil((resendAt - now) / 1000));

  // Focus the first box once the step has settled in.
  useEffect(() => {
    const t = window.setTimeout(() => boxes.current?.focus(), prefersReducedMotion() ? 0 : 180);
    return () => window.clearTimeout(t);
  }, []);
  // After a refused code the boxes are cleared and enabled again; focus the first one once that is on screen.
  const [refocus, setRefocus] = useState(0);
  useEffect(() => {
    if (refocus) boxes.current?.focus();
  }, [refocus]);

  const verify = async (value: string) => {
    if (phase !== "entry" || needsNew) return;
    setPhase("checking");
    setStatus("busy");
    try {
      await signIn(value, async () => {
        setPhase("success");
        setStatus("success");
        setMessage({ tone: "success", text: "Signing you in" });
        await wait(prefersReducedMotion() ? 0 : 1300);
      });
    } catch (err) {
      setStatus("idle");
      setPhase("entry");
      const apiErr = err instanceof ApiError ? err : null;
      setMessage({ tone: "error", text: apiErr?.status ? apiErr.message : OFFLINE });
      if (apiErr?.code === "LOGIN_CODE_ATTEMPTS_EXHAUSTED") setNeedsNew(true);
      boxes.current?.shake();
      setCode("");
      setRefocus((n) => n + 1);
    }
  };

  const resend = async () => {
    if (wait_s > 0 || resending) return;
    setResending(true);
    try {
      const r = await api.post<SendResult>("/auth/login/code", { email });
      onResent(r);
      setNeedsNew(false);
      setCode("");
      setMessage({ tone: "note", text: "A new code is on its way." });
      boxes.current?.focus();
    } catch (err) {
      setMessage({ tone: "error", text: err instanceof ApiError && err.status ? err.message : OFFLINE });
    } finally {
      setResending(false);
    }
  };

  const tone = phase === "success" ? "success" : message.tone === "error" ? "error" : "default";
  return (
    <>
      <section className="si-card si-rise code-card max-w-[440px]" style={stagger(3)} aria-labelledby="aw-code-title">
        <h1 id="aw-code-title" className="text-[22px] font-medium leading-7 tracking-[-0.01em]">Check your email</h1>
        <p className="mt-1.5 text-sm text-muted-foreground">
          Enter the 6-digit code sent to <b className="font-medium text-foreground [overflow-wrap:anywhere]">{email}</b>
        </p>

        <div className="aw-gap">
          <CodeInput
            ref={boxes}
            value={code}
            onChange={(v) => { setCode(v); if (message.tone === "error" && !needsNew) setMessage({ tone: "note", text: "" }); }}
            onComplete={verify}
            disabled={phase !== "entry" || needsNew}
            tone={tone}
          />
          <p role="alert" className={cn("code-message", message.tone === "error" ? "text-destructive" : "text-success")}>
            {message.text}
          </p>
        </div>

        <p className="mt-2 text-sm text-muted-foreground">
          Did not get it?{" "}
          {wait_s > 0 ? (
            <span className="tabular text-faint">Resend in {Math.floor(wait_s / 60)}:{String(wait_s % 60).padStart(2, "0")}</span>
          ) : (
            <button type="button" onClick={resend} disabled={resending || phase !== "entry"} className="si-link text-foreground">
              {resending ? "Sending" : "Resend code"}
            </button>
          )}
        </p>
      </section>
      <p className="si-rise mt-4 text-sm" style={stagger(4)}>
        <button type="button" onClick={onDifferentEmail} disabled={phase !== "entry"} className="si-link">
          Use a different email
        </button>
      </p>
    </>
  );
}
