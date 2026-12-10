# featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0 featureos:multi-smtp@1.0.0 featureos:mail-summary@1.0.0 featureos:scheduled-reports-module@1.0.10
"""ORM mappings. The SQL migrations in app/migrations are the schema source of truth."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, LargeBinary, SmallInteger, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.config import get_settings
from app.db import Base

DIM = get_settings().embedding_dimensions
# Rows of a company's hiring data take the company of the current transaction when none is given (migration 015).
COMPANY_DEFAULT = text("app_company_id()")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    email: Mapped[str] = mapped_column(Text)
    full_name: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    # None only for the super admin (and deactivated accounts that lost their company).
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Company(Base):
    """A customer of the platform. Every hiring record belongs to exactly one company."""

    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    # Profile (migration 016): everything but the region is optional.
    region: Mapped[str] = mapped_column(Text, default="AE")
    currency: Mapped[str] = mapped_column(Text, default="AED")
    legal_name: Mapped[str | None] = mapped_column(Text)
    website: Mapped[str | None] = mapped_column(Text)
    support_email: Mapped[str | None] = mapped_column(Text)
    support_phone: Mapped[str | None] = mapped_column(Text)
    office_address: Mapped[str | None] = mapped_column(Text)
    vat_number: Mapped[str | None] = mapped_column(Text)
    brand_color: Mapped[str | None] = mapped_column(Text)
    tagline: Mapped[str | None] = mapped_column(Text)
    # The logo's bytes are only loaded when the logo itself is served.
    logo: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    logo_type: Mapped[str | None] = mapped_column(Text)
    logo_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CompanySetting(Base):
    """A company's own settings (for example its rejection e-mails); platform settings stay in app_settings."""

    __tablename__ = "company_settings"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True,
                                            server_default=COMPANY_DEFAULT)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"))  # None: platform
    action: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str | None] = mapped_column(Text)
    entity_id: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    ip_address: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Skill(Base):
    __tablename__ = "skills"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    normalized_key: Mapped[str] = mapped_column(Text, unique=True)
    slug: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SkillAlias(Base):
    __tablename__ = "skill_aliases"
    alias_key: Mapped[str] = mapped_column(Text, primary_key=True)
    skill_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("skills.id", ondelete="CASCADE"))


class Candidate(Base):
    __tablename__ = "candidates"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    full_name: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    phone_digits: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    current_title: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    total_experience_months: Mapped[int | None] = mapped_column(Integer)
    experience_known: Mapped[bool] = mapped_column(Boolean, default=False)
    industries: Mapped[list] = mapped_column(JSONB, default=list)
    active_document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL", use_alter=True)
    )
    status: Mapped[str] = mapped_column(Text, default="active")
    search_tsv: Mapped[Any] = mapped_column(TSVECTOR, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    experiences: Mapped[list[CandidateExperience]] = relationship(
        order_by="CandidateExperience.position", cascade="all, delete-orphan", passive_deletes=True
    )
    skills: Mapped[list[CandidateSkill]] = relationship(cascade="all, delete-orphan", passive_deletes=True)
    projects: Mapped[list[CandidateProject]] = relationship(
        order_by="CandidateProject.position", cascade="all, delete-orphan", passive_deletes=True
    )
    education: Mapped[list[CandidateEducation]] = relationship(
        order_by="CandidateEducation.position", cascade="all, delete-orphan", passive_deletes=True
    )
    certifications: Mapped[list[CandidateCertification]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class CandidateDocument(Base):
    __tablename__ = "candidate_documents"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    upload_batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    original_filename: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(Text)
    file_size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(Text)
    storage_path: Mapped[str | None] = mapped_column(Text)
    version_number: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(Text, default="uploaded")
    error_message: Mapped[str | None] = mapped_column(Text)
    duplicate_of_document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL")
    )
    page_count: Mapped[int | None] = mapped_column(Integer)
    used_ocr: Mapped[bool] = mapped_column(Boolean, default=False)
    extracted_text: Mapped[str | None] = mapped_column(Text)
    page_texts: Mapped[list | None] = mapped_column(JSONB)
    extracted_json: Mapped[dict | None] = mapped_column(JSONB)
    extraction_model: Mapped[str | None] = mapped_column(Text)
    security_flags: Mapped[list] = mapped_column(JSONB, default=list)
    source: Mapped[str] = mapped_column(Text, default="upload")
    uploaded_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CandidateExperience(Base):
    __tablename__ = "candidate_experiences"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    position: Mapped[int] = mapped_column(Integer)
    company: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    date_precision: Mapped[str] = mapped_column(Text, default="unknown")
    duration_months: Mapped[int | None] = mapped_column(Integer)
    responsibilities: Mapped[list] = mapped_column(JSONB, default=list)
    achievements: Mapped[list] = mapped_column(JSONB, default=list)
    skills_used: Mapped[list] = mapped_column(JSONB, default=list)
    source_verified: Mapped[bool] = mapped_column(Boolean, default=True)


class CandidateSkill(Base):
    __tablename__ = "candidate_skills"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    skill_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("skills.id", ondelete="CASCADE"))
    raw_name: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    evidence_status: Mapped[str] = mapped_column(Text)
    source_section: Mapped[str | None] = mapped_column(Text)
    evidence_count: Mapped[int] = mapped_column(Integer, default=0)
    skill: Mapped[Skill] = relationship(lazy="joined")


