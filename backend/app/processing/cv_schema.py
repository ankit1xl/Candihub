"""Validation and verification of AI-extracted CV data.

The model output is (1) validated against Pydantic models, (2) cleaned, and
(3) verified against the source text so that fabricated values are dropped:

* email / phone must literally appear in the CV text, otherwise they become null;
* a skill whose name (or alias) never appears in the CV is discarded;
* evidence quotes are matched against the text; unverified evidence downgrades a skill
  from "documented" to "self_reported";
* a skill is "documented" only when it is evidenced in an employment role or project.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.ai.prompts import SKILL_CATEGORIES, SOURCE_SECTIONS
from app.processing.skills import canonical_name, mentioned_in

_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_DATE = re.compile(r"^(\d{4}(-\d{1,2})?|present)$", re.I)


def _clean(s: str | None, limit: int = 500) -> str | None:
    if s is None:
        return None
    s = re.sub(r"\s+", " ", str(s)).strip()
    if not s or s.lower() in {"null", "none", "n/a", "na", "unknown", "-"}:
        return None
    return s[:limit]


def _clean_list(items: list[str] | None, limit: int = 40, item_len: int = 400) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for it in items or []:
        c = _clean(it, item_len)
        if c and c.lower() not in seen:
            seen.add(c.lower())
            out.append(c)
        if len(out) >= limit:
            break
    return out


class ExtractedExperience(BaseModel):
    company: str | None = None
    title: str | None = None
    location: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    responsibilities: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    skills_used: list[str] = Field(default_factory=list)

    @field_validator("company", "title", "location", mode="before")
    @classmethod
    def _c(cls, v):
        return _clean(v, 200)

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def _d(cls, v):
        v = _clean(v, 20)
        if v is None:
            return None
        v = v.lower() if v.lower() in {"present", "current", "now"} else v
        if v in {"current", "now"}:
            return "present"
        return v if _DATE.match(v) else None

    @field_validator("responsibilities", "achievements", mode="before")
    @classmethod
    def _l(cls, v):
        return _clean_list(v, 30, 500)

    @field_validator("skills_used", mode="before")
    @classmethod
    def _sk(cls, v):
        return _clean_list(v, 60, 80)


class ExtractedSkill(BaseModel):
    name: str
    category: Literal[tuple(SKILL_CATEGORIES)] = "other"  # type: ignore[valid-type]
    source_section: Literal[tuple(SOURCE_SECTIONS)] = "other"  # type: ignore[valid-type]
    evidence: str | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _n(cls, v):
        return _clean(v, 80) or ""

    @field_validator("evidence", mode="before")
    @classmethod
    def _e(cls, v):
        return _clean(v, 300)


class ExtractedProject(BaseModel):
    name: str | None = None
    description: str | None = None
    technologies: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)

    @field_validator("name", mode="before")
    @classmethod
    def _n(cls, v):
        return _clean(v, 200)

    @field_validator("description", mode="before")
    @classmethod
    def _d(cls, v):
        return _clean(v, 2000)

    @field_validator("technologies", mode="before")
    @classmethod
    def _t(cls, v):
        return _clean_list(v, 40, 80)

    @field_validator("achievements", mode="before")
    @classmethod
    def _a(cls, v):
        return _clean_list(v, 20, 500)


class ExtractedEducation(BaseModel):
    degree: str | None = None
    field_of_study: str | None = None
    institution: str | None = None
    start_year: int | None = None
    end_year: int | None = None

    @field_validator("degree", "field_of_study", "institution", mode="before")
    @classmethod
    def _c(cls, v):
        return _clean(v, 200)

    @field_validator("start_year", "end_year", mode="before")
    @classmethod
    def _y(cls, v):
        try:
            y = int(v)
        except (TypeError, ValueError):
            return None
        return y if 1950 <= y <= 2100 else None


class ExtractedCertification(BaseModel):
    name: str
    issuer: str | None = None
    year: int | None = None

    @field_validator("name", "issuer", mode="before")
    @classmethod
    def _c(cls, v):
        return _clean(v, 200)

    @field_validator("year", mode="before")
    @classmethod
    def _y(cls, v):
        try:
            y = int(v)
        except (TypeError, ValueError):
            return None
        return y if 1950 <= y <= 2100 else None


class ExtractedCV(BaseModel):
    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    current_title: str | None = None
    professional_summary: str | None = None
    experience: list[ExtractedExperience] = Field(default_factory=list)
    skills: list[ExtractedSkill] = Field(default_factory=list)
    projects: list[ExtractedProject] = Field(default_factory=list)
    education: list[ExtractedEducation] = Field(default_factory=list)
    certifications: list[ExtractedCertification] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    embedded_instructions_detected: bool = False
    # Safety net for e-mailed attachments: the AI confirms the document is a CV.
    document_is_cv: bool = True

    @field_validator("full_name", "location", "current_title", mode="before")
    @classmethod
    def _c(cls, v):
        return _clean(v, 200)

    @field_validator("professional_summary", mode="before")
    @classmethod
    def _s(cls, v):
        return _clean(v, 3000)

    @field_validator("email", mode="before")
    @classmethod
    def _e(cls, v):
        v = _clean(v, 200)
        return v.lower() if v and _EMAIL.match(v) else None

    @field_validator("phone", mode="before")
    @classmethod
    def _p(cls, v):
        v = _clean(v, 40)
        return v if v and 7 <= len(re.sub(r"\D", "", v)) <= 15 else None

    @field_validator("industries", mode="before")
    @classmethod
    def _i(cls, v):
        return _clean_list(v, 10, 80)

    @field_validator("experience", "skills", "projects", "education", "certifications", mode="before")
    @classmethod
    def _cap(cls, v):
        return (v or [])[:80]


# ---------------------------------------------------------------- verification
def normalize_for_search(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def locate_quote(quote: str, pages: list[str]) -> tuple[bool, int | None]:
    """Find a quote in the page texts. Returns (verified, 1-based page)."""
    q = normalize_for_search(quote)
    if len(q) < 3:
        return False, None
    norm_pages = [normalize_for_search(p) for p in pages]
    for i, p in enumerate(norm_pages):
        if q in p:
            return True, i + 1
    # Fuzzy: allow small differences (punctuation, OCR noise, bullets).
    for i, p in enumerate(norm_pages):
        if not p:
            continue
        sm = SequenceMatcher(None, q, p, autojunk=False)
        match = sm.find_longest_match(0, len(q), 0, len(p))
        if match.size >= max(12, int(len(q) * 0.8)):
            return True, i + 1
    return False, None


def digits(s: str | None) -> str:
    return re.sub(r"\D", "", s or "")


def verify_against_source(cv: ExtractedCV, pages: list[str]) -> tuple[ExtractedCV, list[str]]:
    """Drop or downgrade values that cannot be found in the source document."""
    notes: list[str] = []
    full = normalize_for_search("\n".join(pages))
    full_digits = digits(full)

    if cv.email and cv.email not in full:
        notes.append("email_not_in_source")
        cv.email = None
    if cv.phone and digits(cv.phone)[-7:] not in full_digits:
        notes.append("phone_not_in_source")
        cv.phone = None
    if cv.full_name:
        tokens = [t for t in re.split(r"\s+", cv.full_name.lower()) if len(t) > 1]
        if tokens and not any(t in full for t in tokens):
            notes.append("name_not_in_source")
            cv.full_name = None

    kept: list[ExtractedSkill] = []
    for s in cv.skills:
        canon = canonical_name(s.name)
        if not canon:
            continue
        if not mentioned_in(full, canon, s.name):
            notes.append(f"skill_not_in_source:{s.name}")
            continue
        kept.append(s)
    cv.skills = kept

    for exp in cv.experience:
        exp.skills_used = [sk for sk in exp.skills_used if (c := canonical_name(sk)) and mentioned_in(full, c, sk)]
    for p in cv.projects:
        p.technologies = [t for t in p.technologies if (c := canonical_name(t)) and mentioned_in(full, c, t)]
    return cv, notes


def experience_text_blob(exp: ExtractedExperience) -> str:
    return " ".join([exp.title or "", *exp.responsibilities, *exp.achievements]).lower()


def project_text_blob(p: ExtractedProject) -> str:
    return " ".join([p.name or "", p.description or "", *p.achievements, *p.technologies]).lower()
