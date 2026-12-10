import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import type { Company, CompanyCounts } from "./types";

/** Every company with its totals (super admin only). */
export function useCompanies(enabled = true) {
  return useQuery({
    queryKey: ["companies"],
    queryFn: () => api.get<{ items: Company[]; total: number }>("/companies"),
    enabled,
    staleTime: 30_000,
  });
}

/** "12" from a query parameter, or null for anything that is not a positive whole number. */
export function companyParam(value: string | null): number | null {
  if (!value || !/^\d{1,12}$/.test(value)) return null;
  const n = Number(value);
  return n > 0 ? n : null;
}

/** The query key of one company's detail. It sits under ["companies"], so invalidating the list refreshes it too. */
export const companyKey = (id: number) => ["companies", "detail", id] as const;

export type IntakeKey = "evaluated" | "duplicates" | "processing" | "failed";
export interface IntakeSegment { key: IntakeKey; label: string; value: number; share: number }

/** What happened to every CV a company received, in a fixed order. The shares add up to 1 (or are all 0). */
export function intakeSegments(d: CompanyCounts["documents"]): IntakeSegment[] {
  const parts: [IntakeKey, string, number][] = [
    ["evaluated", "Evaluated", d.evaluated],
    ["duplicates", "Duplicates", d.duplicates],
    ["processing", "Still processing", d.pending],
    ["failed", "Failed", d.failed],
  ];
  const total = parts.reduce((n, [, , v]) => n + Math.max(0, v), 0);
  return parts.map(([key, label, v]) => ({ key, label, value: Math.max(0, v), share: total ? Math.max(0, v) / total : 0 }));
}

/** A share as a whole percentage that never claims 0% or 100% for something that is neither. */
export function percentLabel(share: number): string {
  if (!(share > 0)) return "0%";
  if (share >= 1) return "100%";
  const p = Math.round(share * 100);
  if (p === 0) return "<1%";
  if (p === 100) return ">99%";
  return `${p}%`;
}

export type InboxHealth = { tone: "success" | "warning" | "neutral"; label: string };

/** One line about a company's Gmail inboxes. */
export function inboxHealth(m: CompanyCounts["mailboxes"]): InboxHealth {
  if (!m.total) return { tone: "neutral", label: "No inbox connected" };
  const off = m.total - m.connected;
  if (off <= 0) return { tone: "success", label: m.total === 1 ? "Importing" : "All importing" };
  return { tone: "warning", label: off === 1 ? "1 inbox needs signing in again" : `${off} inboxes need signing in again` };
}

export type CompanyStatus = "all" | "active" | "off";
export type CompanySort = "name" | "cvs" | "candidates" | "newest";
export const COMPANY_SORTS: { value: CompanySort; label: string }[] = [
  { value: "name", label: "Name A–Z" },
  { value: "cvs", label: "Most CVs" },
  { value: "candidates", label: "Most candidates" },
  { value: "newest", label: "Newest first" },
];

export const companyStatus = (v: string | null): CompanyStatus => (v === "active" || v === "off" ? v : "all");
export const companySort = (v: string | null): CompanySort => (v === "cvs" || v === "candidates" || v === "newest" ? v : "name");

const fold = (s: string) => s.toLocaleLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").split(/\s+/).filter(Boolean).join(" ");

/** The companies the list shows: a search over the name, legal name, region and tagline, a status, and an order. */
export function filterCompanies(items: Company[], { q = "", status = "all", sort = "name" }: { q?: string; status?: CompanyStatus; sort?: CompanySort }): Company[] {
  const words = fold(q).split(" ").filter(Boolean);
  const out = items.filter((c) => {
    if (status === "active" && !c.is_active) return false;
    if (status === "off" && c.is_active) return false;
    if (!words.length) return true;
    const hay = fold([c.name, c.legal_name, c.country, c.region, c.currency, c.tagline].filter(Boolean).join(" "));
    return words.every((w) => hay.includes(w));
  });
  const byName = (a: Company, b: Company) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }) || a.id - b.id;
  if (sort === "cvs") out.sort((a, b) => b.counts.documents.received - a.counts.documents.received || byName(a, b));
  else if (sort === "candidates") out.sort((a, b) => b.counts.candidates.active - a.counts.candidates.active || byName(a, b));
  else if (sort === "newest") out.sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || b.id - a.id);
  else out.sort(byName);
  return out;
}
