"""Rejection e-mails: a polite "not selected" e-mail to people whose e-mailed CV scored low.

Set up by recruiters in Settings → Rejection e-mails (stored in ``app_settings`` under ``rejections``):

* **When**: a set number of days (1 to 90) after the CV arrived.
* **Who**: CVs whose score for the role they applied for is in the bands ticked (Weak, Partial, Good; Strong is
  never offered).
* **What**: a template (subject and message) with fill-ins such as ``{first_name}`` and ``{role}``.

How one application e-mail (``mail_messages``) is decided:

1. Only e-mails received while the feature is on count (``enabled_since``), so switching it on never writes to
   everyone already in the list.
2. **The role** they applied for: the one a recruiter chose; else the open role named in the e-mail subject; else
   the open role their CV scores best for.
3. **Not sent** when: the candidate is on a shortlist, archived or deleted; the e-mail holds CVs of several people;
   the sender is a no-reply or system address, one of the inboxes, a team member, the company's own domain, or the
   e-mail was forwarded; a rejection for that role already went to that address; or the score is outside the bands.
4. On the due day it is decided again with the current data, then sent **as a new e-mail** from the inbox that
   received the CV to the address it came from (Gmail API, ``gmail.send``).

Sending is safe to repeat: each e-mail has its own Message-ID, and before trying again after an error the inbox's Sent
folder is searched for it, so a reply that got lost on the way never causes a second e-mail. Every e-mail is recorded
in ``mail_rejections`` (sent, skipped with the reason, failed). Gmail's daily sending limits are respected.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from typing import Any

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app import tenancy
from app.db import engine, session_scope
from app.mail import gmail
from app.mail import poller
from app.matching import config as C
from app.models import (
    Company,
    CompanySetting,
    Candidate,
    CandidateDocument,
    CandidateJobScore,
    JobDescription,
    MailAttachment,
    MailConnection,
    MailMessage,
    MailRejection,
    Shortlist,
    ShortlistCandidate,
    User,
)
from app.services import crypto, notifications

log = logging.getLogger("ats.mail")

ROW = "rejections"
BANDS = ("weak", "partial", "good")          # Strong matches are never rejected automatically
BAND_LABEL = {key: label for _, key, label in C.BANDS}
DAYS_RANGE = (1, 90)
MAX_SUBJECT = 200
MAX_BODY = 5000
MAX_COMPANY = 100
PLACEHOLDERS = {
    "first_name": "First name",
    "full_name": "Full name",
    "role": "Role applied for",
    "company": "Company name",
    "applied_date": "Date the CV arrived",
}
DEFAULT_SUBJECT = "Your application for {role} at {company}"
DEFAULT_BODY = (
    "Dear {first_name},\n\n"
    "Thank you for your interest in the {role} position at {company} and for taking the time to send us your "
    "application.\n\n"
    "After careful review, we regret to inform you that you have not been selected to move forward for this role. "
    "This was not an easy decision, as we receive many applications from talented people.\n\n"
    "We appreciate your interest in {company} and encourage you to apply for future openings that match your skills "
    "and experience.\n\n"
    "We wish you every success in your job search.\n\n"
    "Kind regards,\n"
    "The {company} Hiring Team"
)
DEFAULTS: dict[str, Any] = {
    "enabled": False, "enabled_since": None, "days": 14, "bands": ["weak"], "company": "",
    "subject": DEFAULT_SUBJECT, "body": DEFAULT_BODY,
}

DAILY_LIMIT = 300                       # per inbox and 24 hours; Gmail allows 500 (2,000 for Workspace) in all
MAX_ATTEMPTS = 5
BACKOFF = (timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=6))
WAIT_AGAIN = timedelta(minutes=15)      # a waiting e-mail is looked at again after this
SCORE_GRACE = timedelta(days=3)         # a CV still being read or scored after its due day is left out after this
MAX_LATE = timedelta(days=30)           # nothing goes out more than 30 days after its due day
STALE_SENDING = timedelta(minutes=15)
PASS_EVERY = 30.0                       # seconds between passes when nothing was sent
PASS_ASSESS = 200                       # due e-mails looked at per pass
PASS_SENDS = 20                         # e-mails sent per pass
LOCK_KEY = 724102
FINAL = ("sent", "skipped", "failed")
PENDING_DOC = ("uploaded", "queued", "extracting_text", "processing_ai", "generating_embeddings")
FREE_MAIL = frozenset((
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com", "ymail.com",
    "icloud.com", "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com", "pm.me", "zoho.com", "zohomail.com",
    "yandex.com", "gmx.com", "gmx.net", "mail.com", "rediffmail.com", "hey.com", "fastmail.com", "tutanota.com",
))
_NO_REPLY = re.compile(r"^(no-?reply|do-?not-?reply|donotreply|mailer-daemon|postmaster|bounces?|notifications?|"
                       r"alerts?|auto-?confirm|system|daemon)([+._-].*)?$")
_FORWARDED = re.compile(r"^\s*(fwd?|fw)\s*:", re.IGNORECASE)
_EMAIL = re.compile(r"^[^@\s<>\"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")
_FILL = re.compile(r"\{([^{}]*)\}")

_last_pass = 0.0


def now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- settings
def _company_id(db: Session) -> int:
    cid = tenancy.company_id(db)
    if cid is None:
        raise RuntimeError("Rejection e-mails are set up per company")
    return cid


def load(db: Session) -> dict[str, Any]:
    """The company's settings. The company name in the template defaults to the company's own name."""
    cid = _company_id(db)
    row = db.get(CompanySetting, (cid, ROW))
    out = dict(DEFAULTS)
    if row is not None and isinstance(row.value, dict):
        out.update({k: v for k, v in row.value.items() if k in DEFAULTS})
    if not out.get("company"):
        out["company"] = db.execute(select(Company.name).where(Company.id == cid)).scalar_one_or_none() or ""
    return out


def enabled_since(settings: dict[str, Any]) -> datetime | None:
    if not settings.get("enabled") or not settings.get("enabled_since"):
        return None
    try:
        at = datetime.fromisoformat(str(settings["enabled_since"]))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def clean_template(subject: Any, body: Any, company: Any) -> tuple[str, str, str]:
    """The template as stored (spaces tidied), checked. Raises ValueError with a message for the recruiter."""
    for name, value in (("The subject", subject), ("The message", body), ("The company name", company)):
        if not isinstance(value, str):
            raise ValueError(f"{name} must be text")
    subject, company = " ".join(subject.split()), " ".join(company.split())
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    body = "\n".join(line.rstrip() for line in lines).strip("\n")
    check_template(subject, body, company)
    return subject, body, company


def check_template(subject: str, body: str, company: str) -> None:
    """Raise ValueError with a message for the recruiter when the template cannot be used."""
    if not subject:
        raise ValueError("Enter a subject")
    if len(subject) > MAX_SUBJECT:
        raise ValueError(f"The subject can be at most {MAX_SUBJECT} characters")
    if not body.strip():
        raise ValueError("Enter the message")
    if len(body) > MAX_BODY:
        raise ValueError(f"The message can be at most {MAX_BODY:,} characters")
    if len(company) > MAX_COMPANY:
        raise ValueError(f"The company name can be at most {MAX_COMPANY} characters")
    for name in _FILL.findall(subject) + _FILL.findall(body):
        if name not in PLACEHOLDERS:
            allowed = ", ".join("{" + k + "}" for k in PLACEHOLDERS)
            raise ValueError(f"{{{name}}} is not a fill-in this template knows. Use {allowed}")
    if not company and any("{company}" in t for t in (subject, body)):
        raise ValueError("Enter your company name: the template uses {company}")


def clean(raw: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """The settings to store: ``raw`` over ``current``, checked. Raises ValueError with a message for the recruiter."""
    merged = {**current, **{k: v for k, v in raw.items() if k in DEFAULTS and k != "enabled_since"}}
    enabled = merged["enabled"]
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be true or false")
    days = merged["days"]
    if isinstance(days, bool) or not isinstance(days, int) or not DAYS_RANGE[0] <= days <= DAYS_RANGE[1]:
        raise ValueError(f"Choose a number of days from {DAYS_RANGE[0]} to {DAYS_RANGE[1]}")
    bands = merged["bands"]
    if not isinstance(bands, list) or not bands or any(b not in BANDS for b in bands):
        raise ValueError("Choose at least one of Weak, Partial or Good match")
    subject, body, company = clean_template(merged["subject"], merged["body"], merged["company"])
    since = current.get("enabled_since") if current.get("enabled") else None
    if enabled and not since:
        since = now().isoformat()  # only e-mails received from now on count
    return {"enabled": enabled, "enabled_since": since if enabled else None, "days": days,
            "bands": [b for b in BANDS if b in bands], "company": company, "subject": subject, "body": body}


def save(db: Session, raw: dict[str, Any], user_id: int | None) -> tuple[dict[str, Any], list[str]]:
    """Store the settings. Returns them and the names of what changed."""
    current = load(db)
    value = clean(raw, current)
    changed = [k for k in DEFAULTS if value.get(k) != current.get(k) and k != "enabled_since"]
    stmt = insert(CompanySetting).values(company_id=_company_id(db), key=ROW, value=value, updated_by=user_id)
    db.execute(stmt.on_conflict_do_update(index_elements=["company_id", "key"],
                                          set_={"value": value, "updated_by": user_id, "updated_at": func.now()}))
    return value, changed


# ---------------------------------------------------------------- the template
def render(template: str, values: dict[str, str]) -> str:
    return _FILL.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def names(candidate_name: str | None, from_name: str | None) -> tuple[str, str]:
    """(full name, first name) for the greeting: the name on the CV, else the sender's name, else "Candidate"."""
    for raw in (candidate_name, from_name):
        name = " ".join((raw or "").replace('"', " ").split())
        if not name or "@" in name or not any(ch.isalpha() for ch in name):
            continue
        if name.isupper() or name.islower():
            name = " ".join(w[:1].upper() + w[1:].lower() for w in name.split())  # "JANE DOE" -> "Jane Doe"
        return name, name.split()[0]
    return "Candidate", "Candidate"


