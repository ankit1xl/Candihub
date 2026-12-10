/* featureos:mail-summary@1.0.0 */
// Email settings: how each email from Candihub arrives (now, in a summary, or not at all), the emails sent, and for the
// top admin the default for everyone. Tabs are addresses: /email-settings, /email-settings/sent(/:id),
// /email-settings/default. Both forms live here, so moving between tabs keeps unsaved changes; leaving the page asks.
import { useCallback, useEffect, useState } from "react";
import { Navigate, useBlocker, useLocation, useNavigate, type BlockerFunction } from "react-router-dom";
import { Globe, LogOut } from "lucide-react";
import { PageHeader, Skeleton, Tabs } from "@/components/ui";
import { APP_NAME } from "@/components/Brand";
import { useAuth } from "@/lib/auth";
import { zoneInfo } from "@/lib/emailSchedule";
import { onEmailSettings, sentIdOf, tabOf, type EmailTab } from "@/lib/emailSettingsForm";
import { EmailForm } from "@/components/email-settings/EmailForm";
import { SaveBar } from "@/components/email-settings/SaveBar";
import { SentEmails } from "@/components/email-settings/SentEmails";
import { ConfirmDialog } from "@/components/email-settings/parts";
import { useEmailForm, type EmailFormController } from "@/components/email-settings/useEmailForm";
import { ZoneDialog } from "@/components/email-settings/schedule/ZoneDialog";
import "@/components/email-settings/email-settings.css";

const TAB_PATH: Record<EmailTab, string> = { me: "/email-settings", sent: "/email-settings/sent", default: "/email-settings/default" };

export default function EmailSettingsPage() {
  const { isSuperAdmin } = useAuth();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const tab = tabOf(pathname);

  // The default for everyone loads the first time its tab opens, then stays (with any unsaved changes).
  const [defaultSeen, setDefaultSeen] = useState(tab === "default");
  if (tab === "default" && !defaultSeen) setDefaultSeen(true);
  const me = useEmailForm("me", true);
  const def = useEmailForm("default", isSuperAdmin && defaultSeen);
  const dirty = me.dirty || def.dirty;

  // Leaving the page with unsaved changes asks first: links, the menu, Back (here) and the browser (below).
  const shouldBlock = useCallback<BlockerFunction>(
    ({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname && !onEmailSettings(nextLocation.pathname),
    [dirty],
  );
  const blocker = useBlocker(shouldBlock);
  useEffect(() => {
    if (!dirty) return;
    const onUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = ""; // older browsers need it set to show their prompt
    };
    window.addEventListener("beforeunload", onUnload);
    return () => window.removeEventListener("beforeunload", onUnload);
  }, [dirty]);

  const [zoneOpen, setZoneOpen] = useState(false);

  if (!tab || (tab === "default" && !isSuperAdmin)) return <Navigate to="/email-settings" replace />;

  // The pill and the save bar belong to the form of this tab (Sent emails shows the person's own).
  const active: EmailFormController = tab === "default" ? def : me;
  const zone = active.form?.zone ?? null;
  const city = zone ? zoneInfo(zone).city : null;
  const product = me.product ?? APP_NAME;

  const tabs: { value: EmailTab; label: string }[] = [
    { value: "me", label: "My emails" },
    { value: "sent", label: "Sent emails" },
    ...(isSuperAdmin ? [{ value: "default" as const, label: "Default for everyone" }] : []),
  ];

  return (
    <>
      <PageHeader
        title="Email settings"
        description={`Choose how you get each email from ${product}: now, in a summary, or not at all.`}
        actions={
          zone && city ? (
            <button type="button" className="es-pill" aria-haspopup="dialog" onClick={() => setZoneOpen(true)}
              aria-label={`Times in ${city}. Change the time zone${tab === "default" ? " of the default" : ""}`}>
              <Globe className="h-4 w-4 shrink-0 text-primary" aria-hidden />
              <span className="min-w-0 truncate">Times in {city}</span>
            </button>
          ) : active.error ? null : <Skeleton className="h-8.5 w-36 rounded-full" />
        }
      />

      <div className="mb-5 max-w-full overflow-x-auto">
        <Tabs value={tab} items={tabs} onChange={(v) => { if (v !== tab) navigate(TAB_PATH[v]); }} />
      </div>

      <div role="tabpanel" aria-label={tabs.find((t) => t.value === tab)?.label}>
        {tab === "me" && <EmailForm ctl={me} />}
        {tab === "default" && <EmailForm ctl={def} />}
        {tab === "sent" && <SentEmails isTopAdmin={isSuperAdmin} openId={sentIdOf(pathname)} />}
      </div>

      {active.dirty && active.form && (
        <SaveBar saving={active.saving} error={active.saveError} onDiscard={active.discard} onSave={active.save} />
      )}

      {zone && (
        <ZoneDialog
          open={zoneOpen}
          value={zone}
          subtitle={tab === "default" ? "Used for people whose own time zone is unknown" : "Used for all your summaries"}
          onPick={(z) => {
            active.update((f) => ({ ...f, zone: z }));
            setZoneOpen(false);
          }}
          onClose={() => setZoneOpen(false)}
        />
      )}

      <ConfirmDialog
        open={blocker.state === "blocked"}
        icon={<LogOut />}
        tone="danger"
        title="Leave without saving?"
        text="Your changes to Email settings will be lost."
        cancelLabel="Stay"
        actionLabel="Leave"
        danger
        onCancel={() => blocker.reset?.()}
        onAction={() => blocker.proceed?.()}
      />
    </>
  );
}
