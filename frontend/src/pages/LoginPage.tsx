import { useState, type FormEvent } from "react";
import { useAuth } from "@/lib/auth";
import { Avatar, Button, Input, Label } from "@/components/ui";
import { Wordmark } from "@/components/Brand";
import { ScoreDial } from "@/components/domain";
import { BandBadge } from "@/components/ScoringModel";

export default function LoginPage() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid min-h-full bg-panel lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
      <div className="flex flex-col px-6 py-8 sm:px-12">
        <Wordmark sub="ATS & candidate intelligence" />
        <div className="anim-enter flex flex-1 items-center py-12">
          <div className="w-full max-w-sm">
            <h1 className="text-[30px] font-medium leading-9 tracking-[-0.02em]">Sign in</h1>
            <p className="mt-2 text-sm text-muted-foreground">Use your HR account credentials</p>
            <form className="mt-8 space-y-5" onSubmit={submit}>
              <div>
                <Label htmlFor="email">Email</Label>
                <Input id="email" type="email" autoComplete="username" className="h-10" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
              </div>
              <div>
                <Label htmlFor="password">Password</Label>
                <Input id="password" type="password" autoComplete="current-password" className="h-10" value={password} onChange={(e) => setPassword(e.target.value)} required />
              </div>
              {error && <p className="anim-enter rounded-lg bg-destructive-soft px-3 py-2 text-sm text-destructive" role="alert">{error}</p>}
              <Button type="submit" className="h-10 w-full" loading={busy}>
                Sign in
              </Button>
            </form>
          </div>
        </div>
        <p className="text-xs text-muted-foreground">Candidate data is confidential. Access is logged.</p>
      </div>
      <ScoreSheetPreview />
    </div>
  );
}

/** An illustration of what the product produces: a ranked score sheet with the CV line behind the top score. */
const PREVIEW_ROWS = [
  { name: "Ananya Rao", role: "Backend engineer · 6 yr 4 mo relevant", score: 86, upper: 90, band: "strong", label: "Strong match" },
  { name: "Daniel Okafor", role: "Platform engineer · 4 yr 9 mo relevant", score: 74, upper: 81, band: "good", label: "Good match" },
  { name: "Meera Iyer", role: "Software developer · 2 yr 1 mo relevant", score: 58, upper: 70, band: "partial", label: "Partial match" },
];

function ScoreSheetPreview() {
  return (
    <div aria-hidden className="relative hidden overflow-hidden bg-background lg:m-2 lg:flex lg:items-center lg:justify-center lg:rounded-2xl lg:p-12">
      <div className="rise w-full max-w-[480px]" style={{ ["--i" as string]: 2 }}>
        <div className="rounded-2xl bg-panel shadow-pop">
          <div className="flex items-baseline justify-between border-b border-border px-6 py-4">
            <div>
              <p className="text-sm font-medium">Senior Backend Engineer</p>
              <p className="text-xs text-muted-foreground">Every CV scored automatically</p>
            </div>
            <p className="tabular text-xs text-muted-foreground">42 scored</p>
          </div>
          <ul className="divide-y divide-border">
            {PREVIEW_ROWS.map((r, i) => (
              <li key={r.name} className="flex items-center gap-4 px-6 py-4">
                <span className="tabular w-4 text-xs text-faint">{i + 1}</span>
                <Avatar name={r.name} size={32} />
                <div className="min-w-0 flex-1">
                  <p className="[overflow-wrap:anywhere] text-sm font-medium">{r.name}</p>
                  <p className="[overflow-wrap:anywhere] text-xs text-muted-foreground">{r.role}</p>
                </div>
                <ScoreDial score={r.score} upper={r.upper} size={44} delay={400 + i * 120} />
                <span className="hidden xl:block"><BandBadge band={r.band} label={r.label} /></span>
              </li>
            ))}
          </ul>
          <div className="border-t border-border px-6 py-5">
            <div className="mb-2 flex items-center justify-between text-xs">
              <span className="text-muted-foreground">Evidence for “Design and run REST APIs”</span>
              <span className="tabular font-medium">92 / 100</span>
            </div>
            <p className="text-sm leading-6 text-muted-foreground">
              “Led the team that <span className="evidence-mark">designed and operated the payments REST API serving 3M requests a day</span>, cutting p95 latency by 40%.”
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