def day_text(at: datetime | None) -> str:
    if at is None:
        return ""
    at = at.astimezone(timezone.utc)
    return f"{at.day} {at:%B %Y}"


def values_for(full_name: str, first_name: str, role: str, company: str, applied: datetime | None) -> dict[str, str]:
    return {"first_name": first_name, "full_name": full_name, "role": role, "company": company,
            "applied_date": day_text(applied)}


def sample_values(company: str, role: str | None = None) -> dict[str, str]:
    return values_for("Alex Morgan", "Alex", role or "Software Engineer", company, now() - timedelta(days=14))


def build_email(sender: str, to: str, to_name: str | None, subject: str, body: str, company: str,
                message_id: str | None = None) -> tuple[bytes, str]:
    """The e-mail as bytes for Gmail, and its Message-ID. Raises ValueError for an address that cannot be used."""
    msg = EmailMessage()
    if not _EMAIL.fullmatch(to or ""):
        raise ValueError(f"Not a usable e-mail address: {to}")
    try:
        msg["From"] = Address(display_name=company or "", addr_spec=sender)
        msg["To"] = Address(display_name=" ".join((to_name or "").split()), addr_spec=to)
    except (ValueError, IndexError, MessageError) as exc:
        raise ValueError(f"Not a usable e-mail address: {to}") from exc
    msg["Subject"] = " ".join(subject.split())
    msg["Date"] = format_datetime(now())
    mid = message_id or make_msgid(domain=sender.rsplit("@", 1)[-1])
    msg["Message-ID"] = mid
    msg["Auto-Submitted"] = "auto-generated"     # RFC 3834: no auto-replies in return
    msg["X-Auto-Response-Suppress"] = "All"
    msg.set_content(body)
    return msg.as_bytes(), mid


