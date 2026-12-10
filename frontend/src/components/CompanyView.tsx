import { useState } from "react";
import { toast } from "sonner";
import { Eye, LogOut } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import { CompanyLogo } from "./CompanyForm";

/** Leave the super admin's read-only company view: the app reloads on that company's page in the platform. */
export function useExitView() {
  const { exitView } = useAuth();
  const [pending, setPending] = useState(false);
  const exit = async () => {
    if (pending) return;
    setPending(true);
    try {
      await exitView(); // the page is being replaced: stay "Leaving…" until it is
    } catch (e) {
      setPending(false);
      toast.error(e instanceof Error ? e.message : "Could not leave the company view");
    }
  };
  return { exit, pending };
}

/**
 * The strip above the app while the super admin views a company read-only: which company, that nothing can change,
 * and the way out. It inverts the page's colours so it can't be mistaken for part of the company's own app.
 */
export function CompanyViewBanner() {
  const { viewing } = useAuth();
  const { exit, pending } = useExitView();
  if (!viewing) return null;
  const c = viewing.company;
  return (
    <div role="region" aria-label="Read-only company view"
      className="anim-fade flex min-h-11 shrink-0 items-center gap-3 bg-foreground px-4 py-1.5 text-background lg:mb-2 lg:rounded-xl lg:pl-3">
      <span aria-hidden className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-background/12">
        <Eye className="h-4 w-4" />
      </span>
      <p className="min-w-0 flex-1 text-[0.8125rem] leading-[1.125rem]">
        <span className="inline-flex max-w-full items-center gap-1.5 align-middle">
          <span className="shrink-0">Viewing</span>
          {c.logo_url && <CompanyLogo url={c.logo_url} name={c.name} className="h-4.5 w-4.5 shrink-0 rounded-[5px] bg-background" />}
          <b className="truncate font-medium">{c.name}</b>
          <span className="shrink-0 max-sm:hidden">as super admin</span>
        </span>
        <span className="text-background/65 max-md:hidden"> · read-only, nothing can be changed</span>
      </p>
      <button type="button" onClick={exit} disabled={pending} aria-busy={pending} aria-label="Exit company view"
        className={cn("inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg bg-background px-3 text-xs font-medium text-foreground",
          "transition-[background-color,opacity] hover:bg-background/90 disabled:opacity-60",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-background focus-visible:ring-offset-2 focus-visible:ring-offset-foreground")}>
        <LogOut className="h-3.5 w-3.5" aria-hidden />
        <span>{pending ? "Leaving…" : <>Exit<span className="max-sm:hidden"> company view</span></>}</span>
      </button>
    </div>
  );
}
