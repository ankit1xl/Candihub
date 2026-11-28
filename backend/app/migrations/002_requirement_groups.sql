-- Scoring model r2: skill requirement groups, CV evidence chunks, fixed backend scoring.

-- Skill requirements become groups of interchangeable items, e.g.
--   "Vector databases" = [{"name":"Pinecone","aliases":[...]}, {"name":"Qdrant",...}]
ALTER TABLE job_requirements ADD COLUMN items JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE job_requirements ADD COLUMN aliases JSONB NOT NULL DEFAULT '[]'::jsonb;

-- Fine-grained CV evidence: one embedding per bullet / project / education entry.
ALTER TABLE candidate_embeddings ADD COLUMN section TEXT;
ALTER TABLE candidate_embeddings DROP CONSTRAINT IF EXISTS candidate_embeddings_kind_check;
ALTER TABLE candidate_embeddings ADD CONSTRAINT candidate_embeddings_kind_check
    CHECK (kind IN ('profile', 'skills', 'experience', 'role', 'project', 'qualification', 'chunk'));
CREATE INDEX candidate_embeddings_chunk_idx ON candidate_embeddings (candidate_id) WHERE kind = 'chunk';

-- One embedding per JD requirement (skill group, responsibility, qualification).
ALTER TABLE job_embeddings DROP CONSTRAINT IF EXISTS job_embeddings_kind_check;
ALTER TABLE job_embeddings ADD CONSTRAINT job_embeddings_kind_check
    CHECK (kind IN ('summary', 'required_skills', 'experience', 'responsibility', 'qualification', 'requirement'));

-- Scoring is a fixed, code-defined model: per-job / per-organisation weights are removed.
DROP TABLE IF EXISTS scoring_configs;

-- Existing data must be re-processed with the new model:
--   * job descriptions return to review so their skill groups can be re-extracted;
--   * candidate embeddings are regenerated from stored structured data (no new AI extraction).
UPDATE job_descriptions SET status = 'review' WHERE status = 'ready';
INSERT INTO processing_jobs (job_type, document_id, priority, status)
SELECT 'cv_reembed', c.active_document_id, 200, 'queued'
FROM candidates c WHERE c.active_document_id IS NOT NULL;
