/* featureos:global-header@1.0.0 */
import iconUrl from "@/assets/brand/candihub-icon.png";
import logoUrl from "@/assets/brand/candihub-logo.svg";
import logoDarkUrl from "@/assets/brand/candihub-logo-dark.svg";
import { cn } from "@/lib/utils";

export const APP_NAME = "Candihub";

/** The Candihub app icon (the CV stack), used where there is room for a mark only. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <img src={iconUrl} alt="" aria-hidden width={28} height={28} draggable={false}
      className={cn("h-7 w-7 shrink-0 select-none", className)} />
  );
}

/**
 * The Candihub wordmark. In dark mode the deep navy start of the gradient would vanish, so a light variant of the
 * same gradient is shown instead. Size it with a height class; the width follows.
 */
export function BrandLogo({ className }: { className?: string }) {
  return (
    <span role="img" aria-label={APP_NAME} className={cn("inline-flex h-5 shrink-0 select-none", className)}>
      <img src={logoUrl} alt="" draggable={false} className="h-full w-auto dark:hidden" />
      <img src={logoDarkUrl} alt="" draggable={false} className="hidden h-full w-auto dark:block" />
    </span>
  );
}

/** Icon and wordmark together, with an optional line underneath (sign-in page). */
export function Wordmark({ sub }: { sub?: string }) {
  return (
    <div className="flex items-center gap-3">
      <BrandMark className="h-9 w-9" />
      <div className="min-w-0">
        <BrandLogo className="h-5.5" />
        {sub && <p className="mt-1 truncate text-xs leading-4 text-muted-foreground">{sub}</p>}
      </div>
    </div>
  );
}