# ---------------------------------------------------------------- the role they applied for
def _words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9+#]+", value.lower())


def roles_in_subject(subject: str | None, jobs: dict[int, str]) -> list[int]:
    """Open roles whose title appears in the subject, word for word ("Application: Java Developer" names
    "Java Developer (Remote)"). The longest titles win, so "Java Developer" beats "Developer"."""
    words = _words(subject or "")
    best, found = 0, []
    for job_id, title in jobs.items():
        tw = _words(re.sub(r"\([^)]*\)", " ", title or ""))
        if not tw or len("".join(tw)) < 3 or len(tw) > len(words):
            continue
        n = len(tw)
        if any(words[i:i + n] == tw for i in range(len(words) - n + 1)):
            if n > best:
                best, found = n, [job_id]
            elif n == best:
                found.append(job_id)
    return found


# ---------------------------------------------------------------- deciding
@dataclass
class Assessment:
    """What happens to one application e-mail, decided from the current data.

    ``state``: planned (goes out on ``due_at``), not_planned (with ``reason``), waiting (for something temporary:
    ``reason``), held (a recruiter said "Don't send"), sending, sent, skipped, failed (the outcome on record),
    off (the feature is switched off), not_covered (received before it was switched on)."""

    message_id: int
    state: str
    reason: str | None = None
    due_at: datetime | None = None
    received_at: datetime | None = None
    connection_id: int | None = None
    mailbox: str | None = None
    to_address: str | None = None
    to_name: str | None = None
    candidate_id: int | None = None
    full_name: str = "Candidate"
    first_name: str = "Candidate"
    job_id: int | None = None
    role_title: str | None = None
    role_source: str | None = None       # recruiter | subject | best
    chosen_by: int | None = None
    score: float | None = None
    band: str | None = None
    sent_at: datetime | None = None
    subject: str | None = None
    attempts: int = 0
    held_by: int | None = None
    held_at: datetime | None = None
    last_error: str | None = None
    give_up: bool = False                 # waiting, but too long after the due day: skip it


@dataclass
class _Facts:
    settings: dict[str, Any]
    at: datetime
    rows: dict[int, MailRejection] = field(default_factory=dict)
    docs: dict[int, list[tuple[str | None, int | None]]] = field(default_factory=dict)   # message -> (status, cand)
    candidates: dict[int, tuple[str | None, str]] = field(default_factory=dict)        # id -> (name, status)
    shortlisted: dict[int, str] = field(default_factory=dict)                          # candidate -> job title
    jobs: dict[int, str] = field(default_factory=dict)                                 # open roles
    scores: dict[tuple[int, int], float] = field(default_factory=dict)                 # (candidate, job) -> score
    connections: dict[int, MailConnection] = field(default_factory=dict)
    inboxes: set[str] = field(default_factory=set)
    team: set[str] = field(default_factory=set)
    sent_pairs: dict[tuple[str, int], datetime | None] = field(default_factory=dict)  # (address, job) -> sent at
    sent_today: dict[str, int] = field(default_factory=dict)                           # inbox -> sent in 24 hours


