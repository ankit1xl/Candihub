/**
 * The super admin runs the platform (exactly one, in no company, sees counts only). Inside a company: developers run
 * it (accounts, inboxes, AI status), recruiters work the candidates and employees read along.
 */
export type Role = "super_admin" | "developer" | "recruiter" | "employee";
export type CompanyRole = Exclude<Role, "super_admin">;

export interface CompanyRef {
  id: number;
  name: string;
  /** Changes with every new logo; null when the company has none. */
  logo_url: string | null;
}

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  /** The company the account belongs to; null for the super admin. */
  company_id: number | null;
  company: CompanyRef | null;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  /** The super admin's sign-in comes from SUPER_ADMIN_* in the server's environment (.env). */
  managed_by_env?: boolean;
  /** Who the account really is: differs from `role` only in the super admin's read-only company view. */
  real_role?: Role;
  /** The super admin's read-only company view: the account then acts as that company's employee (read-only). */
  viewing?: CompanyView | null;
}

export interface CompanyView {
  company: { id: number; name: string; logo_url: string | null; is_active: boolean };
  /** When the view started (ISO time). */
  since: string | null;
}

export type DocStatus =
  | "uploaded"
  | "queued"
  | "extracting_text"
  | "processing_ai"
  | "generating_embeddings"
  | "completed"
  | "duplicate"
  | "failed"
  | "not_cv";

export type DocSource = "upload" | "email";

export interface DocumentItem {
  id: number;
  candidate_id: number | null;
  candidate_name: string | null;
  batch_id: string | null;
  filename: string;
  mime_type: string;
  file_size: number;
  status: DocStatus;
  error_message: string | null;
  duplicate_of_document_id: number | null;
  version_number: number | null;
  is_active: boolean;
  page_count: number | null;
  used_ocr: boolean;
  security_flags: string[];
  source: DocSource;
  created_at: string;
  processed_at: string | null;
  attempts: number | null;
  max_attempts: number | null;
  next_attempt_at: string | null;
}

export interface UploadResult {
  filename: string;
  document_id: number | null;
  status: "queued" | "duplicate" | "rejected";
  message: string | null;
  duplicate_of_document_id: number | null;
  candidate_id: number | null;
}

export interface CandidateListItem {
  id: number;
  full_name: string | null;
  email: string | null;
  location: string | null;
  current_title: string | null;
  total_experience_months: number | null;
  experience_known: boolean;
  skills: string[];
  /** How many skills the candidate has (the list sends only the first 12). Absent on the profile. */
  skill_count?: number;
  status: string;
  created_at: string;
  uploaded_at: string | null;
  processing_status: DocStatus | null;
}

export interface Evidence {
  text: string;
  source_page: number | null;
  verified: boolean;
}

export interface CandidateProfile extends Omit<CandidateListItem, "skills"> {
  phone: string | null;
  summary: string | null;
  industries: string[];
  active_document_id: number | null;
  security_flags: string[];
  verification_notes: string[];
  skills: {
    name: string;
    raw_name: string;
    category: string | null;
    evidence_status: "documented" | "self_reported";
    source_section: string | null;
    evidence_count: number;
    evidence: Evidence | null;
  }[];
  experience: {
    id: number;
    company: string | null;
    title: string | null;
    location: string | null;
    start_date: string | null;
    end_date: string | null;
    is_current: boolean;
    date_precision: string;
    duration_months: number | null;
    responsibilities: string[];
    achievements: string[];
    skills_used: string[];
    source_verified: boolean;
    evidence: Evidence | null;
  }[];
  projects: { id: number; name: string | null; description: string | null; technologies: string[]; achievements: string[] }[];
  education: { id: number; degree: string | null; field_of_study: string | null; institution: string | null; start_year: number | null; end_year: number | null }[];
  certifications: { id: number; name: string; issuer: string | null; year: number | null }[];
  documents: {
    id: number;
    filename: string;
    status: DocStatus;
    version_number: number | null;
    is_active: boolean;
    created_at: string;
    processed_at: string | null;
    page_count: number | null;
    used_ocr: boolean;
    is_duplicate: boolean;
    source?: DocSource;
  }[];
  previous_matches: { run_id: number; job_id: number; job_title: string; rank: number; final_score: number; created_at: string }[];
  identity_suggestions: { id: number; other_candidate_id: number; reason: string }[];
}

export type RequirementKind = "required_skill" | "preferred_skill" | "responsibility" | "qualification" | "certification";

export interface SkillItem {
  name: string;
  aliases: string[];
}

export interface Requirement {
  id?: number;
  kind: RequirementKind;
  text: string;
  is_mandatory: boolean;
  is_core: boolean;
  items: SkillItem[];
  aliases?: string[];
  position?: number;
}

export type JobStatus = "draft" | "processing" | "review" | "embedding" | "ready" | "failed" | "archived";

export type CriterionKey = "required_skills" | "responsibilities" | "experience" | "preferred_skills" | "education";

export interface ScoringModel {
  version: string;
  weights: Record<CriterionKey, number>;
  bands: { min: number; key: string; label: string }[];
  credits: { documented: number; listed: number; semantic_cap: number };
  coverage_targets: { required: number; preferred: number };
}