class CandidateProject(Base):
    __tablename__ = "candidate_projects"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    technologies: Mapped[list] = mapped_column(JSONB, default=list)
    achievements: Mapped[list] = mapped_column(JSONB, default=list)


class CandidateEducation(Base):
    __tablename__ = "candidate_education"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    position: Mapped[int] = mapped_column(Integer)
    degree: Mapped[str | None] = mapped_column(Text)
    field_of_study: Mapped[str | None] = mapped_column(Text)
    institution: Mapped[str | None] = mapped_column(Text)
    start_year: Mapped[int | None] = mapped_column(Integer)
    end_year: Mapped[int | None] = mapped_column(Integer)


class CandidateCertification(Base):
    __tablename__ = "candidate_certifications"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(Text)
    issuer: Mapped[str | None] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(Integer)


class CandidateEvidence(Base):
    __tablename__ = "candidate_evidence"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    evidence_type: Mapped[str] = mapped_column(Text)
    reference_key: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    source_page: Mapped[int | None] = mapped_column(Integer)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)


class CandidateEmbedding(Base):
    __tablename__ = "candidate_embeddings"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(Text)
    section: Mapped[str | None] = mapped_column(Text)
    ref_id: Mapped[int | None] = mapped_column(BigInteger)
    ref_position: Mapped[int] = mapped_column(Integer, default=0)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    dimensions: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[Any] = mapped_column(Vector(DIM))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CandidateAISummary(Base):
    """AI summary of a candidate (see app/services/ai_summary.py)."""

    __tablename__ = "candidate_ai_summaries"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True)
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    input_hash: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    content: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IdentityMatch(Base):
    __tablename__ = "identity_matches"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    possible_match_candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending")
    resolved_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JobDescription(Base):
    __tablename__ = "job_descriptions"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    department: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="draft")
    source_type: Mapped[str] = mapped_column(Text)
    source_filename: Mapped[str | None] = mapped_column(Text)
    storage_path: Mapped[str | None] = mapped_column(Text)
    raw_text: Mapped[str | None] = mapped_column(Text)
    extracted_json: Mapped[dict | None] = mapped_column(JSONB)
    summary: Mapped[str | None] = mapped_column(Text)
    min_experience_months: Mapped[int | None] = mapped_column(Integer)
    experience_text: Mapped[str | None] = mapped_column(Text)
    experience_mandatory: Mapped[bool] = mapped_column(Boolean, default=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    score_spec: Mapped[dict | None] = mapped_column(JSONB)
    score_spec_hash: Mapped[str | None] = mapped_column(Text)

    requirements: Mapped[list[JobRequirement]] = relationship(
        order_by="JobRequirement.position", cascade="all, delete-orphan", passive_deletes=True
    )


class JobRequirement(Base):
    __tablename__ = "job_requirements"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("job_descriptions.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    skill_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("skills.id", ondelete="SET NULL"))
    items: Mapped[list] = mapped_column(JSONB, default=list)    # skill groups: [{name, aliases, skill_id}]
    aliases: Mapped[list] = mapped_column(JSONB, default=list)  # aliases of the group name itself
    is_mandatory: Mapped[bool] = mapped_column(Boolean, default=False)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    position: Mapped[int] = mapped_column(Integer, default=0)


class JobEmbedding(Base):
    __tablename__ = "job_embeddings"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("job_descriptions.id", ondelete="CASCADE"))
    requirement_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("job_requirements.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    dimensions: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[Any] = mapped_column(Vector(DIM))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MatchRun(Base):
    __tablename__ = "match_runs"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("job_descriptions.id", ondelete="CASCADE"))
    mode: Mapped[str] = mapped_column(Text, default="hybrid_fitness")
    config_snapshot: Mapped[dict] = mapped_column(JSONB)
    pool_size: Mapped[int] = mapped_column(Integer, default=0)
    retrieval_stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MatchResult(Base):
    __tablename__ = "match_results"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("match_runs.id", ondelete="CASCADE"))
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    rank: Mapped[int] = mapped_column(Integer)
    final_score: Mapped[float] = mapped_column(Float)
    score_upper_bound: Mapped[float] = mapped_column(Float)
    evidence_coverage: Mapped[float] = mapped_column(Float)
    mandatory_status: Mapped[str] = mapped_column(Text)
    criterion_scores: Mapped[dict] = mapped_column(JSONB)
    features: Mapped[dict] = mapped_column(JSONB)
    rrf_score: Mapped[float] = mapped_column(Float, default=0)
    retrieval_ranks: Mapped[dict] = mapped_column(JSONB, default=dict)


