import type { Mailbox } from "./types";

export type InboxTone = "success" | "warning" | "danger" | "faint";

/** How one mailbox is doing right now, and when it is checked next. */
export function mailboxState(m: Mailbox, now: number, intervalS: number) {
  const last = m.last_checked_at ? new Date(m.last_checked_at).getTime() : null;
  const since = last !== null ? Math.max(0, Math.floor((now - last) / 1000)) : null;
  const remaining = last !== null ? Math.max(0, intervalS - (since ?? 0)) : 0;
  const live = m.connected && m.enabled;
  const checking = live && (m.check_requested || (last !== null && remaining === 0));
  let tone: InboxTone = "success";
  let label = "Connected";
  if (m.status === "reauth_required") { tone = "danger"; label = "Reconnect needed"; }
  else if (!m.connected) { tone = "faint"; label = "Not connected"; }
  else if (!m.enabled) { tone = "faint"; label = "Paused"; }
  else if (m.status === "error") { tone = "warning"; label = "Last check failed"; }
  else if (checking) { tone = "warning"; label = "Checking now"; }
  return { live, checking, since, remaining, last, tone, label };
}

/** All mailboxes together: the worst problem wins, the next check is the soonest one. */
export function inboxSummary(mailboxes: Mailbox[], now: number, intervalS: number) {
  const states = mailboxes.map((m) => ({ m, s: mailboxState(m, now, intervalS) }));
  const live = states.filter((x) => x.s.live);
  const attention = states.filter((x) => x.s.tone === "danger" || (x.s.live && x.m.status === "error"));
  const checking = live.some((x) => x.s.checking);
  const lastChecked = Math.max(...live.map((x) => x.s.last ?? 0), 0) || null;
  const next = live.filter((x) => x.s.last !== null && !x.s.checking).map((x) => x.s.remaining);
  const tone: InboxTone = states.some((x) => x.s.tone === "danger") ? "danger"
    : states.some((x) => x.m.status === "error" && x.s.live) ? "warning"
    : checking ? "warning" : live.length ? "success" : "faint";
  return {
    states, live, attention, checking, tone,
    lastChecked,
    nextIn: next.length ? Math.min(...next) : null,
    total: mailboxes.length,
  };
}

export const TONE_TEXT: Record<InboxTone, string> = {
  success: "text-success", warning: "text-warning", danger: "text-destructive", faint: "text-faint",
};

export function agoText(sinceS: number | null): string {
  if (sinceS === null) return "not checked yet";
  if (sinceS < 60) return "checked just now";
  if (sinceS < 3600) return `checked ${Math.floor(sinceS / 60)} min ago`;
  return `checked ${Math.floor(sinceS / 3600)} h ago`;
}

export const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

export function mailboxName(m: Pick<Mailbox, "email" | "label">): string {
  return m.label || m.email || "Mailbox";
}