export interface Job {
  id: number;
  title: string;
  department: string | null;
  location: string | null;
  status: JobStatus;
  source_type: "text" | "file" | "manual";
  source_filename: string | null;
  summary: string | null;
  min_experience_months: number | null;
  experience_text: string | null;
  experience_mandatory: boolean;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  confirmed_at: string | null;
  requirement_counts?: Partial<Record<RequirementKind, number>>;
  last_search_at?: string | null;
  shortlisted?: number;
}

export interface JobDetail extends Job {
  requirements: Requirement[];
  raw_text: string | null;
  soft_skills: string[];
  embedded_instructions_detected: boolean;
  processing: { status: string; type: string; attempts: number; last_error: string | null } | null;
}

export type MandatoryStatus = "met" | "requires_verification" | "missing_evidence" | "not_met" | "none";

export interface Criterion {
  label: string;
  applicable: boolean;
  score: number;
  upper: number;
  known: boolean;
  weight: number;
  detail: Record<string, unknown>;
}

export type GroupStatus = "documented" | "listed" | "semantic" | "partial" | "missing";

export interface GroupResult {
  id: number;
  name: string;
  status: GroupStatus;
  credit: number;
  matched_items: string[];
  items: string[];
  mandatory: boolean;
  evidence: string | null;
  listed_only: string[];
}

export interface SupportingEvidence {
  requirement: string;
  kind: "skill" | "responsibility";
  status?: string;
  cv_text: string;
  matched_items?: string[];
  credit?: number;
  section?: string | null;
  normalized_score?: number;
  similarity?: number | null;
}

export interface MatchResultItem {
  rank: number;
  candidate_id: number;
  candidate_name: string | null;
  current_role: string | null;
  location: string | null;
  total_experience_months: number | null;
  active_document_id: number | null;
  documented_match_score: number;
  score_upper_bound: number;
  band: "strong" | "good" | "partial" | "weak";
  band_label: string;
  evidence_coverage: number;
  relevant_experience_months: number | null;
  mandatory_requirement_status: MandatoryStatus;
  mandatory_items: { requirement: string; kind: string; status: MandatoryStatus }[];
  score_breakdown: Partial<Record<CriterionKey, number>>;
  criteria: Record<CriterionKey, Criterion>;
  retrieval: { ranks: Record<string, number>; rrf: number };
  shortlisted: boolean;
  required_groups: GroupResult[];
  preferred_groups: GroupResult[];
  matched_skills: string[];
  partial_skills: string[];
  skills_requiring_verification: string[];
  missing_skills: string[];
  matched_preferred_skills: string[];
  supporting_evidence: SupportingEvidence[];
  summary: string[];
  education?: { degree: string | null; field_of_study: string | null; institution: string | null }[];
  certifications?: string[];
}

export interface MatchRun {
  id: number;
  job_id: number;
  mode: string;
  pool_size: number;
  retrieval_stats: Record<string, number>;
  duration_ms: number | null;
  created_at: string;
  created_by: string | null;
  model_version: string | null;
  weights: Record<CriterionKey, number> | null;
  outdated: boolean;
}

export interface MatchPage {
  run: MatchRun;
  total: number;
  results: MatchResultItem[];
  /** Automatic scores only: candidates or the job are being (re)scored in the background. */
  updating?: boolean;
}

/* ------------------------------------------------------------ automatic scores */
export type Band = "strong" | "good" | "partial" | "weak";

export interface JobScoreSummary {
  job_id: number;
  job_title: string;
  score: number;
  band: Band;
  band_label: string;
  mandatory_status: MandatoryStatus;
}

export interface CandidateJobScoreItem extends JobScoreSummary {
  upper: number;
  computed_at: string;
  criteria: Record<CriterionKey, Criterion>;
}

/* ------------------------------------------------------------ e-mail pipeline */
export type GmailStatus = "not_connected" | "connected" | "error" | "reauth_required";

/** One connected Gmail mailbox. */
export interface Mailbox {
  id: number;
  email: string | null;
  label: string | null;
  /** Signs in with its own Google app (Client ID) instead of the shared one. */
  own_app: boolean;
  /** Its own Client ID; only for those who manage the inboxes (the developer, the super admin). */
  client_id: string | null;
  status: GmailStatus;
  /** Has a working sign-in (not waiting to be reconnected). */
  connected: boolean;
  enabled: boolean;
  import_since: string | null;
  last_checked_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  check_requested: boolean;
  connected_at: string | null;
  /** CVs received through this mailbox. */
  cvs_imported: number;
  /** Was allowed to send e-mail (rejection e-mails) when it was last connected. */
  can_send: boolean;
}

/** The shared Google app and every connected mailbox (Settings → Gmail). */
export interface GmailState {
  /** The shared Google app has a Client ID and secret. */
  configured: boolean;
  /** Only for the super admin. */
  client_id: string | null;
  has_client_secret: boolean;
  redirect_uri: string;
  poll_interval_seconds: number;
  max_mailboxes: number;
  /** The caller connects, edits and removes these mailboxes (the company's developers, the super admin). */
  can_manage: boolean;
  /** Whose mailboxes these are; null for the super admin until a company is picked. */
  company: CompanyRef | null;
  mailboxes: Mailbox[];
}