def _facts(db: Session, messages: list[MailMessage], settings: dict[str, Any], at: datetime) -> _Facts:
    f = _Facts(settings=settings, at=at)
    ids = [m.id for m in messages]
    if not ids:
        return f
    f.rows = {r.message_id: r for r in db.execute(select(MailRejection).where(MailRejection.message_id.in_(ids))).scalars()}
    doc, orig = aliased(CandidateDocument), aliased(CandidateDocument)
    for mid, status, orig_status, cand in db.execute(
        select(MailAttachment.message_id, doc.status, orig.status, func.coalesce(doc.candidate_id, orig.candidate_id))
        .outerjoin(doc, doc.id == MailAttachment.document_id)
        .outerjoin(orig, orig.id == doc.duplicate_of_document_id)
        .where(MailAttachment.message_id.in_(ids), MailAttachment.decision.in_(("imported", "duplicate")))
    ).all():
        effective = "not_cv" if "not_cv" in (status, orig_status) else (orig_status if status == "duplicate" else status)
        f.docs.setdefault(mid, []).append((effective, cand))
    cand_ids = {c for items in f.docs.values() for _, c in items if c is not None}
    if cand_ids:
        f.candidates = {cid: (name, status) for cid, name, status in db.execute(
            select(Candidate.id, Candidate.full_name, Candidate.status).where(Candidate.id.in_(cand_ids))).all()}
        for cid, title in db.execute(
            select(ShortlistCandidate.candidate_id, JobDescription.title)
            .join(Shortlist, Shortlist.id == ShortlistCandidate.shortlist_id)
            .join(JobDescription, JobDescription.id == Shortlist.job_id)
            .where(ShortlistCandidate.candidate_id.in_(cand_ids)).order_by(ShortlistCandidate.added_at)
        ).all():
            f.shortlisted.setdefault(cid, title)
        f.scores = {(cid, jid): score for cid, jid, score in db.execute(
            select(CandidateJobScore.candidate_id, CandidateJobScore.job_id, CandidateJobScore.final_score)
            .join(JobDescription, and_(JobDescription.id == CandidateJobScore.job_id, JobDescription.status == "ready",
                                       JobDescription.score_spec_hash == CandidateJobScore.spec_hash))
            .where(CandidateJobScore.candidate_id.in_(cand_ids))).all()}
    f.jobs = dict(db.execute(select(JobDescription.id, JobDescription.title).where(JobDescription.status == "ready")).all())
    f.connections = {c.id: c for c in db.execute(select(MailConnection)).scalars()}
    f.inboxes = {c.email.lower() for c in f.connections.values() if c.email}
    f.team = {e.lower() for e in db.execute(select(User.email)).scalars() if e}
    addresses = {(m.from_address or "").lower() for m in messages if m.from_address}
    if addresses:
        for to, job_id, sent_at in db.execute(
            select(func.lower(MailRejection.to_address), MailRejection.job_id, MailRejection.sent_at)
            .where(MailRejection.status.in_(("sending", "sent")), MailRejection.job_id.is_not(None),
                   func.lower(MailRejection.to_address).in_(addresses))).all():
            f.sent_pairs[(to, job_id)] = sent_at
    f.sent_today = {mb: n for mb, n in db.execute(
        select(func.lower(MailRejection.from_address), func.count())
        .where(or_(and_(MailRejection.status == "sent", MailRejection.sent_at >= at - timedelta(hours=24)),
                   MailRejection.status == "sending"))
        .group_by(func.lower(MailRejection.from_address))).all() if mb}
    return f


def inbox_problem(conn: MailConnection | None) -> str | None:
    """Why rejection e-mails cannot go out from this inbox now, or None."""
    if conn is None:
        return "The inbox that received it was removed"
    if not poller.is_connected(conn):
        return "The inbox is disconnected. Reconnect it in Settings → Gmail"
    if not conn.enabled:
        return "The inbox is switched off in Settings → Gmail"
    if not conn.can_send:
        return "The inbox is not allowed to send e-mail yet. Reconnect it in Settings → Gmail and allow sending"
    return None


def _sender_problem(m: MailMessage, f: _Facts) -> str | None:
    address = (m.from_address or "").strip().lower()
    if not address or not _EMAIL.fullmatch(address):
        return "The sender's address is missing or not valid"
    local, domain = address.rsplit("@", 1)
    if _NO_REPLY.fullmatch(local):
        return "Sent from a no-reply or system address"
    if address in f.inboxes:
        return "Sent from one of your own inboxes"
    if address in f.team:
        return "Sent by a member of your team (a forwarded CV)"
    own = (m.mailbox or "").lower().rsplit("@", 1)[-1]
    if own and domain == own and domain not in FREE_MAIL:
        return "Sent from your own company's domain (likely a forwarded CV)"
    if _FORWARDED.match(m.subject or ""):
        return "A forwarded e-mail: the sender is not the applicant"
    return None


