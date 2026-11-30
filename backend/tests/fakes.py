"""SYNTHETIC TEST DOUBLES: used only by the test-suite, never in production workflows.

``SyntheticProvider`` replaces the AI provider so integration tests run offline and
deterministically:

* embeddings: hashed bag-of-words vectors (cosine similarity ≈ word overlap);
* extraction: returns pre-written structured data for synthetic CVs/JDs identified
  by a ``SYNTHETIC-ID:`` marker in the document text.
"""

from __future__ import annotations

import hashlib
import math
import re

from app.config import get_settings

WORD = re.compile(r"[a-z0-9+#.]+")


def hashed_embedding(text: str, dims: int) -> list[float]:
    v = [0.0] * dims
    for tok in WORD.findall(text.lower()):
        tok = tok.strip(".")
        if len(tok) < 2:
            continue
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        v[h % dims] += 1.0 if (h >> 64) % 2 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    if n == 1.0 and not any(v):
        v[0] = 1.0
    return [x / n for x in v]


class SyntheticProvider:
    def __init__(self, fixtures: dict[str, dict]):
        s = get_settings()
        self.extraction_model = "synthetic-test-extractor"
        self.embedding_model = s.embedding_model
        self.embedding_dimensions = s.embedding_dimensions
        self.fixtures = fixtures
        self.embed_calls = 0
        self.embedded_texts = 0
        self.extract_calls = 0
        # Candidate AI summaries: the canned answer, an error to raise instead, and what was sent.
        self.summary_calls = 0
        self.summary_prompts: list[str] = []
        self.summary_response: dict | None = None
        self.summary_error: Exception | None = None

    def extract_structured(self, *, system, user, schema_name, schema):
        if schema_name == "candidate_summary":
            self.summary_calls += 1
            self.summary_prompts.append(user)
            if self.summary_error is not None:
                raise self.summary_error
            return self.summary_response or SYNTHETIC_SUMMARY
        self.extract_calls += 1
        m = re.search(r"SYNTHETIC-ID:\s*([\w-]+)", user)
        if not m or m.group(1) not in self.fixtures:
            raise AssertionError("synthetic document without fixture")
        return self.fixtures[m.group(1)]

    def embed(self, texts):
        self.embed_calls += 1
        self.embedded_texts += len(texts)
        return [hashed_embedding(t, self.embedding_dimensions) for t in texts]

    def ocr_image(self, png_bytes):
        return ""


SYNTHETIC_SUMMARY = {
    "headline": "Backend developer with about four years of Python and FastAPI work.",
    "overview": "The candidate builds REST APIs and maintains PostgreSQL databases.",
    "strengths": [{"title": "API development", "detail": "Developed REST APIs with FastAPI at Example Technologies."}],
    "experience_highlights": ["Backend Developer at Example Technologies, 2022 to 2025"],
    "core_skills": ["Python", "FastAPI", "AWS", "Kubernetes"],  # Kubernetes is not in the CV: must be dropped
    "to_verify": ["AWS is only listed, without work examples"],
    "interview_questions": ["Which FastAPI service did you design end to end?"],
}


def cv_fixture(name, email, phone, title, summary, roles, skills, projects=(), education=(), certs=()):
    return {
        "full_name": name, "email": email, "phone": phone, "location": "Remote", "current_title": title,
        "professional_summary": summary,
        "experience": [
            {"company": r[0], "title": r[1], "location": None, "start_date": r[2], "end_date": r[3],
             "responsibilities": r[4], "achievements": [], "skills_used": r[5]}
            for r in roles
        ],
        "skills": [{"name": s, "category": "technical", "source_section": sec, "evidence": ev} for s, sec, ev in skills],
        "projects": [{"name": p[0], "description": p[1], "technologies": p[2], "achievements": []} for p in projects],
        "education": [{"degree": e, "field_of_study": None, "institution": None, "start_year": None, "end_year": None} for e in education],
        "certifications": [{"name": c, "issuer": None, "year": None} for c in certs],
        "industries": [],
        "embedded_instructions_detected": False,
    }


def cv_text(fixture_id: str, fx: dict) -> str:
    """Render a synthetic CV document whose text contains every extracted value."""
    lines = [f"SYNTHETIC-ID: {fixture_id}", fx["full_name"], fx["email"], fx["phone"], fx["current_title"], "",
             "Summary", fx["professional_summary"] or "", "", "Experience"]
    for e in fx["experience"]:
        lines.append(f"{e['title']} \u2014 {e['company']} ({e['start_date']} to {e['end_date']})")
        lines += [f"• {r}" for r in e["responsibilities"]]
        if e["skills_used"]:
            lines.append("Technologies: " + ", ".join(e["skills_used"]))
    lines += ["", "Projects"]
    for p in fx["projects"]:
        lines.append(f"{p['name']}: {p['description']} ({', '.join(p['technologies'])})")
    lines += ["", "Skills", ", ".join(s["name"] for s in fx["skills"]), "", "Education"]
    lines += [e["degree"] for e in fx["education"]]
    lines += [c["name"] for c in fx["certifications"]]
    return "\n".join(lines)
