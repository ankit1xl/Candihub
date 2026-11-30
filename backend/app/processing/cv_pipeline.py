# featureos:global-header@1.0.0
"""Pipeline A: CV processing (runs in the background worker).

uploaded → queued → extracting_text → processing_ai → generating_embeddings → completed
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.ai.prompts import CV_SCHEMA, CV_SYSTEM_PROMPT, cv_user_prompt
from app.ai.provider import AIProvider, clean_json, get_provider
from app.db import session_scope
from app.models import (
    Candidate,
    CandidateCertification,
    CandidateDocument,
    CandidateEducation,
    CandidateEmbedding,
    CandidateEvidence,
    CandidateExperience,
    CandidateProject,
    CandidateSkill,
    IdentityMatch,
)
from app.processing.cv_schema import (
    ExtractedCV,
    digits,
    experience_text_blob,
    locate_quote,
    project_text_blob,
    verify_against_source,
)
from app.processing.embeddings import SectionText, content_hash, embed_with_reuse, scrub
from app.processing.experience import Interval, month_index, resolve_role_dates, total_months
from app.processing.skills import SkillRegistry, canonical_name, comparison_key, mentioned_in
from app.processing.text_extraction import extract_text, suspicious_instruction_flags
from app.services import notifications, settings_service, storage
from app.worker.queue import enqueue_once

log = logging.getLogger(__name__)
MAX_ROLE_EMBEDDINGS = 15
MAX_PROJECT_EMBEDDINGS = 10


class PipelineError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


def set_document_status(document_id: int, status: str, error: str | None = None) -> None:
    with session_scope() as db:
        db.execute(
            update(CandidateDocument)
            .where(CandidateDocument.id == document_id)
            .values(status=status, error_message=error, updated_at=func.now())
        )


# ---------------------------------------------------------------- structured profile
@dataclass
class SkillAgg:
    canonical: str
    raw: str
    category: str | None
    source_section: str
    documented_in: list[str] = field(default_factory=list)  # 'experience:i' / 'project:i'
    evidence: str | None = None
    evidence_page: int | None = None
    evidence_verified: bool = False


def aggregate_skills(cv: ExtractedCV, pages: list[str]) -> dict[str, SkillAgg]:
    """Merge skills from the skills list, role skills and project technologies; decide evidence status."""
    aggs: dict[str, SkillAgg] = {}

    def get(raw: str, category: str | None, section: str) -> SkillAgg | None:
        canon = canonical_name(raw)
        if not canon:
            return None
        key = comparison_key(canon)
        if key not in aggs:
            aggs[key] = SkillAgg(canon, raw, category, section)
        return aggs[key]

    for s in cv.skills:
        agg = get(s.name, s.category, s.source_section)
        if agg and s.evidence and not agg.evidence:
            ok, page = locate_quote(s.evidence, pages)
            if ok:
                agg.evidence, agg.evidence_page, agg.evidence_verified = s.evidence, page, True
    for i, exp in enumerate(cv.experience):
        for raw in exp.skills_used:
            get(raw, None, "experience")
    for i, p in enumerate(cv.projects):
        for raw in p.technologies:
            get(raw, None, "project")

    # Documented = the skill is evidenced inside an employment role or a project.
    role_blobs = [(f"experience:{i}", experience_text_blob(e), e) for i, e in enumerate(cv.experience)]
    proj_blobs = [(f"project:{i}", project_text_blob(p), p) for i, p in enumerate(cv.projects)]
    for agg in aggs.values():
        for ref, blob, exp in role_blobs:
            used = {canonical_name(s) for s in exp.skills_used}
            if agg.canonical in used or mentioned_in(blob, agg.canonical, agg.raw):
                agg.documented_in.append(ref)
                if not agg.evidence_verified or agg.source_section not in ("experience", "project"):
                    line = next(
                        (r for r in [*exp.responsibilities, *exp.achievements] if mentioned_in(r.lower(), agg.canonical, agg.raw)),
                        None,
                    )
                    if line:
                        ok, page = locate_quote(line, pages)
                        agg.evidence, agg.evidence_page, agg.evidence_verified = line, page, ok
        for ref, blob, proj in proj_blobs:
            used = {canonical_name(s) for s in proj.technologies}
            if agg.canonical in used or mentioned_in(blob, agg.canonical, agg.raw):
                agg.documented_in.append(ref)
                if not agg.evidence:
                    agg.evidence = proj.description or proj.name
                    if agg.evidence:
                        ok, page = locate_quote(agg.evidence, pages)
                        agg.evidence_page, agg.evidence_verified = page, ok
        if agg.documented_in:
            agg.source_section = "experience" if any(r.startswith("experience") for r in agg.documented_in) else "project"
    return aggs


@dataclass
class RoleRow:
    index: int  # index into cv.experience
    start_date: date | None
    end_date: date | None
    is_current: bool
    precision: str
    duration: int | None
    interval: Interval | None


def resolve_roles(cv: ExtractedCV, today: date) -> list[RoleRow]:
    rows: list[RoleRow] = []
    for i, exp in enumerate(cv.experience):
        d = resolve_role_dates(exp.start_date, exp.end_date, today)
        iv = None
        if d.duration_months is not None and d.start_date is not None:
            s = month_index(d.start_date)
            iv = Interval(s, s + d.duration_months - 1)
        rows.append(RoleRow(i, d.start_date, d.end_date, d.is_current, d.date_precision, d.duration_months, iv))
    if rows and all(r.interval for r in rows):
        rows.sort(key=lambda r: (-r.interval.end, -r.interval.start, r.index))  # type: ignore[union-attr]
    return rows


def build_section_texts(cv: ExtractedCV, roles: list[RoleRow], skills: dict[str, SkillAgg]) -> list[SectionText]:
    pii = [t for t in [cv.full_name] if t]
    companies = [e.company for e in cv.experience if e.company]
    institutions = [e.institution for e in cv.education if e.institution]
    out: list[SectionText] = []

    profile = " ".join(t for t in [cv.current_title, cv.professional_summary] if t)
    if profile:
        out.append(SectionText("profile", scrub(profile, pii + companies)))

    ordered_skills = sorted(skills.values(), key=lambda a: (not a.documented_in, a.canonical.lower()))
    if ordered_skills:
        out.append(SectionText("skills", ", ".join(a.canonical for a in ordered_skills)))

    exp_parts = []
    for pos, r in enumerate(roles):
        e = cv.experience[r.index]
        body = " ".join([*e.responsibilities, *e.achievements])
        exp_parts.append(f"{e.title or 'Role'}: {body}")
        if pos < MAX_ROLE_EMBEDDINGS:
            role_text = ". ".join(
                t for t in [e.title, " ".join(e.responsibilities), " ".join(e.achievements),
                            ("Skills: " + ", ".join(e.skills_used)) if e.skills_used else ""] if t
            )
            role_text = scrub(role_text, pii + companies)
            if len(role_text) >= 20:
                out.append(SectionText("role", role_text, r.index, pos))
    if exp_parts:
        out.append(SectionText("experience", scrub(" | ".join(exp_parts), pii + companies)))

    for pos, p in enumerate(cv.projects[:MAX_PROJECT_EMBEDDINGS]):
        ptext = ". ".join(
            t for t in [p.name, p.description, " ".join(p.achievements),
                        ("Technologies: " + ", ".join(p.technologies)) if p.technologies else ""] if t
        )
        ptext = scrub(ptext, pii + companies)
        if len(ptext) >= 20:
            out.append(SectionText("project", ptext, pos, pos))

    quals = [" ".join(t for t in [e.degree, e.field_of_study] if t) for e in cv.education]
    quals += [c.name for c in cv.certifications]
    quals = [q for q in quals if q]
    if quals:
        out.append(SectionText("qualification", scrub("; ".join(quals), pii + institutions)))
    out += build_evidence_chunks(cv, roles, skills, pii, companies, institutions)
    return [s for s in out if s.content]


MAX_CHUNKS = 90
MIN_CHUNK_CHARS = 12


def build_evidence_chunks(cv: ExtractedCV, roles: list[RoleRow], skills: dict[str, SkillAgg], pii: list[str],
                          companies: list[str], institutions: list[str]) -> list[SectionText]:
    """Fine-grained evidence units, each embedded separately so a JD requirement can be matched
    against the single most relevant statement in the CV."""
    chunks: list[SectionText] = []

    def add(section: str, text: str, ref_index: int | None = None, position: int = 0, extra_pii: list[str] | None = None):
        t = scrub(text, pii + (extra_pii or []))
        if len(t) >= MIN_CHUNK_CHARS and len(chunks) < MAX_CHUNKS:
            chunks.append(SectionText("chunk", t[:1200], ref_index, position, section))

    if cv.professional_summary:
        add("summary", " ".join(t for t in [cv.current_title, cv.professional_summary] if t), extra_pii=companies)
    for pos, r in enumerate(roles[:MAX_ROLE_EMBEDDINGS]):
        e = cv.experience[r.index]
        title = e.title or "Role"
        for bullet in [*e.responsibilities, *e.achievements]:
            add("experience", f"{title}: {bullet}", r.index, pos, companies)
        if e.skills_used:
            add("experience", f"{title}: used {', '.join(e.skills_used)}", r.index, pos, companies)
    for pos, p in enumerate(cv.projects[:MAX_PROJECT_EMBEDDINGS]):
        name = p.name or "Project"
        tech = f" (technologies: {', '.join(p.technologies)})" if p.technologies else ""
        add("project", f"{name}: {p.description or ''}{tech}", pos, pos, companies)
        for a in p.achievements:
            add("project", f"{name}: {a}", pos, pos, companies)
    names = [a.canonical for a in sorted(skills.values(), key=lambda a: a.canonical.lower())]
    for i in range(0, len(names), 15):
        add("skills", "Skills: " + ", ".join(names[i:i + 15]))
    for e in cv.education:
        text = " ".join(t for t in [e.degree, e.field_of_study] if t)
        if text:
            add("education", f"Education: {text}", extra_pii=institutions)
    for c in cv.certifications:
        add("certification", f"Certification: {c.name}" + (f" ({c.issuer})" if c.issuer else ""))
    return chunks


# ---------------------------------------------------------------- identity resolution
def resolve_identity(db: Session, doc: CandidateDocument, cv: ExtractedCV) -> tuple[Candidate, list[tuple[int, str]]]:
    """Find or create the candidate. E-mail match = same person (new CV version).
    Phone or exact-name matches are only *suggested* for HR review."""
    if doc.candidate_id:
        cand = db.get(Candidate, doc.candidate_id)
        if cand is not None:
            return cand, []
    cand = None
    if cv.email:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:e))"), {"e": cv.email})
        cand = db.execute(
            select(Candidate).where(func.lower(Candidate.email) == cv.email).order_by(Candidate.id).limit(1)
        ).scalar_one_or_none()
    if cand is None:
        cand = Candidate(status="active")
        db.add(cand)
        db.flush()
    suggestions: list[tuple[int, str]] = []
    pd = digits(cv.phone)[-9:] if cv.phone else ""
    if len(pd) >= 7:
        for (cid,) in db.execute(
            select(Candidate.id).where(Candidate.id != cand.id, func.right(Candidate.phone_digits, 9) == pd)
        ):
            suggestions.append((cid, "Same phone number"))
    if cv.full_name:
        for (cid,) in db.execute(
            select(Candidate.id).where(Candidate.id != cand.id, func.lower(Candidate.full_name) == cv.full_name.lower()).limit(20)
        ):
            if cid not in {s[0] for s in suggestions}:
                suggestions.append((cid, "Same name (verify before merging)"))
    return cand, suggestions


def materialize_profile(
    db: Session, cand: Candidate, doc: CandidateDocument, cv: ExtractedCV, pages: list[str], today: date
) -> tuple[list[RoleRow], dict[str, SkillAgg], dict[int, int], dict[int, int]]:
    """Replace the candidate's active structured profile with this document's data."""
    for model in (CandidateExperience, CandidateSkill, CandidateProject, CandidateEducation, CandidateCertification, CandidateEvidence):
        db.execute(delete(model).where(model.candidate_id == cand.id))

    cand.full_name = cv.full_name
    cand.email = cv.email
    cand.phone = cv.phone
    cand.phone_digits = digits(cv.phone) or None
    cand.location = cv.location
    cand.current_title = cv.current_title or (cv.experience[0].title if cv.experience else None)
    cand.summary = cv.professional_summary
    cand.industries = cv.industries
    cand.active_document_id = doc.id
    cand.last_activity_at = datetime.now(timezone.utc)

    registry = SkillRegistry(db)
    roles = resolve_roles(cv, today)
    intervals = [r.interval for r in roles if r.interval]
    cand.total_experience_months = total_months(intervals) if intervals else None
    cand.experience_known = bool(intervals)

    role_ids: dict[int, int] = {}
    for pos, r in enumerate(roles):
        e = cv.experience[r.index]
        used = []
        for s in e.skills_used:
            c = canonical_name(s)
            if c and c not in used:
                used.append(c)
        verified = True
        if e.title:
            verified, _ = locate_quote(e.title, pages)
        row = CandidateExperience(
            candidate_id=cand.id, document_id=doc.id, position=pos, company=e.company, title=e.title, location=e.location,
            start_date=r.start_date, end_date=r.end_date, is_current=r.is_current, date_precision=r.precision,
            duration_months=r.duration, responsibilities=e.responsibilities, achievements=e.achievements,
            skills_used=used, source_verified=verified,
        )
        db.add(row)
        db.flush()
        role_ids[r.index] = row.id
        if e.title:
            ok, page = locate_quote(e.title, pages)
            db.add(CandidateEvidence(candidate_id=cand.id, document_id=doc.id, evidence_type="experience",
                                     reference_key=f"experience:{row.id}", text=" at ".join(t for t in [e.title, e.company] if t),
                                     source_page=page, verified=ok))

    project_ids: dict[int, int] = {}
    for i, p in enumerate(cv.projects):
        techs = []
        for t in p.technologies:
            c = canonical_name(t)
            if c and c not in techs:
                techs.append(c)
        row = CandidateProject(candidate_id=cand.id, document_id=doc.id, position=i, name=p.name,
                               description=p.description, technologies=techs, achievements=p.achievements)
        db.add(row)
        db.flush()
        project_ids[i] = row.id

    for i, e in enumerate(cv.education):
        if any([e.degree, e.field_of_study, e.institution]):
            db.add(CandidateEducation(candidate_id=cand.id, document_id=doc.id, position=i, degree=e.degree,
                                      field_of_study=e.field_of_study, institution=e.institution,
                                      start_year=e.start_year, end_year=e.end_year))
    for c in cv.certifications:
        if c.name:
            db.add(CandidateCertification(candidate_id=cand.id, document_id=doc.id, name=c.name, issuer=c.issuer, year=c.year))
            ok, page = locate_quote(c.name, pages)
            db.add(CandidateEvidence(candidate_id=cand.id, document_id=doc.id, evidence_type="certification",
                                     reference_key=comparison_key(c.name), text=c.name, source_page=page, verified=ok))

    skills = aggregate_skills(cv, pages)
    seen_ids: set[int] = set()
    for key, agg in skills.items():
        resolved = registry.resolve(agg.canonical)
        if not resolved:
            continue
        skill_id, _name = resolved
        if skill_id in seen_ids:
            continue
        seen_ids.add(skill_id)
        documented = bool(agg.documented_in)
        db.add(CandidateSkill(candidate_id=cand.id, skill_id=skill_id, raw_name=agg.raw[:80], category=agg.category,
                              evidence_status="documented" if documented else "self_reported",
                              source_section=agg.source_section, evidence_count=len(agg.documented_in)))
        ev_text = agg.evidence or "Listed in the CV without supporting work or project detail."
        db.add(CandidateEvidence(candidate_id=cand.id, document_id=doc.id, evidence_type="skill", reference_key=key,
                                 text=ev_text[:400], source_page=agg.evidence_page, verified=agg.evidence_verified))
    if cv.professional_summary:
        ok, page = locate_quote(cv.professional_summary[:120], pages)
        db.add(CandidateEvidence(candidate_id=cand.id, document_id=doc.id, evidence_type="summary", reference_key="summary",
                                 text=cv.professional_summary[:1000], source_page=page, verified=ok))
    db.flush()
    return roles, skills, role_ids, project_ids


SEARCH_TSV_SQL = text(
    """
    UPDATE candidates c SET search_tsv =
        setweight(array_to_tsvector(COALESCE((
            SELECT array_agg(DISTINCT s.slug) FROM candidate_skills cs JOIN skills s ON s.id = cs.skill_id
            WHERE cs.candidate_id = c.id), '{}'::text[])), 'A')
     || setweight(to_tsvector('english', COALESCE((
            SELECT string_agg(name, ' ') FROM candidate_certifications WHERE candidate_id = c.id), '')), 'A')
     || setweight(to_tsvector('english', COALESCE(c.current_title, '') || ' ' || COALESCE((
            SELECT string_agg(COALESCE(title, ''), ' ') FROM candidate_experiences WHERE candidate_id = c.id), '')), 'B')
     || setweight(to_tsvector('english', COALESCE((
            SELECT string_agg(s.name, ' ') FROM candidate_skills cs JOIN skills s ON s.id = cs.skill_id
            WHERE cs.candidate_id = c.id), '')), 'B')
     || setweight(to_tsvector('english', COALESCE(c.summary, '') || ' ' || COALESCE((
            SELECT string_agg(r, ' ') FROM candidate_experiences e,
                   jsonb_array_elements_text(e.responsibilities || e.achievements) r
            WHERE e.candidate_id = c.id), '') || ' ' || COALESCE((
            SELECT string_agg(COALESCE(name, '') || ' ' || COALESCE(description, ''), ' ')
            FROM candidate_projects WHERE candidate_id = c.id), '')), 'C')
    WHERE c.id = :cid
    """
)


def store_embeddings(
    db: Session, provider: AIProvider, cand_id: int, doc_id: int, sections: list[SectionText],
    role_ids: dict[int, int], project_ids: dict[int, int],
) -> int:
    vectors = embed_with_reuse(db, provider, [s.content for s in sections], (CandidateEmbedding,))
    db.execute(delete(CandidateEmbedding).where(CandidateEmbedding.candidate_id == cand_id))
    for s, v in zip(sections, vectors, strict=True):
        ref_id = None
        if s.ref_index is not None and (s.kind == "role" or s.section == "experience"):
            ref_id = role_ids.get(s.ref_index)
        elif s.ref_index is not None and (s.kind == "project" or s.section == "project"):
            ref_id = project_ids.get(s.ref_index)
        db.add(CandidateEmbedding(
            candidate_id=cand_id, document_id=doc_id, kind=s.kind, section=s.section, ref_id=ref_id,
            ref_position=s.ref_position,
            content=s.content, content_hash=content_hash(provider.embedding_model, provider.embedding_dimensions, s.content),
            model=provider.embedding_model, dimensions=provider.embedding_dimensions, embedding=v,
        ))
    return len(sections)


# ---------------------------------------------------------------- main entry point
def process_cv_document(document_id: int, today: date | None = None) -> None:
    today = today or date.today()
    with session_scope() as db:
        doc = db.get(CandidateDocument, document_id)
        if doc is None:
            raise PipelineError("Document no longer exists")
        if doc.status in ("completed", "duplicate"):
            return
        ai_cfg = settings_service.get_section(db, "ai")
        storage_path, ext = doc.storage_path, "." + doc.original_filename.rsplit(".", 1)[-1].lower()
        doc_source = doc.source
        existing_text, existing_pages = doc.extracted_text, doc.page_texts
        existing_json = doc.extracted_json

    provider = get_provider(ai_cfg["extraction_model"], ai_cfg.get("ocr_model"))

    # 1) Text extraction (skipped on retry if it already succeeded)
    if existing_text and existing_pages:
        pages = list(existing_pages)
    else:
        set_document_status(document_id, "extracting_text")
        if not storage_path:
            raise PipelineError("Original file is missing from storage")
        data = storage.read_bytes(storage_path)
        extracted = extract_text(data, ext, ai_cfg["ocr_mode"], provider.ocr_image)
        pages = extracted.pages
        flags = extracted.flags + suspicious_instruction_flags(extracted.text)
        with session_scope() as db:
            doc = db.get(CandidateDocument, document_id)
            doc.extracted_text = extracted.text
            doc.page_texts = pages
            doc.page_count = len(pages)
            doc.used_ocr = extracted.used_ocr
            doc.security_flags = sorted(set((doc.security_flags or []) + flags))

    # 2) AI structured extraction (once per document)
    if existing_json:
        cv = ExtractedCV.model_validate(existing_json.get("cv", existing_json))
    else:
        set_document_status(document_id, "processing_ai")
        raw = clean_json(provider.extract_structured(
            system=CV_SYSTEM_PROMPT, user=cv_user_prompt("\n\n".join(pages)[:60_000]), schema_name="cv_extraction", schema=CV_SCHEMA
        ))
        try:
            cv = ExtractedCV.model_validate(raw)
        except Exception as exc:  # noqa: BLE001
            raise PipelineError(f"AI output failed validation: {exc}", retryable=True) from exc
        cv, notes = verify_against_source(cv, pages)
        with session_scope() as db:
            doc = db.get(CandidateDocument, document_id)
            doc.extracted_json = {"cv": cv.model_dump(), "verification_notes": notes}
            doc.extraction_model = provider.extraction_model
            if cv.embedded_instructions_detected:
                doc.security_flags = sorted(set((doc.security_flags or []) + ["embedded_instructions"]))

    # Safety net for e-mailed attachments: the rule-based detector let it through, but the AI
    # found it is not a CV. No candidate is created and the file is not kept.
    if doc_source == "email" and not cv.document_is_cv:
        with session_scope() as db:
            doc = db.get(CandidateDocument, document_id)
            path = doc.storage_path
            doc.status = "not_cv"
            doc.error_message = "The AI check found that this attachment is not a CV, so no candidate was created"
            doc.storage_path = None
            doc.extracted_text = None
            doc.page_texts = None
            doc.processed_at = datetime.now(timezone.utc)
        storage.delete_file(path)
        return

    # 3) Profile, identity, embeddings: one transaction
    set_document_status(document_id, "generating_embeddings")
    with session_scope() as db:
        doc = db.get(CandidateDocument, document_id)
        cand, suggestions = resolve_identity(db, doc, cv)
        if doc.candidate_id != cand.id or doc.version_number is None:
            max_v = db.execute(
                select(func.coalesce(func.max(CandidateDocument.version_number), 0)).where(CandidateDocument.candidate_id == cand.id)
            ).scalar_one()
            doc.candidate_id = cand.id
            doc.version_number = int(max_v) + 1
        db.execute(update(CandidateDocument).where(CandidateDocument.candidate_id == cand.id, CandidateDocument.id != doc.id)
                   .values(is_active=False))
        doc.is_active = True
        roles, skills, role_ids, project_ids = materialize_profile(db, cand, doc, cv, pages, today)
        sections = build_section_texts(cv, roles, skills)
        store_embeddings(db, provider, cand.id, doc.id, sections, role_ids, project_ids)
        db.execute(SEARCH_TSV_SQL, {"cid": cand.id})
        for other_id, reason in suggestions:
            exists = db.execute(select(IdentityMatch.id).where(
                ((IdentityMatch.candidate_id == cand.id) & (IdentityMatch.possible_match_candidate_id == other_id))
                | ((IdentityMatch.candidate_id == other_id) & (IdentityMatch.possible_match_candidate_id == cand.id))
            )).first()
            if not exists:
                db.add(IdentityMatch(candidate_id=cand.id, possible_match_candidate_id=other_id, reason=reason))
                notifications.notify(db, notifications.staff_ids(db), "possible_duplicate", [
                    notifications.part("Possible duplicate: "),
                    notifications.part(cand.full_name or f"Candidate #{cand.id}", bold=True),
                    notifications.part(f" looks like candidate #{other_id}. Review it in Candidates"),
                ], "/candidates?tab=duplicates")
        doc.status = "completed"
        doc.error_message = None
        doc.processed_at = datetime.now(timezone.utc)
        # Score the new CV against every confirmed job automatically.
        enqueue_once(db, "cv_score", document_id=doc.id)


def reembed_candidate(candidate_id: int) -> None:
    """Regenerate embeddings for a candidate's active document from stored structured data (no extraction)."""
    with session_scope() as db:
        cand = db.get(Candidate, candidate_id)
        if cand is None or cand.active_document_id is None:
            return
        doc = db.get(CandidateDocument, cand.active_document_id)
        ai_cfg = settings_service.get_section(db, "ai")
    provider = get_provider(ai_cfg["extraction_model"], ai_cfg.get("ocr_model"))
    with session_scope() as db:
        doc = db.get(CandidateDocument, doc.id)
        cv = ExtractedCV.model_validate((doc.extracted_json or {}).get("cv", {}))
        roles = resolve_roles(cv, date.today())
        skills = aggregate_skills(cv, list(doc.page_texts or []))
        rows = db.execute(select(CandidateExperience).where(CandidateExperience.candidate_id == candidate_id)
                          .order_by(CandidateExperience.position)).scalars().all()
        role_ids = {r.index: rows[pos].id for pos, r in enumerate(roles) if pos < len(rows)}
        prows = db.execute(select(CandidateProject).where(CandidateProject.candidate_id == candidate_id)
                           .order_by(CandidateProject.position)).scalars().all()
        project_ids = {p.position: p.id for p in prows}
        store_embeddings(db, provider, candidate_id, doc.id, build_section_texts(cv, roles, skills), role_ids, project_ids)
        enqueue_once(db, "cv_score", document_id=doc.id)