def _assess(m: MailMessage, f: _Facts) -> Assessment:
    s, at = f.settings, f.at
    received = m.received_at or m.created_at
    a = Assessment(message_id=m.id, state="planned", received_at=received, connection_id=m.connection_id,
                   mailbox=m.mailbox, to_address=(m.from_address or "").strip().lower() or None, to_name=m.from_name)
    row = f.rows.get(m.id)
    if row is not None:
        a.chosen_by, a.attempts, a.last_error = row.chosen_by, row.attempts, row.last_error
        a.held_by, a.held_at = row.held_by, row.held_at
        if row.status in FINAL or row.status == "sending":
            a.state, a.reason, a.sent_at = row.status, row.reason, row.sent_at
            a.candidate_id, a.job_id, a.role_title, a.band, a.score = (row.candidate_id, row.job_id, row.role_title,
                                                                       row.band, row.score)
            a.to_address, a.to_name, a.subject = row.to_address or a.to_address, row.to_name or a.to_name, row.subject
            if row.to_name or row.candidate_id:
                a.full_name, a.first_name = names(row.to_name, None)
            return a
    since = enabled_since(s)
    if since is None:
        a.state = "off"
    elif received is None or received < since:
        a.state, a.reason = "not_covered", "Received before rejection e-mails were switched on"
    if received is not None:
        a.due_at = received + timedelta(days=int(s["days"]))

    # The candidate behind the CV(s) in this e-mail.
    docs = f.docs.get(m.id, [])
    cands = {c for st, c in docs if c is not None and st not in ("not_cv",)}
    pending = any(st in PENDING_DOC for st, _ in docs)
    if len(cands) == 1:
        a.candidate_id = next(iter(cands))
        a.full_name, a.first_name = names(f.candidates.get(a.candidate_id, (None, ""))[0], m.from_name)
    else:
        a.full_name, a.first_name = names(None, m.from_name)

    # The role: chosen by a recruiter, else named in the subject, else the best score.
    if a.candidate_id is not None:
        chosen = row.chosen_job_id if row is not None else None
        if chosen is not None and chosen in f.jobs:
            a.job_id, a.role_source = chosen, "recruiter"
        else:
            named = roles_in_subject(m.subject, f.jobs)
            if named:
                a.job_id = max(named, key=lambda j: (f.scores.get((a.candidate_id, j), -1.0), -j))
                a.role_source = "subject"
            else:
                scored = [(score, -jid, jid) for (cid, jid), score in f.scores.items() if cid == a.candidate_id]
                if scored:
                    a.job_id, a.role_source = max(scored)[2], "best"
        if a.job_id is not None:
            a.role_title = f.jobs.get(a.job_id)
            a.score = f.scores.get((a.candidate_id, a.job_id))
            if a.score is not None:
                a.band = C.band(a.score)[0]

    if a.state in ("off", "not_covered"):
        return a
    if row is not None and row.status == "held":
        a.state = "held"
        return a

    def no(reason: str) -> Assessment:
        a.state, a.reason = "not_planned", reason
        return a

    def wait(reason: str, grace: timedelta = MAX_LATE) -> Assessment:
        a.state, a.reason = "waiting", reason
        a.give_up = a.due_at is not None and at > a.due_at + grace
        return a

    if m.connection_id is None:
        return no("The inbox that received it was removed")
    if problem := _sender_problem(m, f):
        return no(problem)
    if len(cands) > 1:
        return no("The e-mail holds CVs of more than one person")
    if not cands:
        if pending:
            return wait("The CV is still being read", SCORE_GRACE)
        if any(st == "failed" for st, _ in docs):
            return no("The CV could not be read")
        return no("No CV on file for this e-mail")
    cstatus = f.candidates.get(a.candidate_id, (None, "deleted"))[1]
    if cstatus == "deleted":
        return no("The candidate was deleted")
    if cstatus != "active":
        return no("The candidate is archived")
    if a.candidate_id in f.shortlisted:
        return no(f"Shortlisted for {f.shortlisted[a.candidate_id]}")
    if pending:
        return wait("The CV is still being read", SCORE_GRACE)
    if not f.jobs:
        return no("There is no open role to compare the CV with")
    if a.job_id is None or a.score is None:
        return wait("The CV is being scored against the open roles", SCORE_GRACE)
    if a.band not in s["bands"]:
        return no(f"{BAND_LABEL.get(a.band, a.band)} for {a.role_title}: not one of the scores chosen for rejection e-mails")
    sent = f.sent_pairs.get(((a.to_address or ""), a.job_id), False)
    if sent is not False:
        return no(f"A rejection for {a.role_title} already went to this address"
                  + (f" on {day_text(sent)}" if isinstance(sent, datetime) else ""))
    conn = f.connections.get(m.connection_id)
    if problem := inbox_problem(conn):
        return wait(problem)
    if a.due_at is not None and a.due_at <= at and conn is not None and conn.email \
            and f.sent_today.get(conn.email.lower(), 0) >= DAILY_LIMIT:
        return wait(f"This inbox sent {DAILY_LIMIT} rejection e-mails in the last 24 hours. The rest go out later")
    if row is not None and row.next_attempt_at is not None and row.next_attempt_at > at and row.attempts:
        a.reason = f"Trying again after an error: {row.last_error}" if row.last_error else None
    return a


