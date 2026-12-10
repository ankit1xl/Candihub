# featureos:scheduled-reports-module@1.0.10
"""The parts a report can carry (step 1, question B), derived from Candihub's own tables (parts 1-5, 31).

Each part answers the three questions of the specification: one row can be counted or timed, somebody outside
engineering would ask about it, and it survives the exclusion list (EXCLUDED, applied first). Each has its five
facts: label, where it comes from, what one row is, how it is measured, and the one-line summary.

Roles (part 4): the page exists for the super admin (every company, plus the platform parts) and a company's
developer (its own company only, filtered on the server). Recruiters and employees get no page.

Every part is kept per company in Candihub (one product, every record has a company), so all of them follow a
company report's choice (part 156); none is greyed out by the mode. Picked people narrow only what is attributed to
a person (jobs added by, CVs uploaded by, shortlisting by, team activity); the company's own counts (CVs received,
inbox, candidates, matches, rejection e-mails) stay the whole company's, and the report says so (part 158).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.reports.model import PRODUCT

TOP_ROLE = "super_admin"
SCOPED_ROLE = "developer"
REPORT_ROLES: tuple[str, ...] = (TOP_ROLE, SCOPED_ROLE)


@dataclass(frozen=True)
class Part:
    key: str
    label: str
    group: str
    line: str               # one plain line: what the reader gets
    company_line: str       # the same line in a company report ("… of the chosen companies")
    source: str             # where it comes from (the ⓘ, the About box)
    one_row: str            # what one row is
    measured: str           # how it is measured
    summary: str            # the sentence pattern for the e-mail; app/reports/data.py writes it with real counts
    roles: tuple[str, ...] = REPORT_ROLES
    per_person: bool = False  # follows picked people (company mode)
    locked_reason: str | None = None   # shown read-only to roles that cannot tick it (part 5)


GROUPS: tuple[str, ...] = ("CV intake", "Candidates", "Jobs and matching", "Team", "Platform")

PARTS: tuple[Part, ...] = (
    Part("cvs_received", "CVs received", "CV intake",
         "How many CVs arrived, and how many were uploaded or came in by e-mail",
         "How many CVs arrived at each chosen company",
         "candidate_documents, by created_at in the period", "One CV file added to Candihub",
         "Count, split by how it arrived (upload or HR inbox) and what became of it",
         "{n} CVs arrived: {uploaded} uploaded and {emailed} from the HR inbox.", per_person=True),
    Part("cv_reading", "CV reading", "CV intake",
         "How many CVs the AI read, how long it took, and how many it could not read",
         "How many CVs the AI read for each chosen company",
         "candidate_documents (status, processed_at) and processing_jobs of type cv_process",
         "One CV read by the AI", "Count by result, and the median time from arrival to read",
         "{read} CVs read; {failed} could not be read; median time to read {median}."),
    Part("hr_inbox", "HR inbox", "CV intake",
         "What reached the connected inboxes, and what was taken in as a CV",
         "What reached each chosen company's inboxes",
         "mail_messages and mail_attachments (decision), mail_connections (status)",
         "One e-mail that reached a connected inbox",
         "Count of e-mails, and of attachments by decision: taken in, duplicate, skipped, refused",
         "{emails} e-mails reached the inboxes; {imported} attachments were taken in as CVs."),
    Part("candidates", "Candidates", "Candidates",
         "How many candidates were added, and how many are on file",
         "How many candidates each chosen company added",
         "candidates (created_at, status)", "One candidate on file",
         "Count of new candidates in the period, and of candidates on file and archived now",
         "{new} candidates added; {on_file} on file."),
    Part("duplicates", "Possible duplicates", "Candidates",
         "How many possible duplicate candidates were found and settled",
         "Possible duplicates found and settled at each chosen company",
         "identity_matches (status, resolved_by, resolved_at)", "A pair of candidate records that may be one person",
         "Count found in the period, and settled split by who settled it: merged by a person, dismissed by a person",
         "{found} possible duplicates found; {merged} merged and {dismissed} dismissed by a person; {waiting} waiting."),
    Part("jobs", "Jobs", "Jobs and matching",
         "Which jobs are open, and how far each has come",
         "Which jobs each chosen company has open",
         "job_descriptions (status, created_at, created_by)", "One job description",
         "Count by status, new in the period; per job: candidates scored, good matches, shortlisted",
         "{ready} jobs open; {new} added in the period.", per_person=True),
    Part("matches", "Match quality", "Jobs and matching",
         "How many candidates match each open job well",
         "How many candidates match the chosen companies' open jobs well",
         "candidate_job_scores (band, final_score) for jobs that are open", "One candidate's score against one job",
         "Count by score band (Strong 80+, Good 65+, Partial 50+, Weak), the band table printed",
         "{strong} strong and {good} good matches across {jobs} open jobs."),
    Part("shortlists", "Shortlists", "Jobs and matching",
         "How many candidates were shortlisted, for which jobs, and by whom",
         "How many candidates each chosen company shortlisted",
         "shortlist_candidates (added_at, added_by) with shortlists and job_descriptions",
         "One candidate added to a job's shortlist", "Count added in the period, per job and per team member",
         "{n} candidates shortlisted for {jobs} jobs.", per_person=True),
    Part("rejections", "Rejection e-mails", "Jobs and matching",
         "How many applicants were told they were not selected, and how many are waiting",
         "Rejection e-mails of each chosen company",
         "mail_rejections (status, due day, sent_at)", "One rejection e-mail to an applicant",
         "Count by result (sent, skipped, failed, held, scheduled), and overdue: past its due day and not sent",
         "{sent} rejection e-mails sent; {waiting} waiting; {overdue} past their due day."),
    Part("team", "Team activity", "Team",
         "Who on the team uses Candihub, and who has gone quiet",
         "How many of their people really used Candihub in the last 30 days",
         "users (role, is_active, created_at) and sign-ins from the audit log (auth.login)",
         "One team member's account", "Count of accounts, active (signed in during the last 30 days), new, "
         "switched off and gone quiet, by role",
         "{active} of {accounts} team members signed in during the last 30 days.", per_person=True),
    Part("companies", "Companies", "Platform",
         "How many companies use Candihub, and how many joined",
         "The chosen companies, side by side",
         "companies (created_at, is_active) and users per company", "One company",
         "Count of companies, new in the period and switched off, with team members per company",
         "{n} companies; {new} joined in the period.", roles=(TOP_ROLE,),
         locked_reason="Only the super admin sees every company."),
    Part("page_speed", "Page speed", "Platform",
         "How fast pages open, and which slow pages were dealt with",
         "How fast pages open for each chosen company",
         "perf_loads (page opens) and perf_incidents (slow pages)", "One page opened by a company member",
         "Median and 95th-percentile time to open; slow pages opened and settled, split by who settled them",
         "Pages opened in a median of {median}; {incidents} slow-page alerts, {settled} settled.",
         roles=(TOP_ROLE,), locked_reason="Page speed is watched by the super admin."),
)

PART_KEYS: tuple[str, ...] = tuple(p.key for p in PARTS)
BY_KEY: dict[str, Part] = {p.key: p for p in PARTS}

# Never offered, whatever is asked (part 2). Said once in the build report and in every report's notes.
EXCLUDED: tuple[str, ...] = (
    "users.password_hash, login codes and sessions (secrets)",
    "mail_connections tokens and Google app secrets, smtp_servers passwords, AI keys (credentials)",
    "candidates' names, e-mails, phones, addresses and links (personal data of people who are not the recipient)",
    "candidate_documents text and files, candidate profiles, AI summaries (what a CV says)",
    "mail_messages subjects, bodies and sender addresses; rejection e-mail texts and addresses (message contents)",
    "shortlist notes, job notes and notifications text (what a person wrote)",
    "audit_logs details and IP addresses; staff e-mail addresses (personal data)",
    "export files and search documents (copies of the above)",
)

# Ready starts for the new-report window (parts 8, 168), per role. Custom report always comes first.
@dataclass(frozen=True)
class Start:
    key: str
    label: str
    line: str
    cadence: str
    parts: tuple[str, ...]
    sheets: tuple[str, ...] = ()
    roles: tuple[str, ...] = REPORT_ROLES
    mode: str = "business"
    formats: tuple[str, ...] = ("pdf",)


STARTS: tuple[Start, ...] = (
    Start("weekly_hiring", "Weekly hiring summary", "CVs in, matches and shortlists, every Monday", "weekly",
          ("cvs_received", "cv_reading", "jobs", "matches", "shortlists", "rejections")),
    Start("daily_intake", "Daily CV intake", "What arrived yesterday and whether it was read", "daily",
          ("cvs_received", "cv_reading", "hr_inbox")),
    Start("monthly_team", "Monthly team activity", "Who used Candihub last month, with logins in Excel", "monthly",
          ("team",), ("login_history",), mode="companies", formats=("xlsx",)),
    Start("weekly_platform", "Weekly platform overview", "Every company's intake and page speed", "weekly",
          ("companies", "cvs_received", "jobs", "team", "page_speed"), ("by_company",), roles=(TOP_ROLE,)),
)

PRODUCTS: tuple[str, ...] = (PRODUCT,)   # one product: the product filter shows it, fixed


def parts_for(role: str | None) -> list[Part]:
    """The parts a role is offered, in catalogue order (part 48: a list built per role, not one list with some of it
    disabled): the developer gets the parts that mean something inside one company, the super admin every part. A
    part's ``locked_reason`` travels with it as its lock label (part 5)."""
    return [p for p in PARTS if role in p.roles] if role in REPORT_ROLES else []


def allowed(role: str | None, key: str) -> bool:
    p = BY_KEY.get(key)
    return p is not None and role in p.roles


@dataclass
class TrackMapping:
    """How Candihub fills the Summary board's slots (spec "Mapping your project onto the board")."""

    track_a: str = "Jobs: a job a team member added; done when it has a shortlist"
    track_a_steps: tuple[str, ...] = ("Added", "Read by AI", "Candidates scored", "Good match found", "Shortlisted")
    track_a_overdue: str = "Not counted: Candihub sets no deadline on a job"
    track_b: str = ("Rejection e-mails: the answer each applicant gets; passed = sent, failed = failed, "
                    "not checked yet = scheduled or held before its due day")
    track_b_overdue: str = "Past its due day (the company's own rejection delay) and not sent"
    groups_company: str = "Jobs"
    groups_platform: str = "Companies"
    types: tuple[str, ...] = ("Strong match", "Good match", "Partial match", "Weak match")
    people: str = "Team members (the person who added the job)"
    extra: list[str] = field(default_factory=list)


TRACKS = TrackMapping()