class Shortlist(Base):
    __tablename__ = "shortlists"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("job_descriptions.id", ondelete="CASCADE"), unique=True)
    name: Mapped[str] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShortlistCandidate(Base):
    __tablename__ = "shortlist_candidates"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    shortlist_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shortlists.id", ondelete="CASCADE"), primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True)
    note: Mapped[str | None] = mapped_column(Text)
    match_score: Mapped[float | None] = mapped_column(Float)
    added_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_type: Mapped[str] = mapped_column(Text)
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="CASCADE"))
    job_description_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("job_descriptions.id", ondelete="CASCADE"))
    priority: Mapped[int] = mapped_column(Integer, default=100)
    status: Mapped[str] = mapped_column(Text, default="queued")
    stage: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CandidateJobScore(Base):
    """Current automatic score of one candidate against one confirmed job."""

    __tablename__ = "candidate_job_scores"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("job_descriptions.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    model_version: Mapped[str] = mapped_column(Text)
    final_score: Mapped[float] = mapped_column(Float)
    score_upper_bound: Mapped[float] = mapped_column(Float)
    evidence_coverage: Mapped[float] = mapped_column(Float)
    mandatory_status: Mapped[str] = mapped_column(Text)
    band: Mapped[str] = mapped_column(Text)
    criterion_scores: Mapped[dict] = mapped_column(JSONB)
    features: Mapped[dict] = mapped_column(JSONB)
    spec_hash: Mapped[str] = mapped_column(Text)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MailOAuthClient(Base):
    """The Google OAuth app (one row). It signs in any number of mailboxes."""

    __tablename__ = "mail_oauth_client"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    client_id: Mapped[str | None] = mapped_column(Text)
    client_secret_enc: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MailConnection(Base):
    """One connected Gmail mailbox."""

    __tablename__ = "mail_connections"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    provider: Mapped[str] = mapped_column(Text, default="gmail")
    label: Mapped[str | None] = mapped_column(Text)
    # Its own Google OAuth app; empty = the shared one (MailOAuthClient).
    client_id: Mapped[str | None] = mapped_column(Text)
    client_secret_enc: Mapped[str | None] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    access_token_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    email: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(Text, default="not_connected")
    last_error: Mapped[str | None] = mapped_column(Text)
    import_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    # Google's gmail.send permission was granted: rejection e-mails can go out from this inbox.
    can_send: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MailMessage(Base):
    __tablename__ = "mail_messages"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    gmail_id: Mapped[str] = mapped_column(Text)
    mailbox: Mapped[str] = mapped_column(Text)  # the address it was read from; with gmail_id, unique
    connection_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mail_connections.id", ondelete="SET NULL"))
    thread_id: Mapped[str | None] = mapped_column(Text)
    from_address: Mapped[str | None] = mapped_column(Text)
    from_name: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MailFetch(Base):
    """A request to check a number of older e-mails of one inbox for CVs ("Fetch older CVs")."""

    __tablename__ = "mail_fetches"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    connection_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mail_connections.id", ondelete="CASCADE"))
    mailbox: Mapped[str] = mapped_column(Text)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    requested: Mapped[int] = mapped_column(Integer)
    received_before: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cursor_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # where the next batch lists from
    oldest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # oldest e-mail checked
    newest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # newest e-mail checked
    status: Mapped[str] = mapped_column(Text, default="queued")
    checked: Mapped[int] = mapped_column(Integer, default=0)
    imported: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    no_cv: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    exhausted: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MailAttachment(Base):
    __tablename__ = "mail_attachments"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("mail_messages.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[str | None] = mapped_column(Text)
    cv_score: Mapped[int | None] = mapped_column(Integer)
    cv_band: Mapped[str | None] = mapped_column(Text)
    reasons: Mapped[list] = mapped_column(JSONB, default=list)
    decision: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidate_documents.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MailRejection(Base):
    """The rejection e-mail of one application e-mail: a recruiter's choices before the due day, the outcome after."""

    __tablename__ = "mail_rejections"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("mail_messages.id", ondelete="CASCADE"), unique=True)
    candidate_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("candidates.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(Text, default="scheduled")
    chosen_job_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("job_descriptions.id", ondelete="SET NULL"))
    chosen_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    held_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("job_descriptions.id", ondelete="SET NULL"))
    role_title: Mapped[str | None] = mapped_column(Text)
    band: Mapped[str | None] = mapped_column(Text)
    score: Mapped[float | None] = mapped_column(Float)
    to_address: Mapped[str | None] = mapped_column(Text)
    to_name: Mapped[str | None] = mapped_column(Text)
    from_address: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    message_id_header: Mapped[str | None] = mapped_column(Text)
    gmail_id: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Notification(Base):
    """One notification for one person (the bell in the global header). ``parts`` is structured text, never HTML."""

    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    parts: Mapped[list] = mapped_column(JSONB)
    href: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SearchDocument(Base):
    """One searchable record in the global search index (app/services/search.py)."""

    __tablename__ = "search_documents"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    module: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    ref_id: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    sub: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(Text, default="")
    date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    href: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    roles: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"))
    platform_visible: Mapped[bool] = mapped_column(Boolean, default=False)  # also listed to the super admin (accounts)
    title_norm: Mapped[str] = mapped_column(Text)
    sub_norm: Mapped[str] = mapped_column(Text, default="")
    ref_norm: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ExportArtefact(Base):
    """A large export built in the background, kept for 24 hours for the person who made it."""

    __tablename__ = "export_artefacts"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(BigInteger)
    rows: Mapped[int] = mapped_column(Integer, default=0)
    storage_path: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- page performance (featureos:page-performance@1.2.0)
