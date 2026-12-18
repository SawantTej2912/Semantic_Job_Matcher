-- Labelled evaluation sets. eval_set 'v1' is bound to the frozen snapshot schema eval_v1.
-- Queries are synthetic personas; labels are graded 0-3 (LLM judge or human audit).

CREATE TABLE IF NOT EXISTS eval_queries (
    eval_set     TEXT NOT NULL,
    query_id     TEXT NOT NULL,
    persona      JSONB NOT NULL,
    resume_text  TEXT NOT NULL,
    generator    JSONB NOT NULL DEFAULT '{}'::jsonb,   -- {provider, model}
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (eval_set, query_id)
);

CREATE TABLE IF NOT EXISTS eval_labels (
    id              BIGSERIAL PRIMARY KEY,
    eval_set        TEXT NOT NULL,
    query_id        TEXT NOT NULL,
    job_uid         TEXT NOT NULL,
    grade           SMALLINT NOT NULL CHECK (grade BETWEEN 0 AND 3),
    reason          TEXT,
    judge_provider  TEXT,
    judge_model     TEXT,
    label_source    TEXT NOT NULL CHECK (label_source IN ('llm', 'human')),
    labeler         TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (eval_set, query_id, job_uid, label_source, labeler)
);

CREATE INDEX IF NOT EXISTS idx_eval_labels_query ON eval_labels (eval_set, query_id);
