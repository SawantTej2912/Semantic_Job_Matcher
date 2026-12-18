-- Phase 2 experiment 2: stored full-text vector for lexical retrieval.
-- A generated STORED column (title weight A, description weight B) so ts_rank_cd needs no on-the-fly to_tsvector
-- (an expression index alone only helps the match, not the ranking: measured ~6 s/query either way on eval_v1).
-- Ingestion upserts list their columns explicitly, so the generated column never needs a value.
-- Snapshot schemas get the same column + index via `python -m services.retrieval.fulltext ensure eval_v1`.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS fts tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english', coalesce(title, '')), 'A')
    || setweight(to_tsvector('english', coalesce(description_text, '')), 'B')) STORED;
CREATE INDEX IF NOT EXISTS idx_jobs_fts ON jobs USING GIN (fts);
-- SELECT * is expanded when a view is created: re-create it so it exposes the new (last) column.
CREATE OR REPLACE VIEW searchable_jobs AS
SELECT * FROM jobs
WHERE is_active AND (dup_group_id IS NULL OR dup_group_id = job_uid);