class PerfLoad(Base):
    """One page open, measured in the browser of a company member (migration 017; row-level security)."""

    __tablename__ = "perf_loads"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), server_default=COMPANY_DEFAULT)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    route: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int] = mapped_column(Integer)
    ttfb_ms: Mapped[int | None] = mapped_column(Integer)
    fcp_ms: Mapped[int | None] = mapped_column(Integer)
    lcp_ms: Mapped[int | None] = mapped_column(Integer)
    cls: Mapped[float | None] = mapped_column(Float)
    inp_ms: Mapped[int | None] = mapped_column(Integer)
    api_calls: Mapped[int] = mapped_column(Integer, default=0)
    api_failed: Mapped[int] = mapped_column(Integer, default=0)
    api_wall_ms: Mapped[int] = mapped_column(Integer, default=0)
    db_ms: Mapped[int] = mapped_column(Integer, default=0)
    server_ms: Mapped[int] = mapped_column(Integer, default=0)
    calls_ms: Mapped[int] = mapped_column(Integer, default=0)
    user_hash: Mapped[str] = mapped_column(Text)
    device: Mapped[str] = mapped_column(Text)
    browser: Mapped[str] = mapped_column(Text)
    calls: Mapped[list] = mapped_column(JSONB, default=list)


class PerfPage(Base):
    __tablename__ = "perf_pages"
    route: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str | None] = mapped_column(Text)
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    overrides: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PerfCompanySetting(Base):
    __tablename__ = "perf_company_settings"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    owner_emailed: Mapped[bool] = mapped_column(Boolean, default=False)
    overrides: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PerfIncident(Base):
    __tablename__ = "perf_incidents"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"))
    route: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="open")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    p95_ms: Mapped[int] = mapped_column(Integer)
    peak_p95_ms: Mapped[int] = mapped_column(Integer)
    threshold_ms: Mapped[int] = mapped_column(Integer)
    affected_loads: Mapped[int] = mapped_column(Integer, default=0)
    baseline_ms: Mapped[int | None] = mapped_column(Integer)
    cause: Mapped[str | None] = mapped_column(Text)
    assignees: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    notes: Mapped[str | None] = mapped_column(Text)
    levels_emailed: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_email_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PerfAlert(Base):
    __tablename__ = "perf_alerts"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    incident_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("perf_incidents.id", ondelete="CASCADE"))
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"))
    route: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    delivery: Mapped[str] = mapped_column(Text)
    recipients: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    subject: Mapped[str] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PerfMonitorState(Base):
    __tablename__ = "perf_monitor_state"
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)
    route: Mapped[str] = mapped_column(Text, primary_key=True)
    minute: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    over_critical: Mapped[int] = mapped_column(Integer, default=0)
    over_slow: Mapped[int] = mapped_column(Integer, default=0)
    over_warning: Mapped[int] = mapped_column(Integer, default=0)
    under: Mapped[int] = mapped_column(Integer, default=0)


