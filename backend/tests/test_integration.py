# featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1
"""End-to-end tests against PostgreSQL + pgvector with a SYNTHETIC AI provider (tests/fakes.py).

Covers: upload → background processing → structured storage → embeddings → duplicate
detection → CV versioning → JD extraction/review/confirmation → hybrid search → fitness
scoring → re-weighting without AI → shortlist → comparison → deletion.
"""

import io
import os

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

import docx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.ai.provider import set_provider_override  # noqa: E402
from tests.dbkit import company_session as session_scope  # noqa: E402
from tests.dbkit import engine, member  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402
from tests.fakes import SyntheticProvider, cv_fixture, cv_text  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}

ALEX = cv_fixture(
    "Alex Morgan", "alex@example.com", "+1 555 0100 200", "Python Developer",
    "Backend developer building REST APIs with Python and FastAPI.",
    [("Example Technologies", "Backend Developer", "2022-01", "2025-12",
      ["Developed REST APIs using FastAPI and Python", "Managed PostgreSQL databases and optimized database performance",
       "Built scalable backend applications"], ["Python", "FastAPI", "PostgreSQL"])],
    [("Python", "experience", "Developed REST APIs using FastAPI and Python"), ("FastAPI", "experience", None),
     ("PostgreSQL", "experience", None), ("AWS", "skills_list", None), ("Docker", "skills_list", None)],
    projects=[("Inventory Management System", "Developed an inventory management backend with REST APIs", ["Python", "FastAPI", "PostgreSQL"])],
    education=["Bachelor of Computer Science"],
)
BLAIR = cv_fixture(
    "Blair Chen", "blair@example.com", "+1 555 0100 300", "Data Analyst",
    "Analyst producing dashboards and reports.",
    [("Retail Co", "Data Analyst", "2021-03", "2025-06", ["Built dashboards in Power BI", "Wrote SQL reports for sales"], ["Power BI", "SQL"])],
    [("Power BI", "experience", None), ("SQL", "experience", None), ("Microsoft Excel", "skills_list", None)],
)
CASEY = cv_fixture(
    "Casey Smith", "casey@example.com", "+1 555 0100 400", "Junior Python Developer",
    "Junior developer working on Flask web applications.",
    [("Startup Ltd", "Junior Developer", "2024-07", "present", ["Built web applications using Flask and Python", "Wrote REST APIs"], ["Python", "Flask"])],
    [("Python", "experience", None), ("Flask", "experience", None), ("MySQL", "skills_list", None)],
)
ALEX_V2 = {**ALEX, "current_title": "Senior Python Developer"}
JD = {
    "job_title": "Python Backend Developer", "summary": "Build backend services with Python.", "department": None,
    "location": None, "min_experience_months": 36, "experience_requirement_text": "At least 3 years of relevant experience",
    "experience_is_mandatory": True,
    "required_skill_groups": [
        {"name": "Python", "aliases": [], "is_mandatory": True, "is_core": True, "items": [{"name": "Python", "aliases": []}]},
        {"name": "Backend frameworks", "aliases": [], "is_mandatory": False, "is_core": True,
         "items": [{"name": "FastAPI", "aliases": []}, {"name": "Flask", "aliases": []}]},
        {"name": "Databases", "aliases": [], "is_mandatory": False, "is_core": False,
         "items": [{"name": "PostgreSQL", "aliases": ["Postgres"]}, {"name": "MySQL", "aliases": []}]},
        {"name": "REST API", "aliases": [], "is_mandatory": False, "is_core": False, "items": []},
        {"name": "Containers", "aliases": [], "is_mandatory": False, "is_core": False, "items": [{"name": "Docker", "aliases": []}]},
        {"name": "Excellent communication skills", "aliases": [], "is_mandatory": False, "is_core": False, "items": []},
    ],
    "preferred_skill_groups": [
        {"name": "Cloud", "aliases": [], "is_mandatory": False, "is_core": False, "items": [{"name": "AWS", "aliases": []}]},
        {"name": "Caching", "aliases": [], "is_mandatory": False, "is_core": False, "items": [{"name": "Redis", "aliases": []}]},
    ],
    "responsibilities": ["Develop scalable backend applications", "Build REST APIs", "Optimize database performance"],
    "qualifications": [], "soft_skills": ["Teamwork"], "embedded_instructions_detected": False,
}
# The AI answered with a NUL character in a quote (seen with a real PDF): PostgreSQL cannot store it in JSONB.
MANO = cv_fixture(
    "Mano Saran", "mano@example.com", "+1 555 0100 500", "Digital Marketer", "Marketer for consumer brands.",
    [("Brand Co", "Digital Marketer", "2021-01", "present", ["Ran social media marketing campaigns"], ["SEO"])],
    [("SEO", "experience", "Social Media Marketing \u0000"), ("Social Media Marketing", "experience", "\u0000\u0000")],
)
# Same name as Blair, different email and phone: a possible duplicate for HR to review (never merged automatically)
BLAIR_TWIN = {**BLAIR, "email": "b.chen@example.org", "phone": "+44 20 7946 0000"}
FIXTURES = {"alex": ALEX, "blair": BLAIR, "casey": CASEY, "alex-v2": ALEX_V2, "jd-python": JD, "mano": MANO,
            "blair-twin": BLAIR_TWIN}


