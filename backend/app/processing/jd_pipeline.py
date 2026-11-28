"""Pipeline B — job description processing.

draft/processing → (AI extraction) → review → HR confirms → embedding → ready

Skill requirements are stored as *groups* of interchangeable items, e.g.
"Vector databases" = Pinecone | Qdrant | ChromaDB | pgvector, each with synonyms.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.ai.prompts import JD_SCHEMA, JD_SYSTEM_PROMPT, jd_user_prompt
from app.ai.provider import clean_json, get_provider
from app.db import session_scope
from app.models import JobDescription, JobEmbedding, JobRequirement
from app.processing.embeddings import content_hash, embed_with_reuse
from app.processing.skills import SkillRegistry, all_variants, canonical_name, comparison_key
from app.services import settings_service

REQUIREMENT_KINDS = ("required_skill", "preferred_skill", "responsibility", "qualification", "certification")
SKILL_KINDS = ("required_skill", "preferred_skill")
MAX_ITEMS_PER_GROUP = 25
MAX_MANDATORY_GROUPS = 4
CORE_WEIGHT = 2.0
MAX_ALIASES = 12

# Aliases that would match almost any CV and therefore must never count as evidence.
GENERIC_TERMS = {
    "ai", "ml", "data", "cloud", "development", "developer", "api", "apis", "software", "tool", "tools", "programming",
    "web", "backend", "frontend", "database", "databases", "automation", "design", "testing", "analytics", "analysis",
    "management", "engineering", "systems", "system", "models", "model", "learning", "application", "applications",
    "framework", "frameworks", "platform", "platforms", "services", "solutions", "experience", "skills", "technology",
    "it", "llm", "llms", "language", "languages", "integration", "deployment", "security", "research", "support",
}


# Soft skills cannot be verified from a CV and are not scored (kept for display only).
SOFT_SKILL_PATTERN = re.compile(
    r"\b(communication|interpersonal|organi[sz]ational|time[\s-]management|attention to detail|detail[\s-]oriented|"
    r"accuracy|problem[\s-]solving|multi[\s-]?task|prioriti[sz]|professionalism|confidentiality|team[\s-]?work|"
    r"team player|collaborat|leadership skills|analytical (skills|abilities|thinking)|ownership|continuous learning|"
    r"self[\s-]motivated|proactive|adaptab|work ethic|critical thinking|creativity|punctual|flexib|negotiation skills|"
    r"customer service skills|presentation skills|independent research)\w*",
    re.I,
)


def is_soft_skill(text_: str) -> bool:
    return bool(SOFT_SKILL_PATTERN.search(text_ or ""))


def _c(v, n=500):
    if v is None:
        return None
    v = re.sub(r"\s+", " ", str(v)).strip()
    return v[:n] or None


class JDSkillItem(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)


class JDSkillGroup(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    is_mandatory: bool = False
    is_core: bool = False
    items: list[JDSkillItem] = Field(default_factory=list)


class JDText(BaseModel):
    text: str
    is_mandatory: bool = False


class ExtractedJD(BaseModel):
    job_title: str | None = None
    summary: str | None = None
    department: str | None = None
    location: str | None = None
    min_experience_months: int | None = None
    experience_requirement_text: str | None = None
    experience_is_mandatory: bool = False
    required_skill_groups: list[JDSkillGroup] = Field(default_factory=list)
    preferred_skill_groups: list[JDSkillGroup] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    qualifications: list[JDText] = Field(default_factory=list)
    soft_skills: list[str] = Field(default_factory=list)
    embedded_instructions_detected: bool = False

    @field_validator("job_title", "department", "location", mode="before")
    @classmethod
    def _s(cls, v):
        return _c(v, 200)

    @field_validator("summary", "experience_requirement_text", mode="before")
    @classmethod
    def _l(cls, v):
        return _c(v, 3000)

    @field_validator("min_experience_months", mode="before")
    @classmethod
    def _m(cls, v):
        try:
            m = int(v)
        except (TypeError, ValueError):
            return None
        return m if 0 < m <= 600 else None

    @field_validator("responsibilities", "soft_skills", mode="before")
    @classmethod
    def _r(cls, v):
        return [x for x in (_c(i, 400) for i in (v or [])[:40]) if x]


# ---------------------------------------------------------------- alias handling
def clean_aliases(names: list[str], exclude: set[str] | None = None) -> list[str]:
    """Specific, de-duplicated aliases. Generic words are dropped because they are not evidence."""
    out: list[str] = []
    seen = set(exclude or set())
    for raw in names:
        a = _c(raw, 80)
        if not a:
            continue
        key = comparison_key(a)
        if len(key) < 2 or key in GENERIC_TERMS or key.isdigit() or key in seen:
            continue
        seen.add(key)
        out.append(a)
        if len(out) >= MAX_ALIASES:
            break
    return out


def normalize_item(name: str, aliases: list[str] | None = None) -> dict[str, Any] | None:
    name = _c(name, 120)
    if not name:
        return None
    canon = canonical_name(name) or name
    variants = [v for v in all_variants(canon)] + list(aliases or [])
    if canon != name:
        variants.append(name)
    return {"name": canon, "aliases": clean_aliases(variants, exclude={comparison_key(canon)})}


def normalize_group(name: str, items: list[dict], aliases: list[str] | None = None) -> dict[str, Any] | None:
    name = _c(name, 200)
    clean_items: list[dict] = []
    seen: set[str] = set()
    for it in items[:MAX_ITEMS_PER_GROUP]:
        n = normalize_item(it.get("name", ""), it.get("aliases"))
        if n and comparison_key(n["name"]) not in seen:
            seen.add(comparison_key(n["name"]))
            clean_items.append(n)
    if not clean_items and name:
        # A group without items is itself a single skill.
        n = normalize_item(name, aliases)
        if n:
            clean_items.append(n)
    if not clean_items:
        return None
    return {"name": name or clean_items[0]["name"], "items": clean_items, "aliases": clean_aliases(aliases or [])}


def group_text(name: str, items: list[dict]) -> str:
    names = [i["name"] for i in items]
    if len(names) == 1 and comparison_key(names[0]) == comparison_key(name):
        return name
    return f"{name}: {', '.join(names)}"


# ---------------------------------------------------------------- extraction
def extract_job(job_id: int) -> None:
    with session_scope() as db:
        job = db.get(JobDescription, job_id)
        if job is None:
            return
        ai_cfg = settings_service.get_section(db, "ai")
        raw_text = job.raw_text or ""
    provider = get_provider(ai_cfg["extraction_model"], ai_cfg.get("ocr_model"))
    raw = clean_json(provider.extract_structured(
        system=JD_SYSTEM_PROMPT, user=jd_user_prompt(raw_text[:40_000]), schema_name="jd_extraction", schema=JD_SCHEMA
    ))
    jd = ExtractedJD.model_validate(raw)
    with session_scope() as db:
        job = db.get(JobDescription, job_id)
        job.extracted_json = jd.model_dump()
        if jd.job_title and (not job.title or job.title == "Untitled job"):
            job.title = jd.job_title
        job.summary = jd.summary
        job.department = job.department or jd.department
        job.location = job.location or jd.location
        job.min_experience_months = jd.min_experience_months
        job.experience_text = jd.experience_requirement_text
        job.experience_mandatory = jd.experience_is_mandatory and jd.min_experience_months is not None
        reqs: list[dict] = []
        soft = list(jd.soft_skills)
        groups_by_kind = {}
        for kind, groups in (("required_skill", jd.required_skill_groups), ("preferred_skill", jd.preferred_skill_groups)):
            kept = []
            for g in groups:
                names = [g.name] + [i.name for i in g.items]
                if all(is_soft_skill(n) for n in names):
                    soft.append(g.name)  # soft skills are displayed but never scored
                else:
                    g.items = [i for i in g.items if not is_soft_skill(i.name)] or g.items
                    kept.append(g)
            groups_by_kind[kind] = kept
        jd.soft_skills = soft
        job.extracted_json = jd.model_dump()
        # A JD that marks (nearly) every group as mandatory has not distinguished must-haves;
        # flagging all of them would make "mandatory" meaningless, so none are flagged.
        flagged = sum(1 for g in groups_by_kind["required_skill"] if g.is_mandatory)
        keep_mandatory = flagged <= MAX_MANDATORY_GROUPS
        for kind, groups in groups_by_kind.items():
            for g in groups:
                reqs.append({"kind": kind, "text": g.name, "items": [i.model_dump() for i in g.items], "aliases": g.aliases,
                             "is_mandatory": kind == "required_skill" and g.is_mandatory and keep_mandatory,
                             "is_core": g.is_core})
        for r in jd.responsibilities:
            reqs.append({"kind": "responsibility", "text": r})
        for q in jd.qualifications:
            reqs.append({"kind": "qualification", "text": q.text, "is_mandatory": q.is_mandatory})
        replace_requirements(db, job, reqs)
        job.status = "review"
        job.error_message = None


def replace_requirements(db: Session, job: JobDescription, reqs: list[dict]) -> None:
    """Replace a job's requirements (used by AI extraction and by HR edits)."""
    registry = SkillRegistry(db)
    db.execute(delete(JobRequirement).where(JobRequirement.job_id == job.id))
    positions: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    for r in reqs:
        kind = r["kind"]
        if kind not in REQUIREMENT_KINDS:
            raise ValueError(f"Unknown requirement kind '{kind}'")
        if kind == "certification":
            kind = "qualification"
        text = _c(r.get("text"), 400)
        items: list[dict] = []
        aliases: list[str] = []
        if kind in SKILL_KINDS:
            # HR may type a group as "Pinecone, Qdrant, ChromaDB" without separate items.
            raw_items = r.get("items") or [{"name": n} for n in re.split(r"\s*[,|]\s*", text or "") if n.strip()]
            group = normalize_group(text or "", raw_items, r.get("aliases"))
            if group is None:
                continue
            text, items, aliases = group["name"], group["items"], group["aliases"]
            for it in items:
                resolved = registry.resolve(it["name"])
                it["skill_id"] = resolved[0] if resolved else None
        if not text:
            continue
        key = ("skill" if kind in SKILL_KINDS else kind, comparison_key(text))
        if key in seen:
            continue
        seen.add(key)
        # weight 2.0 marks a core skill group; every other requirement has weight 1.0.
        weight = CORE_WEIGHT if (kind in SKILL_KINDS and r.get("is_core")) else 1.0
        pos = positions.get(kind, 0)
        positions[kind] = pos + 1
        db.add(JobRequirement(
            job_id=job.id, kind=kind, text=text, items=items, aliases=aliases,
            skill_id=items[0]["skill_id"] if len(items) == 1 else None,
            is_mandatory=bool(r.get("is_mandatory")), weight=weight, position=pos,
        ))
    db.flush()