class PerfRestart(Base):
    __tablename__ = "perf_restarts"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- outgoing mail servers (featureos:multi-smtp@1.0.0)
class SmtpServer(Base):
    """One outgoing mail server of the pool (migration 018). The password is encrypted and never returned."""

    __tablename__ = "smtp_servers"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    provider: Mapped[str] = mapped_column(Text, default="CUSTOM")
    host: Mapped[str] = mapped_column(Text)
    port: Mapped[int] = mapped_column(Integer)
    security: Mapped[str] = mapped_column(Text, default="starttls")
    username: Mapped[str | None] = mapped_column(Text)
    password_enc: Mapped[str | None] = mapped_column(Text)
    from_email: Mapped[str] = mapped_column(Text)
    from_name: Mapped[str] = mapped_column(Text)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SmtpEvent(Base):
    """The outgoing mail history: checks, tests, failovers, simulations and settings changes. Real product mail never
    stores a recipient here."""

    __tablename__ = "smtp_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    server_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("smtp_servers.id", ondelete="SET NULL"))
    server_name: Mapped[str] = mapped_column(Text)
    ok: Mapped[bool | None] = mapped_column(Boolean)
    classification: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[str] = mapped_column(Text)
    recipient: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- Email settings (featureos:mail-summary@1.0.0)
