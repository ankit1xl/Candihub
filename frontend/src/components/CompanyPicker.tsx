import { useCompanies } from "@/lib/companies";
import { Select } from "./ui";

/** The super admin's choice of company, for screens that act on one company (inboxes, accounts). */
export function CompanyPicker({ value, onChange, allLabel, className = "w-64", label = "Company" }: {
  value: number | null;
  onChange: (id: number | null) => void;
  /** Offer "all companies" as the empty choice with this label; without it a company must be picked. */
  allLabel?: string;
  className?: string;
  label?: string;
}) {
  const q = useCompanies();
  const items = q.data?.items ?? [];
  const options = [
    ...(allLabel ? [{ value: "", label: allLabel }] : []),
    ...items.map((c) => ({ value: String(c.id), label: c.name, description: c.is_active ? undefined : "Switched off" })),
  ];
  return (
    <Select className={className} value={value === null ? "" : String(value)} aria-label={label} options={options}
      placeholder={q.isLoading ? "Loading companies…" : "Choose a company"} onChange={(v) => onChange(v ? Number(v) : null)} />
  );
}