def assess(db: Session, messages: list[MailMessage], settings: dict[str, Any] | None = None,
           at: datetime | None = None) -> list[Assessment]:
    settings = settings if settings is not None else load(db)
    f = _facts(db, messages, settings, at or now())
    return [_assess(m, f) for m in messages]


def assess_one(db: Session, message: MailMessage) -> Assessment:
    return assess(db, [message])[0]


# ---------------------------------------------------------------- sending (the worker)
def run_due(force: bool = False) -> bool:
    """One pass: decide the e-mails whose day has come and send those that should go. True when something was sent
    (the caller then comes back soon). Runs in one process at a time and at most every ``PASS_EVERY`` seconds when
    there was nothing to send."""
    global _last_pass
    if not force and time.monotonic() - _last_pass < PASS_EVERY:
        return False
    _last_pass = time.monotonic()
    with engine.connect() as lock_conn:
        got = bool(lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar())
        lock_conn.commit()
        if not got:
            return False
        try:
            busy = False
            for company_id in _active_companies():
                with tenancy.use(tenancy.company(company_id)):  # each company's e-mails, settings and inboxes
                    try:
                        busy = _pass() or busy
                    except Exception:  # noqa: BLE001 - one company's problem must not hold up the others
                        log.exception("rejection e-mails of company %s failed", company_id)
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
            lock_conn.commit()
    if busy:
        _last_pass = 0.0
    return busy


def _active_companies() -> list[int]:
    with session_scope() as db:
        return list(db.execute(select(Company.id).where(Company.is_active.is_(True)).order_by(Company.id)).scalars())


def _recover_stale() -> None:
    """A server that stopped while sending leaves the e-mail "sending": try again, after checking the Sent folder."""
    with session_scope() as db:
        db.execute(text(
            "UPDATE mail_rejections SET status = 'scheduled', attempts = attempts + 1, next_attempt_at = now(), "
            "last_error = 'The server stopped while sending', updated_at = now() "
            "WHERE status = 'sending' AND updated_at < now() - make_interval(secs => :s)"),
            {"s": int(STALE_SENDING.total_seconds())})


def _due_messages(db: Session, settings: dict[str, Any], at: datetime) -> list[MailMessage]:
    since = enabled_since(settings)
    if since is None:
        return []
    r = aliased(MailRejection)
    cutoff = at - timedelta(days=int(settings["days"]))
    return list(db.execute(
        select(MailMessage).outerjoin(r, r.message_id == MailMessage.id)
        .where(MailMessage.status == "processed", MailMessage.received_at >= since, MailMessage.received_at <= cutoff,
               or_(r.id.is_(None), and_(r.status == "scheduled",
                                        or_(r.next_attempt_at.is_(None), r.next_attempt_at <= at))))
        .order_by(MailMessage.received_at, MailMessage.id).limit(PASS_ASSESS)).scalars())


def open_messages(db: Session, settings: dict[str, Any], limit: int = 5000) -> list[MailMessage]:
    """E-mails covered by the feature whose rejection is not decided yet (planned, waiting, held, being sent),
    oldest first."""
    since = enabled_since(settings)
    if since is None:
        return []
    r = aliased(MailRejection)
    return list(db.execute(
        select(MailMessage).outerjoin(r, r.message_id == MailMessage.id)
        .where(MailMessage.status == "processed", MailMessage.received_at >= since,
               or_(r.id.is_(None), r.status.in_(("scheduled", "held", "sending"))))
        .order_by(MailMessage.received_at, MailMessage.id).limit(limit)).scalars())


def _record(db: Session, a: Assessment, status: str, **values: Any) -> None:
    """Write the row of one e-mail (insert or update), unless it is held, being sent or decided meanwhile."""
    data = {"candidate_id": a.candidate_id, "status": status, "updated_at": now(), **values}
    stmt = insert(MailRejection).values(message_id=a.message_id, **data)
    db.execute(stmt.on_conflict_do_update(
        index_elements=["message_id"], set_=data, where=MailRejection.status == "scheduled"))