def make_docx(body: str) -> bytes:
    d = docx.Document()
    for line in body.split("\n"):
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def drain_queue():
    from app.worker.runner import work_once

    for _ in range(100):
        if not work_once("test-worker"):
            return
    raise AssertionError("queue did not drain")


@pytest.fixture(scope="module")
def client():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    provider = SyntheticProvider(FIXTURES)
    set_provider_override(provider)
    from app.main import app

    with TestClient(app) as c:
        with session_scope() as db:
            db.add(member(email="admin@example.com", full_name="Test Admin", role="developer",
                        password_hash=hash_password("correct-horse-42")))
        r = c.post("/api/auth/login", json={"email": "admin@example.com", "password": "correct-horse-42"}, headers=H)
        assert r.status_code == 200, r.text
        c.provider = provider  # type: ignore[attr-defined]
        yield c
    set_provider_override(None)


def upload(client, files):
    r = client.post("/api/documents/upload", files=[("files", (n, b, "application/octet-stream")) for n, b in files], headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_csrf_header_required(client):
    assert client.post("/api/jobs", json={}).status_code == 403


def test_upload_process_and_duplicates(client):
    files = [(f"{k}.docx", make_docx(cv_text(k, FIXTURES[k]))) for k in ("alex", "blair", "casey")]
    res = upload(client, files + [("evil.exe", b"MZ...")])
    assert res["counts"] == {"queued": 3, "duplicate": 0, "rejected": 1}
    drain_queue()
    docs = client.get("/api/documents").json()["items"]
    assert {d["status"] for d in docs} == {"completed"}, docs
    assert client.provider.extract_calls == 3

    # Exact duplicate: no AI calls, no new embeddings
    calls_before = (client.provider.extract_calls, client.provider.embed_calls)
    res = upload(client, [("alex-copy.docx", files[0][1])])
    assert res["counts"]["duplicate"] == 1
    drain_queue()
    assert (client.provider.extract_calls, client.provider.embed_calls) == calls_before


def test_profile_structure(client):
    cands = client.get("/api/candidates?q=Alex").json()["items"]
    assert len(cands) == 1
    p = client.get(f"/api/candidates/{cands[0]['id']}").json()
    assert p["total_experience_months"] == 48
    status = {s["name"]: s["evidence_status"] for s in p["skills"]}
    assert status["Python"] == "documented"
    assert status["AWS"] == "self_reported"
    assert status["Docker"] == "self_reported"
    with engine.connect() as conn:
        kinds = {k for (k,) in conn.execute(text("SELECT kind FROM candidate_embeddings WHERE candidate_id = :c"), {"c": p["id"]})}
        content = " ".join(c for (c,) in conn.execute(text("SELECT content FROM candidate_embeddings WHERE candidate_id = :c"), {"c": p["id"]}))
    assert {"profile", "skills", "experience", "role", "project", "qualification"} <= kinds
    assert "alex@example.com" not in content and "Alex" not in content and "Example Technologies" not in content


def test_jd_flow_and_matching(client):
    r = client.post("/api/jobs", json={"text": "SYNTHETIC-ID: jd-python\n" + "We are hiring a Python Backend Developer. " * 3}, headers=H)
    assert r.status_code == 201, r.text
    job_id = r.json()["id"]
    drain_queue()
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "review"
    assert job["min_experience_months"] == 36
    groups = {x["text"]: x for x in job["requirements"] if x["kind"] == "required_skill"}
    # soft skills are moved out of the scored skill groups
    assert set(groups) == {"Python", "Backend frameworks", "Databases", "REST API", "Containers"}
    assert "Excellent communication skills" in job["soft_skills"]
    assert [i["name"] for i in groups["Backend frameworks"]["items"]] == ["FastAPI", "Flask"]
    assert groups["Python"]["is_core"] and groups["Python"]["is_mandatory"] and not groups["Databases"]["is_core"]
    assert client.post(f"/api/jobs/{job_id}/match", headers=H).status_code == 400  # not confirmed yet

    # HR edits a group during review (items typed as a comma-separated group)
    reqs = [{"kind": r["kind"], "text": r["text"], "is_mandatory": r["is_mandatory"], "is_core": r["is_core"],
             "items": r["items"]} for r in job["requirements"]]
    reqs.append({"kind": "preferred_skill", "text": "Kubernetes, Helm", "is_mandatory": False, "is_core": False, "items": []})
    assert client.put(f"/api/jobs/{job_id}/requirements", json={"requirements": reqs}, headers=H).status_code == 200
    edited = client.get(f"/api/jobs/{job_id}").json()
    k8s = next(r for r in edited["requirements"] if r["text"] == "Kubernetes, Helm")
    assert [i["name"] for i in k8s["items"]] == ["Kubernetes", "Helm"]

    assert client.post(f"/api/jobs/{job_id}/confirm", headers=H).status_code == 200
    drain_queue()
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "ready"

    ai_calls = (client.provider.extract_calls, client.provider.embed_calls)
    m = client.post(f"/api/jobs/{job_id}/match", headers=H)
    assert m.status_code == 200, m.text
    data = m.json()
    assert (client.provider.extract_calls, client.provider.embed_calls) == ai_calls, "matching must not call AI"
    results = data["results"]
    names = [x["candidate_name"] for x in results]
    assert names[0] == "Alex Morgan", names
    top = results[0]
    assert top["criteria"]["experience"]["score"] == 100
    by_group = {g["name"]: g for g in top["required_groups"]}
    assert by_group["Python"]["status"] == "documented"
    assert by_group["Backend frameworks"]["matched_items"] == ["FastAPI"]  # one alternative is enough
    assert by_group["Containers"]["status"] == "listed"  # Docker only in the skills list
    assert "Docker" in top["skills_requiring_verification"]
    assert top["mandatory_requirement_status"] == "met"
    assert top["band"] in ("strong", "good", "partial", "weak") and top["band_label"]
    casey = next(x for x in results if x["candidate_name"] == "Casey Smith")
    assert {g["name"]: g for g in casey["required_groups"]}["Backend frameworks"]["matched_items"] == ["Flask"]
    assert casey["documented_match_score"] < top["documented_match_score"]
    assert top["supporting_evidence"]
    run_id = data["run"]["id"]

    # Scoring is fixed in the backend: no endpoint can change it.
    model = client.get("/api/scoring-model").json()
    assert sum(model["weights"].values()) == pytest.approx(100)
    assert client.put("/api/settings/scoring", json={"weights": {}}, headers=H).status_code in (400, 403, 404, 405)  # platform settings: super admin only
    assert client.post(f"/api/match-runs/{run_id}/rescore", json={"weights": {}}, headers=H).status_code in (404, 405)
    assert client.put(f"/api/jobs/{job_id}/scoring", json={"weights": {}}, headers=H).status_code in (404, 405)

    # Shortlist + comparison
    cid = top["candidate_id"]
    assert client.post(f"/api/jobs/{job_id}/shortlist", json={"candidate_id": cid, "match_score": top["documented_match_score"]}, headers=H).status_code == 200
    assert client.get(f"/api/jobs/{job_id}/shortlist").json()["items"][0]["candidate_id"] == cid
    ids = ",".join(str(x["candidate_id"]) for x in results[:2])
    cmp = client.get(f"/api/match-runs/{run_id}/compare?ids={ids}").json()
    assert len(cmp["candidates"]) == 2


def test_ai_summary(client):
    from app.ai.provider import AIError

    p = client.provider
    cid = client.get("/api/candidates?q=Alex").json()["items"][0]["id"]
    url = f"/api/candidates/{cid}/ai-summary"
    assert client.get(url).json() == {"summary": None, "created_at": None, "stale": False, "available": True, "reason": None}

    # Written on request: grounded skills, no name or contact details in what the AI received.
    r = client.post(url, headers=H)
    assert r.status_code == 200, r.text
    s = r.json()
    assert p.summary_calls == 1 and s["stale"] is False and s["created_at"]
    assert s["summary"]["headline"].startswith("Backend developer")
    assert s["summary"]["core_skills"] == [{"name": "Python", "evidence": "documented"},
                                           {"name": "FastAPI", "evidence": "documented"},
                                           {"name": "AWS", "evidence": "listed"}]  # Kubernetes is not Alex's skill
    sent = p.summary_prompts[-1]
    assert "Alex" not in sent and "Morgan" not in sent and "alex@example.com" not in sent and "0100" not in sent
    assert "Example Technologies" in sent and "FastAPI" in sent

    # Saved: reading it or asking again makes no AI call.
    assert client.get(url).json()["summary"] == s["summary"]
    assert client.post(url, headers=H).json()["summary"] == s["summary"] and p.summary_calls == 1

    # A profile change marks it out of date; the next request writes a new one.
    assert client.patch(f"/api/candidates/{cid}", json={"location": "Berlin"}, headers=H).status_code == 200
    assert client.get(url).json()["stale"] is True
    from tests.fakes import SYNTHETIC_SUMMARY
    p.summary_response = {**SYNTHETIC_SUMMARY, "headline": "Python backend developer based in Berlin."}
    s2 = client.post(url, headers=H).json()
    assert p.summary_calls == 2 and s2["stale"] is False and s2["summary"]["headline"].endswith("Berlin.")

    # AI failures give a clear message and keep the saved summary.
    client.patch(f"/api/candidates/{cid}", json={"location": "Remote"}, headers=H)
    p.summary_error = AIError("AI provider temporarily unavailable: 429", retryable=True)
    r = client.post(url, headers=H)
    assert r.status_code == 503 and "Try again" in r.json()["detail"] and "429" not in r.json()["detail"]
    p.summary_error = AIError("AI is not configured: the super admin adds the OpenAI API key in Settings → AI & processing",
                              retryable=False)
    r = client.post(url, headers=H)
    assert r.status_code == 503 and "Settings → AI & processing" in r.json()["detail"]
    p.summary_error = AIError("AI provider rejected the request: bad schema", retryable=False)
    assert client.post(url, headers=H).status_code == 502
    p.summary_error = None
    p.summary_response = {**SYNTHETIC_SUMMARY, "headline": "", "overview": ""}  # unusable answer
    r = client.post(url, headers=H)
    assert r.status_code == 502 and "could not write the summary" in r.json()["detail"]
    p.summary_response = None
    kept = client.get(url).json()
    assert kept["summary"]["headline"].endswith("Berlin.") and kept["stale"] is True

    # Only finished profiles can be summarised; unknown candidates are a 404.
    assert client.get("/api/candidates/999999/ai-summary").status_code == 404
    assert client.post("/api/candidates/999999/ai-summary", headers=H).status_code == 404
    with engine.begin() as conn:
        doc = conn.execute(text("SELECT active_document_id FROM candidates WHERE id = :c"), {"c": cid}).scalar()
        conn.execute(text("UPDATE candidate_documents SET status = 'processing_ai' WHERE id = :d"), {"d": doc})
    try:
        state = client.get(url).json()
        assert state["available"] is False and "being processed" in state["reason"]
        assert client.post(url, headers=H).status_code == 409
    finally:
        with engine.begin() as conn:
            conn.execute(text("UPDATE candidate_documents SET status = 'completed' WHERE id = :d"), {"d": doc})

    actions = [a["action"] for a in client.get("/api/audit-logs?action=candidate.ai_summary&limit=50").json()["items"]]
    assert len(actions) == 2  # one entry per summary written, none for reuse or failures


def test_updated_cv_creates_new_version(client):
    res = upload(client, [("alex-2026.docx", make_docx(cv_text("alex-v2", ALEX_V2)))])
    assert res["counts"]["queued"] == 1
    drain_queue()
    cands = client.get("/api/candidates?q=alex@example.com").json()["items"]
    assert len(cands) == 1
    p = client.get(f"/api/candidates/{cands[0]['id']}").json()
    assert p["current_title"] == "Senior Python Developer"
    versions = sorted(d["version_number"] for d in p["documents"] if not d["is_duplicate"])
    assert versions == [1, 2]
    # The AI summary was written from the previous CV version.
    assert client.get(f"/api/candidates/{p['id']}/ai-summary").json()["stale"] is True


def test_ai_output_with_nul_characters_is_stored(client):
    upload(client, [("mano.docx", make_docx(cv_text("mano", MANO)))])
    drain_queue()
    doc = next(d for d in client.get("/api/documents?q=mano").json()["items"])
    assert doc["status"] == "completed", doc["error_message"]
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT extracted_json::text FROM candidate_documents WHERE id = :d"), {"d": doc["id"]}).scalar()
    assert "\\u0000" not in stored and "Social Media Marketing" in stored
    cid = client.get("/api/candidates?q=Mano").json()["items"][0]["id"]
    assert client.get(f"/api/candidates/{cid}").status_code == 200


def test_delete_candidate(client):
    cid = client.get("/api/candidates?q=Blair").json()["items"][0]["id"]
    assert client.post(f"/api/candidates/{cid}/ai-summary", headers=H).status_code == 200
    assert client.delete(f"/api/candidates/{cid}", headers=H).status_code == 200
    assert client.get(f"/api/candidates/{cid}").status_code == 404
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM candidate_embeddings WHERE candidate_id = :c"), {"c": cid}).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM candidate_ai_summaries WHERE candidate_id = :c"), {"c": cid}).scalar() == 0