def requirement_embedding_text(req: JobRequirement) -> str:
    if req.kind in SKILL_KINDS:
        return group_text(req.text, req.items or [{"name": req.text}])
    return req.text


def embed_job(job_id: int) -> None:
    """Generate JD embeddings after HR has confirmed the requirements."""
    with session_scope() as db:
        ai_cfg = settings_service.get_section(db, "ai")
    provider = get_provider(ai_cfg["extraction_model"], ai_cfg.get("ocr_model"))
    with session_scope() as db:
        job = db.get(JobDescription, job_id)
        if job is None:
            return
        reqs = db.execute(select(JobRequirement).where(JobRequirement.job_id == job_id)
                          .order_by(JobRequirement.kind, JobRequirement.position)).scalars().all()
        req_groups = [r for r in reqs if r.kind == "required_skill"]
        resp = [r for r in reqs if r.kind == "responsibility"]
        skill_names = [i["name"] for r in req_groups for i in (r.items or [{"name": r.text}])]
        sections: list[tuple[str, str, int | None]] = []
        summary = " ".join(t for t in [job.title, job.summary] if t)
        if summary:
            sections.append(("summary", summary, None))
        if skill_names:
            sections.append(("required_skills", ", ".join(skill_names), None))
        exp_text = ". ".join(t for t in [job.title, job.summary, job.experience_text,
                                         " ".join(r.text for r in resp[:12])] if t)
        if exp_text:
            sections.append(("experience", exp_text[:6000], None))
        for r in reqs:
            sections.append(("requirement", requirement_embedding_text(r), r.id))
        from app.models import CandidateEmbedding

        vectors = embed_with_reuse(db, provider, [s[1] for s in sections], (JobEmbedding, CandidateEmbedding))
        db.execute(delete(JobEmbedding).where(JobEmbedding.job_id == job_id))
        for (kind, content, req_id), v in zip(sections, vectors, strict=True):
            db.add(JobEmbedding(job_id=job_id, requirement_id=req_id, kind=kind, content=content,
                                content_hash=content_hash(provider.embedding_model, provider.embedding_dimensions, content),
                                model=provider.embedding_model, dimensions=provider.embedding_dimensions, embedding=v))
        job.status = "ready"
        job.error_message = None
        job.updated_at = datetime.now(timezone.utc)
        # Score every candidate against the confirmed job automatically.
        from app.worker.queue import enqueue_once

        enqueue_once(db, "job_score", job_description_id=job_id)