def _pass() -> bool:
    _recover_stale()
    at = now()
    with session_scope() as db:
        settings = load(db)
        messages = _due_messages(db, settings, at)
        if not messages:
            return False
        decided = assess(db, messages, settings, at)
        to_send: list[Assessment] = []
        for a in decided:
            if a.state == "planned":
                to_send.append(a)
            elif a.state == "not_planned":
                _record(db, a, "skipped", reason=a.reason, job_id=a.job_id, role_title=a.role_title, band=a.band,
                        score=a.score, to_address=a.to_address)
            elif a.state == "waiting":
                if a.give_up:
                    _record(db, a, "skipped", reason=f"Not sent: {a.reason[0].lower()}{a.reason[1:]}"
                            if a.reason else "Not sent", job_id=a.job_id, role_title=a.role_title)
                else:
                    _record(db, a, "scheduled", next_attempt_at=at + WAIT_AGAIN)
    sent = failed = 0
    for a in to_send:
        if sent + failed >= PASS_SENDS:
            break
        if a.connection_id is None:
            continue
        outcome = _send(a, settings)
        sent += outcome == "sent"
        failed += outcome == "failed"
    if failed:
        with session_scope() as db:
            notifications.notify(db, notifications.staff_ids(db), "rejection_failed", [
                notifications.part(f"{failed} rejection e-mail{'' if failed == 1 else 's'}", bold=True),
                notifications.part(" could not be sent. See Settings → Rejection e-mails"),
            ], "/settings?tab=rejections&rej-view=failed")
    return sent > 0


def _send(a: Assessment, settings: dict[str, Any]) -> str:
    """Claim, send and record one rejection. Returns sent | failed | retry | skipped | waiting | lost."""
    company = settings["company"]
    vals = values_for(a.full_name, a.first_name, a.role_title or "", company, a.received_at)
    subject = " ".join(render(settings["subject"], vals).split())[:MAX_SUBJECT * 2]
    body = render(settings["body"], vals)
    with session_scope() as db:
        conn = db.get(MailConnection, a.connection_id)
        sender = conn.email if conn is not None else None
        # Gmail's daily limit: what this pass already sent counts too.
        if sender and _sent_last_day(db, sender) >= DAILY_LIMIT:
            return "waiting"
    if not sender or not a.to_address:
        return "waiting"
    try:
        raw, mid = build_email(sender, a.to_address, a.full_name if a.full_name != "Candidate" else a.to_name,
                               subject, body, company)
    except ValueError as exc:
        with session_scope() as db:
            _record(db, a, "skipped", reason=str(exc), job_id=a.job_id, role_title=a.role_title)
        return "skipped"

    # Claim it: only an e-mail still waiting to go (not held by a recruiter meanwhile) becomes "sending".
    claim = {"candidate_id": a.candidate_id, "status": "sending", "job_id": a.job_id, "role_title": a.role_title,
             "band": a.band, "score": a.score, "to_address": a.to_address, "to_name": a.full_name,
             "from_address": sender, "subject": subject, "reason": None, "updated_at": now()}
    try:
        with session_scope() as db:
            stmt = insert(MailRejection).values(message_id=a.message_id, message_id_header=mid, **claim)
            got = db.execute(stmt.on_conflict_do_update(
                index_elements=["message_id"],
                set_=claim | {"message_id_header": func.coalesce(MailRejection.message_id_header, mid)},
                where=and_(MailRejection.status == "scheduled",
                           or_(MailRejection.next_attempt_at.is_(None), MailRejection.next_attempt_at <= now())))
                .returning(MailRejection.id, MailRejection.attempts, MailRejection.message_id_header)).first()
    except IntegrityError:
        with session_scope() as db:
            _record(db, a, "skipped", reason=f"A rejection for {a.role_title} already went to this address",
                    job_id=a.job_id, role_title=a.role_title, to_address=a.to_address)
        return "skipped"
    if got is None:
        return "lost"  # held, or decided by another process
    row_id, attempts, header = got
    previous = header != mid  # tried before: send with the same Message-ID as then
    if previous:
        raw, mid = build_email(sender, a.to_address, a.full_name if a.full_name != "Candidate" else a.to_name,
                               subject, body, company, header)

    api = poller.client(a.connection_id)
    try:
        gid = api.find_sent(mid) if previous else None   # the last try may have got through after all
        if not gid:
            gid = api.send_raw(raw)
    except gmail.SendNotAllowed as exc:
        _not_allowed(a.connection_id, str(exc))
        _set(row_id, status="scheduled", next_attempt_at=None, last_error=str(exc))
        return "waiting"
    except (gmail.ReauthRequired, crypto.DecryptionError) as exc:
        message = str(exc) if isinstance(exc, gmail.GmailError) else (
            "Stored Google credentials can no longer be decrypted (the server key changed). Reconnect this inbox.")
        poller._set_status(a.connection_id, "reauth_required", message)
        _set(row_id, status="scheduled", next_attempt_at=None, last_error=message)
        return "waiting"
    except Exception as exc:  # noqa: BLE001 - Gmail errors and anything unexpected: try again later, then give up
        retry = not isinstance(exc, gmail.GmailError) or exc.retryable
        message = str(exc) if isinstance(exc, gmail.GmailError) else f"Unexpected error: {exc.__class__.__name__}"
        if not isinstance(exc, gmail.GmailError):
            log.exception("rejection e-mail for message %s: sending failed", a.message_id)
        tries = attempts + 1
        if retry and tries < MAX_ATTEMPTS:
            _set(row_id, status="scheduled", attempts=tries, last_error=message[:1000],
                 next_attempt_at=now() + BACKOFF[min(tries, len(BACKOFF)) - 1])
            return "retry"
        _set(row_id, status="failed", attempts=tries, last_error=message[:1000], reason=message[:1000])
        log.warning("rejection e-mail for message %s failed: %s", a.message_id, message)
        return "failed"
    _set(row_id, status="sent", attempts=attempts + 1, gmail_id=gid, sent_at=now(), last_error=None,
         next_attempt_at=None)
    log.info("rejection e-mail sent from %s for message %s", sender, a.message_id)
    return "sent"


