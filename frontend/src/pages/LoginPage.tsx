/* featureos:sign-in-code@1.0.0 */
import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useLocation } from "react-router-dom";
import { AlertCircle, ArrowBigUp, ArrowRight, Eye, EyeOff, Lock, Mail } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { ApiError } from "@/lib/api";
import { Input } from "@/components/ui";
import type { LensMode } from "@/components/CvWall";
import { MorphButton, SignInField, stagger, useSignInShell, wait, type SignInStatus } from "@/components/SignInShell";
import { prefersReducedMotion } from "@/lib/motion";

/** The password sign-in's generic refusal. Only this error offers "Try another way"; a code would not help with the
 *  others (too many attempts, network). */
export const SIGN_IN_GENERIC = "Invalid email or password";

/** What the sign-in form hands to "Try another way", and back: kept in router state, never in the URL. */
export interface SignInHandOff {
  email?: string;
}

export default function LoginPage() {
  const { login } = useAuth();
  const handOff = (useLocation().state ?? {}) as SignInHandOff;
  const [email, setEmail] = useState(handOff.email ?? "");
  const [password, setPassword] = useState("");
  const [showPw, setShowPw] = useState(false);
  const [pwFocus, setPwFocus] = useState(false);
  const [caps, setCaps] = useState(false);
  const [error, setError] = useState<{ message: string; wrongPassword: boolean } | null>(null);
  const [flash, setFlash] = useState(false);
  const [status, setStatus] = useState<SignInStatus>("idle");
  const cardRef = useRef<HTMLFormElement>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (status !== "idle") return;
    setStatus("busy");
    setError(null);
    try {
      await login(email, password, async () => {
        setStatus("success");
        await wait(prefersReducedMotion() ? 0 : 1300);
      });
    } catch (err) {
      const message = err instanceof Error ? err.message : "Sign in failed";
      setError({ message, wrongPassword: err instanceof ApiError && err.status === 401 && message === SIGN_IN_GENERIC });
      setStatus("idle");
      setFlash(true);
      window.setTimeout(() => setFlash(false), 700);
      if (!prefersReducedMotion()) {
        cardRef.current?.animate(
          [{ translate: "0" }, { translate: "-10px" }, { translate: "8px" }, { translate: "-5px" }, { translate: "2px" }, { translate: "0" }],
          { duration: 440, easing: "cubic-bezier(0.23, 1, 0.32, 1)" },
        );
      }
    }
  };

  const onKey = (e: KeyboardEvent<HTMLInputElement>) => setCaps(e.getModifierState?.("CapsLock") ?? false);
  const mode: LensMode = status === "success" ? "success" : status === "busy" ? "busy" : pwFocus ? "private" : "idle";
  const anotherWay = { pathname: "/login/another-way" };
  const handOn: SignInHandOff = { email: email.trim() };
  useSignInShell(status, mode, flash);

  return (
    <>
      <h1 className="si-display si-out" style={stagger(0, 1)}>
        <span className="si-line">
          <span style={stagger(0)}>Every CV scored,</span>
        </span>
        <span className="si-line">
          <span style={stagger(1)}>
            every score <span className="si-mark" data-text="proven">proven</span>
          </span>
        </span>
      </h1>
      <p className="si-sub si-rise si-out max-w-[420px] text-[15px] leading-6 text-white/60" style={stagger(4, 2)}>
        Candihub pulls applications from your inbox and uploads, matches them to your open jobs and shows the CV line behind every score
      </p>

      <form ref={cardRef} className="si-card si-rise si-out max-w-[440px]" style={stagger(6, 3)} onSubmit={submit}>
        <div className="si-card-head">
          <h2 className="text-lg font-medium leading-6">Sign in</h2>
          <p className="mt-1 text-sm text-muted-foreground">Use your HR account credentials</p>
        </div>

        <div className="si-fields">
          <SignInField id="email" label="Email" icon={Mail}>
            <Input
              id="email"
              type="email"
              autoComplete="username"
              className="pl-10"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              onKeyUp={onKey}
              aria-invalid={!!error || undefined}
              required
              autoFocus={!email}
            />
          </SignInField>

          <SignInField
            id="password"
            label="Password"
            icon={Lock}
            trailing={
              <button
                type="button"
                onClick={() => setShowPw((s) => !s)}
                aria-label={showPw ? "Hide password" : "Show password"}
                aria-pressed={showPw}
                className="pw-toggle absolute right-1.5 top-1/2 grid h-8 w-8 -translate-y-1/2 place-items-center rounded-md text-faint transition-colors hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                data-on={showPw || undefined}
              >
                <Eye className="pw-eye h-4 w-4" />
                <EyeOff className="pw-eye-off h-4 w-4" />
              </button>
            }
            below={
              <div className="mt-2 flex min-h-5 items-center justify-between gap-3">
                {caps ? (
                  <p className="error-in flex items-center gap-1.5 text-xs text-warning">
                    <ArrowBigUp className="h-3.5 w-3.5" />
                    Caps Lock is on
                  </p>
                ) : <span />}
                <Link to={anotherWay} state={handOn} className="si-link shrink-0 text-[13px]">
                  Try another way
                </Link>
              </div>
            }
          >
            <Input
              id="password"
              type={showPw ? "text" : "password"}
              autoComplete="current-password"
              className="pl-10 pr-11"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              onKeyUp={onKey}
              onKeyDown={onKey}
              onFocus={() => setPwFocus(true)}
              onBlur={() => setPwFocus(false)}
              aria-invalid={!!error || undefined}
              required
              autoFocus={!!email}
            />
          </SignInField>

          {error && (
            <div className="error-in flex items-start gap-2 rounded-lg bg-destructive-soft px-3 py-2.5 text-sm text-destructive" role="alert">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="min-w-0">
                <p>{error.message}</p>
                {error.wrongPassword && (
                  <p className="mt-0.5 text-foreground/80">
                    Can't remember it?{" "}
                    <Link to={anotherWay} state={handOn} className="font-medium text-foreground underline underline-offset-4">
                      Try another way
                    </Link>
                  </p>
                )}
              </div>
            </div>
          )}

          <div className="pt-1">
            <MorphButton
              status={status}
              idle={<>Sign in<ArrowRight className="lb-arrow h-4 w-4" /></>}
              busy="Checking credentials"
              done="Signed in"
            />
          </div>
        </div>
      </form>
    </>
  );
}
