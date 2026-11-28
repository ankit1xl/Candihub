"""Section-specific embedding texts and embedding generation with reuse.

Personal data is excluded from every embedding text: candidate names, e-mail
addresses, phone numbers, URLs, company and institution names are not embedded.
Embeddings are reused whenever an identical section text (same model and dimensions)
was embedded before, so unchanged content is never re-embedded.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.ai.provider import AIProvider

MAX_SECTION_CHARS = 6000
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")
_PHONE = re.compile(r"\+?\d[\d\s().\-]{7,}\d")
_URL = re.compile(r"(https?://\S+|www\.\S+|linkedin\.com/\S+|github\.com/\S+)", re.I)


def scrub(text: str, extra_terms: list[str] | None = None) -> str:
    t = _EMAIL.sub(" ", text)
    t = _URL.sub(" ", t)
    t = _PHONE.sub(" ", t)
    for term in extra_terms or []:
        for token in {term, *term.split()}:
            if len(token) > 2:
                t = re.sub(r"\b" + re.escape(token) + r"\b", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()[:MAX_SECTION_CHARS]


@dataclass
class SectionText:
    kind: str
    content: str
    ref_index: int | None = None  # index into experiences / projects
    ref_position: int = 0
    section: str | None = None  # for kind="chunk": experience | project | summary | skills | education | certification


def content_hash(model: str, dims: int, text: str) -> str:
    return hashlib.sha256(f"{model}|{dims}|{text}".encode()).hexdigest()


def embed_with_reuse(db: Session, provider: AIProvider, texts: list[str], tables: tuple[type, ...]) -> list[list[float]]:
    """Embed texts, reusing stored vectors for identical content hashes."""
    model, dims = provider.embedding_model, provider.embedding_dimensions
    hashes = [content_hash(model, dims, t) for t in texts]
    found: dict[str, list[float]] = {}
    unique = list(set(hashes))
    for table in tables:
        missing = [h for h in unique if h not in found]
        if not missing:
            break
        rows = db.execute(
            select(table.content_hash, table.embedding)
            .where(table.content_hash.in_(missing), table.model == model, table.dimensions == dims)
            .ext(distinct_on(table.content_hash))
        ).all()
        for h, emb in rows:
            found[h] = list(emb)
    to_embed = [(h, t) for h, t in dict(zip(hashes, texts)).items() if h not in found]
    if to_embed:
        vectors = provider.embed([t for _, t in to_embed])
        for (h, _), v in zip(to_embed, vectors, strict=True):
            found[h] = v
    return [found[h] for h in hashes]