export type MailFetchStatus = "queued" | "running" | "completed" | "cancelled" | "failed";

/** "Fetch older CVs": one request to check a number of older e-mails of one inbox. */
export interface MailFetch {
  id: number;
  mailbox_id: number | null;
  mailbox: string;
  /** Name of the person who asked for it. */
  requested_by: string | null;
  /** E-mails to check (never checked before). */
  requested: number;
  /** Only e-mails received before this: the date the inbox started importing. */
  received_before: string;
  /** The oldest e-mail date reached so far. */
  reached: string | null;
  /** Dates of the oldest and newest e-mails it checked; null until the first one is checked. */
  oldest: string | null;
  newest: string | null;
  status: MailFetchStatus;
  checked: number;
  /** New CVs sent to processing. */
  imported: number;
  /** CVs already on file. */
  duplicates: number;
  /** E-mails without a CV attachment. */
  no_cv: number;
  /** E-mails that could not be read. */
  failed: number;
  /** No older e-mails left in the inbox. */
  exhausted: boolean;
  /** Why it stopped; while running, a temporary problem it is waiting out. */
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

/** What a fetch of one inbox would read (GET /pipeline/gmail/mailboxes/{id}/fetch-older). */
export interface FetchOlderInfo {
  mailbox_id: number;
  received_before: string;
  /** Older e-mails already checked: they are skipped. */
  already_checked: number;
  oldest_checked: string | null;
  /** Why this inbox cannot be read now, or null. */
  unavailable: string | null;
  max_request: number;
  active: MailFetch | null;
  last: MailFetch | null;
}

export interface PipelineSummary {
  mailboxes: Mailbox[];
  poll_interval_seconds: number;
  /** Fetches waiting or running, and those that finished in the last 30 minutes (newest first). */
  fetches: MailFetch[];
  /** The flow of e-mailed attachments. *_today: what arrived today. */
  counts: {
    received_total: number; received_today: number;
    read_total: number; read_today: number;
    scored_total: number; scored_today: number;
    strong_total: number; strong_today: number;
    ignored: number; ignored_today: number;
    processing: number; ready_jobs: number;
  };
}

export interface PipelineCv {
  id: number;
  /** The application e-mail it came in (one e-mail can carry several CVs). */
  message_id: number;
  received_at: string | null;
  from_name: string | null;
  from_address: string | null;
  subject: string | null;
  filename: string;
  /** The connected mailbox it arrived in. */
  mailbox: string | null;
  mailbox_id: number | null;
  decision: "imported" | "duplicate" | "ignored" | "rejected";
  status: DocStatus | "ignored" | "rejected";
  note: string | null;
  cv_score: number | null;
  cv_band: "likely" | "possible" | "unlikely" | null;
  reasons: string[];
  document_id: number | null;
  candidate_id: number | null;
  candidate_name: string | null;
  current_role: string | null;
  candidate_active: boolean;
  scores: JobScoreSummary[];
}

/** A page of a list endpoint: the rows on this page and how many match in total. */
export interface Paged<T> {
  items: T[];
  total: number;
}

/** AI summary of a candidate (written on request from the stored profile). */
export interface AISummary {
  headline: string;
  overview: string;
  strengths: { title: string; detail: string }[];
  experience_highlights: string[];
  core_skills: { name: string; evidence: "documented" | "listed" }[];
  to_verify: string[];
  interview_questions: string[];
}

export interface AISummaryState {
  summary: AISummary | null;
  created_at: string | null;
  /** The profile changed since the summary was written. */
  stale: boolean;
  /** A summary can be written now (the CV is processed and the profile has content). */
  available: boolean;
  /** Why a summary cannot be written, when it cannot. */
  reason: string | null;
}

/** Numbers only: the super admin sees how much a company holds, never what. */
export interface CompanyCounts {
  documents: { received: number; evaluated: number; evaluated_upload: number; evaluated_email: number; duplicates: number;
    failed: number; pending: number; not_cv: number; evaluated_last_30_days: number };
  candidates: { active: number; archived: number };
  jobs: { open: number; total: number; archived: number };
  scores: { computed: number; strong: number };
  users: Record<CompanyRole, { active: number; inactive: number }>;
  mailboxes: { total: number; connected: number; emails_checked: number; last_success_at: string | null };
}

/** A company's profile: everything but the region is optional. */
export interface CompanyProfile {
  /** ISO country code, e.g. "AE"; the currency follows from it. */
  region: string;
  legal_name: string | null;
  website: string | null;
  support_email: string | null;
  support_phone: string | null;
  office_address: string | null;
  vat_number: string | null;
  /** "#1a3330" */
  brand_color: string | null;
  tagline: string | null;
}

export interface Company extends CompanyProfile {
  id: number;
  name: string;
  slug: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  country: string;
  currency: string;
  logo_url: string | null;
  counts: CompanyCounts;
}

export interface Region {
  code: string;
  country: string;
  currency: string;
}