def test_possible_duplicate_rings_the_bell_and_is_searchable(client):
    """Global header: a CV that looks like someone on file notifies recruiters and the super admin, and both
    candidates can be found in global search as soon as the CV is processed."""
    # Blair was deleted by an earlier test: bring her back (a slightly different file, so it is not a byte duplicate)
    upload(client, [("blair-again.docx", make_docx(cv_text("blair", BLAIR) + " References on request."))])
    drain_queue()
    upload(client, [("blair-twin.docx", make_docx(cv_text("blair-twin", BLAIR_TWIN)))])
    drain_queue()
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT kind, parts, href FROM notifications WHERE kind = 'possible_duplicate'")).all()
    assert len(rows) == 1 and rows[0].href == "/candidates?tab=duplicates"
    assert rows[0].parts[1] == {"text": "Blair Chen", "bold": True}
    assert client.get("/api/notifications/unread-count").json()["count"] >= 1
    found = client.get("/api/search/palette", params={"q": "blair chen"}).json()
    cands = next(g for g in found["groups"] if g["module"] == "candidates")
    assert cands["total"] == 2 and {i["title"] for i in cands["items"]} == {"Blair Chen"}


def test_export_candidate_scores_with_a_selection(client):
    """Export anywhere: a job's candidate scores, as ranked on screen, and "Selected rows" (the compare ticks)."""
    job = next(j for j in client.get("/api/jobs").json()["items"] if j["status"] == "ready")
    meta = client.get(f"/api/exports/sources/job-scores", params={"job_id": job["id"], "selected": 2}).json()
    assert meta["scopes"] == ["filtered", "all", "selected"] and meta["selected"] == 2
    assert meta["name"] == f"Candidate scores · {job['title']}" and meta["slug"].startswith("candidate-scores-")
    body = {"source": "job-scores", "scope": "all", "params": {"job_id": str(job["id"])}, "format": "pdf",
            "columns": ["rank", "candidate_id", "candidate", "score", "band", "c_required_skills", "shortlisted"], "purpose": "export"}
    every = client.post("/api/exports/rows", json=body, headers=H).json()
    ranks = [r[0] for r in every["rows"]]
    assert ranks == sorted(ranks) and len(ranks) >= 2 and isinstance(every["rows"][0][3], float)
    assert every["groupBy"] == "band" and isinstance(every["rows"][0][6], bool)
    pick = every["rows"][1][1]
    one = client.post("/api/exports/rows", json=body | {"scope": "selected", "ids": [pick]}, headers=H).json()
    assert [r[1] for r in one["rows"]] == [pick] and one["summary"]["scope"] == "Selected rows"
    assert client.post("/api/exports/rows", json=body | {"scope": "selected", "ids": []}, headers=H).status_code == 422
