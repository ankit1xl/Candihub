"""Build the calibration feature cache with the REAL pipeline (real AI extraction + embeddings).

    python -m tests.calibration.build

* Uses a separate database (CALIB_DATABASE_URL, default .../ats_calib) whose schema is DROPPED.
* Real CVs ("db:<candidate id>") are read from the main database's original files.
* Output: tests/calibration/features.json: scoring inputs only. Evidence quotes, names and
  role titles are removed so no personal data is stored in the repository.

The cache lets ``tests/test_calibration.py`` verify the fixed scoring model offline.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
MAIN_DB = os.environ.get("MAIN_DATABASE_URL", "postgresql+psycopg://ats:ats-dev-password@127.0.0.1:5433/ats")
CALIB_DB = os.environ.get("CALIB_DATABASE_URL", "postgresql+psycopg://ats:ats-dev-password@127.0.0.1:5433/ats_calib")

os.environ["DATABASE_URL"] = CALIB_DB
os.environ["RUN_WORKER_IN_API"] = "false"
os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="ats-calib-")
os.environ["ADMIN_EMAIL"] = ""
os.environ["ADMIN_PASSWORD"] = ""


def real_cv_bytes(candidate_id: int) -> tuple[str, bytes]:
    from sqlalchemy import create_engine, text

    eng = create_engine(MAIN_DB)
    with eng.connect() as conn:
        row = conn.execute(text(
            "SELECT d.original_filename, d.storage_path FROM candidates c "
            "JOIN candidate_documents d ON d.id = c.active_document_id WHERE c.id = :c"), {"c": candidate_id}).one()
    eng.dispose()
    return row[0], (BACKEND / "storage" / row[1]).read_bytes()


def docx_bytes(text_: str) -> bytes:
    import docx

    d = docx.Document()
    for line in text_.splitlines():
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def strip_personal(features: dict) -> dict:
    for r in features["roles"]:
        r["title"] = r["company"] = None
        r["ref_id"] = None
    for g in features["groups"].values():
        g["semantic_evidence"] = None
        for i in g["items"].values():
            i["evidence"] = None
    for m in features["requirement_matches"].values():
        m["evidence"] = m["label"] = None
    return features


def _in_1xl_infra():
    """The calibration data lives in the default company (every record belongs to one; see app/tenancy.py)."""
    from sqlalchemy import text

    from app import tenancy
    from app.db import owner_engine

    with owner_engine.connect() as conn:
        cid = conn.execute(text("SELECT id FROM companies WHERE slug = '1xl-infra'")).scalar_one()
    return tenancy.use(tenancy.company(cid))


def main(reuse: bool = False) -> None:
    spec_file = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    from app.db import session_scope

    if reuse:
        meta = json.loads((HERE / "features.json").read_text(encoding="utf-8"))["meta"]
        with _in_1xl_infra():
            compute_and_write(meta["documents"], meta["jobs"])
        return
    from app.db import owner_engine

    with owner_engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;")
    from app.migrate import run_migrations

    run_migrations()
    with _in_1xl_infra():
        _build(spec_file, session_scope)


def _build(spec_file: dict, session_scope) -> None:
    from app.models import JobDescription
    from app.processing.ingest import ingest_cv_bytes
    from app.processing.jd_pipeline import embed_job, extract_job
    from app.worker.runner import work_once

    doc_ids: dict[str, int] = {}
    with session_scope() as db:
        for key, meta in spec_file["cvs"].items():
            src = meta["source"]
            if src.startswith("db:"):
                name, data = real_cv_bytes(int(src[3:]))
            else:
                name, data = f"{key}.docx", docx_bytes((HERE / src).read_text(encoding="utf-8"))
            res = ingest_cv_bytes(db, name, data, None)
            if res.status != "queued":
                sys.exit(f"{key}: {res.status} {res.message}")
            doc_ids[key] = res.document_id
    print(f"processing {len(doc_ids)} CVs with the real AI provider ...")
    while work_once("calibration"):
        pass

    job_ids: dict[str, int] = {}
    with session_scope() as db:
        for key, path in spec_file["jobs"].items():
            j = JobDescription(title="Untitled job", status="processing", source_type="text",
                               raw_text=(HERE / path).read_text(encoding="utf-8"))
            db.add(j)
            db.flush()
            job_ids[key] = j.id
    for key, jid in job_ids.items():
        print(f"extracting + embedding JD {key} ...")
        extract_job(jid)
        embed_job(jid)
    compute_and_write(doc_ids, job_ids)


def compute_and_write(doc_ids: dict[str, int], job_ids: dict[str, int]) -> None:
    from app.config import get_settings
    from app.db import session_scope
    from app.matching.engine import build_job_spec, compute_features
    from app.models import CandidateDocument, JobDescription

    out: dict = {"meta": {"documents": doc_ids, "jobs": job_ids}, "jobs": {}}
    with session_scope() as db:
        cand_of = {}
        for key, did in doc_ids.items():
            d = db.get(CandidateDocument, did)
            if d.status != "completed":
                sys.exit(f"{key}: processing {d.status}: {d.error_message}")
            cand_of[key] = d.candidate_id
        for jkey, jid in job_ids.items():
            job = db.get(JobDescription, jid)
            spec = build_job_spec(db, job)
            feats = compute_features(db, jid, spec, list(cand_of.values()), get_settings().embedding_model)
            out["jobs"][jkey] = {
                "spec": spec.to_dict(),
                "features": {k: strip_personal(feats[c].to_dict()) for k, c in cand_of.items()},
            }
            print(f"  {jkey}: {len(spec.required_groups)} required groups, {len(spec.preferred_groups)} preferred, "
                  f"{len(spec.responsibilities)} responsibilities, {len(spec.qualifications)} qualifications")
    (HERE / "features.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print("wrote", HERE / "features.json")


if __name__ == "__main__":
    main(reuse="--reuse" in sys.argv)