class EmailPrefPerson(Base):
    """A person's time zone for their summaries, and whether they saved their own choices."""

    __tablename__ = "email_pref_people"
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    time_zone: Mapped[str | None] = mapped_column(Text)
    has_own_settings: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class EmailPrefSetting(Base):
    """One person's choice and schedule for one kind; ``user_id`` None is "Default for everyone"."""

    __tablename__ = "email_pref_settings"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    kind_key: Mapped[str] = mapped_column(Text)
    delivery: Mapped[str] = mapped_column(Text)  # IMMEDIATE | CONSOLIDATED | DISABLED
    frequency: Mapped[str] = mapped_column(Text, default="DAILY")  # HOURLY | EVERY_N_HOURS | DAILY | WEEKLY
    every_hours: Mapped[int] = mapped_column(Integer, default=4)
    time_of_day: Mapped[str] = mapped_column(Text, default="18:00")
    weekdays: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), default=lambda: [1, 2, 3, 4, 5])
    send_when_empty: Mapped[bool] = mapped_column(Boolean, default=False)
    is_own: Mapped[bool] = mapped_column(Boolean, default=True)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    flush_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class EmailPrefEvent(Base):
    """One activity that would have been one email; shared by everyone who queues it."""

    __tablename__ = "email_pref_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind_key: Mapped[str] = mapped_column(Text)
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    subject_type: Mapped[str | None] = mapped_column(Text)
    subject_id: Mapped[str | None] = mapped_column(Text)
    unique_key: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    link_path: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailPrefDelivery(Base):
    """One summary, or one ordinary Now email, to one person: its status, tries and (until sent) the message."""

    __tablename__ = "email_pref_deliveries"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    to_email: Mapped[str] = mapped_column(Text)
    kind_key: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)  # IMMEDIATE | CONSOLIDATED
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    time_zone: Mapped[str | None] = mapped_column(Text)
    event_count: Mapped[int] = mapped_column(Integer, default=0)
    unique_count: Mapped[int] = mapped_column(Integer, default=0)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, default="PENDING")  # PENDING SENDING SENT RETRYING FAILED SKIPPED
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    skip_reason: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text, default="")
    body_text: Mapped[str | None] = deferred(mapped_column(Text))
    body_html: Mapped[str | None] = deferred(mapped_column(Text))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dedupe_key: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class EmailPrefQueue(Base):
    """One person's copy of one event; ``delivery_id`` is set when an email claims it."""

    __tablename__ = "email_pref_queue"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("email_pref_events.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    kind_key: Mapped[str] = mapped_column(Text)
    delivery_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("email_pref_deliveries.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- scheduled reports (migration 020)
class ScheduledReport(Base):
    """A report of counts e-mailed on a schedule. ``company_id`` None: the super admin's platform report.
    ``definition`` is the builder's form (app/reports/model.py ReportDefinition, as JSON)."""

    __tablename__ = "scheduled_reports"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"),
                                                   server_default=COMPANY_DEFAULT)
    owner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    owner_name: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    cadence: Mapped[str] = mapped_column(Text)  # daily weekly monthly
    time_zone: Mapped[str] = mapped_column(Text)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    definition_version: Mapped[int] = mapped_column(SmallInteger, default=1)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_id: Mapped[int | None] = mapped_column(BigInteger)
    last_status: Mapped[str | None] = mapped_column(Text)  # sent partly_sent failed skipped
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    stopped_reason: Mapped[str | None] = mapped_column(Text)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ScheduledReportRun(Base):
    """One send of a report (scheduled, Send now or a test), with the report model and the files as sent.
    The file bytes and the snapshot are deferred: lists never load them."""

    __tablename__ = "scheduled_report_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"),
                                                   server_default=COMPANY_DEFAULT)
    report_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("scheduled_reports.id", ondelete="SET NULL"))
    report_name: Mapped[str] = mapped_column(Text)
    owner_name: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)  # scheduled send_now test
    status: Mapped[str] = mapped_column(Text, default="building")  # building sending sent partly_sent failed skipped
    reason: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    time_zone: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    covers: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any] | None] = deferred(mapped_column(JSONB))
    attached: Mapped[bool] = mapped_column(Boolean, default=True)
    pdf_name: Mapped[str | None] = mapped_column(Text)
    pdf_size: Mapped[int | None] = mapped_column(Integer)
    pdf_data: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    xlsx_name: Mapped[str | None] = mapped_column(Text)
    xlsx_size: Mapped[int | None] = mapped_column(Integer)
    xlsx_data: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    files_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScheduledReportDelivery(Base):
    """One e-mail of a run: one recipient, its result, and when its stop link was used."""

    __tablename__ = "scheduled_report_deliveries"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"),
                                                   server_default=COMPANY_DEFAULT)
    run_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("scheduled_report_runs.id", ondelete="CASCADE"))
    address: Mapped[str] = mapped_column(Text)
    recipient_key: Mapped[str] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text, default="pending")  # pending sent failed skipped
    error: Mapped[str | None] = mapped_column(Text)
    server_name: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