def wake_inbox(db: Session, connection_id: int) -> None:
    """The inbox can send again (reconnected with permission, switched back on): its waiting rejection e-mails are
    looked at on the next pass instead of after their usual wait. E-mails backing off after a Gmail error keep their
    wait."""
    db.execute(update(MailRejection).where(
        MailRejection.status == "scheduled", MailRejection.attempts == 0, MailRejection.next_attempt_at.is_not(None),
        MailRejection.message_id.in_(select(MailMessage.id).where(MailMessage.connection_id == connection_id)),
    ).values(next_attempt_at=None))


def _sent_last_day(db: Session, sender: str) -> int:
    return db.execute(select(func.count()).where(
        func.lower(MailRejection.from_address) == sender.lower(),
        or_(and_(MailRejection.status == "sent", MailRejection.sent_at >= now() - timedelta(hours=24)),
            MailRejection.status == "sending"))).scalar_one()


def _set(row_id: int, **values: Any) -> None:
    with session_scope() as db:
        row = db.get(MailRejection, row_id)
        if row is not None:
            for k, v in values.items():
                setattr(row, k, v)
            row.updated_at = now()


def _not_allowed(connection_id: int, message: str) -> None:
    with session_scope() as db:
        conn = db.get(MailConnection, connection_id)
        if conn is None:
            return
        if conn.can_send:  # once, when it is found out
            notifications.notify(db, notifications.admin_ids(db, include_super_admin=True), "inbox_attention", [
                notifications.part("The inbox "), notifications.part(conn.email or "for CVs", bold=True),
                notifications.part(f" of {notifications.company_name(db) or 'your company'} cannot send rejection "
                                   "e-mails. Reconnect it in Settings → Gmail and allow sending"),
            ], f"/settings?tab=gmail&company={conn.company_id}")
        conn.can_send = False
        log.warning("inbox %s: %s", conn.email, message)


def send_test(db: Session, connection_id: int, to: str, subject: str, body: str, company: str,
              role: str | None = None) -> None:
    """Send the template, filled in with sample data, to ``to`` from one inbox. Raises ValueError or GmailError."""
    conn = db.get(MailConnection, connection_id)
    if conn is None or conn.status == "pending":
        raise ValueError("Choose an inbox")
    if problem := inbox_problem(conn):
        raise ValueError(problem)
    vals = sample_values(company, role)
    raw, _ = build_email(conn.email, to, None, "[Test] " + render(subject, vals), render(body, vals), company)
    try:
        poller.client(conn.id).send_raw(raw)
    except gmail.SendNotAllowed:
        _not_allowed(conn.id, "test e-mail refused")
        raise


# ---------------------------------------------------------------- what the screens show
def due_text(a: Assessment) -> str | None:
    return a.due_at.isoformat() if a.due_at else None


def assessment_out(a: Assessment, users: dict[int, str] | None = None) -> dict[str, Any]:
    users = users or {}
    return {
        "message_id": a.message_id, "state": a.state, "reason": a.reason, "due_at": a.due_at,
        "received_at": a.received_at, "mailbox_id": a.connection_id, "mailbox": a.mailbox,
        "to_address": a.to_address, "to_name": a.to_name, "candidate_id": a.candidate_id,
        "candidate_name": a.full_name if a.candidate_id else None,
        "job_id": a.job_id, "role": a.role_title, "role_source": a.role_source,
        "chosen_by": users.get(a.chosen_by) if a.chosen_by else None,
        "score": round(a.score, 1) if a.score is not None else None, "band": a.band,
        "band_label": BAND_LABEL.get(a.band) if a.band else None,
        "sent_at": a.sent_at, "subject": a.subject, "attempts": a.attempts, "last_error": a.last_error,
        "held_by": users.get(a.held_by) if a.held_by else None, "held_at": a.held_at,
    }


def user_names(db: Session, ids: set[int | None]) -> dict[int, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(wanted))).all())
