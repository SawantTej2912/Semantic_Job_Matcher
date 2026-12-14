-- Phase 0: multi-source job corpus with native pgvector embeddings.
-- Replaces jobs_enriched (JSON-text embeddings, RemoteOK-only ids).

CREATE EXTENSION IF NOT EXISTS vector;

-- One row per board fetch (or a single RemoteOK feed fetch).
CREATE TABLE ingestion_runs (
    run_id        UUID PRIMARY KEY,
    source        TEXT NOT NULL,
    board         TEXT NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL DEFAULT 'running',   -- running | succeeded | failed
    fetched       INT NOT NULL DEFAULT 0,
    filtered      INT NOT NULL DEFAULT 0,
    new           INT NOT NULL DEFAULT 0,
    updated       INT NOT NULL DEFAULT 0,
    unchanged     INT NOT NULL DEFAULT 0,
    closed        INT NOT NULL DEFAULT 0,
    error         TEXT
);
CREATE INDEX idx_ingestion_runs_board ON ingestion_runs (source, board, started_at DESC);

-- Raw source payloads, so postings can be re-normalized without re-fetching.
CREATE TABLE raw_postings (
    job_uid       TEXT PRIMARY KEY,
    source        TEXT NOT NULL,
    board         TEXT NOT NULL,
    payload       JSONB NOT NULL,
    payload_hash  TEXT NOT NULL,
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Canonical, normalized postings (the live corpus).
CREATE TABLE jobs (
    job_uid               TEXT PRIMARY KEY,           -- {source}:{board}:{source_job_id}
    source                TEXT NOT NULL,
    board                 TEXT NOT NULL,
    source_job_id         TEXT NOT NULL,
    company               TEXT NOT NULL,
    company_key           TEXT NOT NULL,              -- normalized company name; dedup scope across sources
    title                 TEXT NOT NULL,
    department            TEXT,
    employment_type       TEXT,
    workplace_type        TEXT,                       -- remote | hybrid | onsite | unknown
    is_remote             BOOLEAN NOT NULL DEFAULT FALSE,
    locations             TEXT[] NOT NULL DEFAULT '{}',
    description_text      TEXT NOT NULL,
    description_html      TEXT,
    sections              JSONB NOT NULL DEFAULT '[]',
    compensation          JSONB,
    apply_url             TEXT,
    language              TEXT,
    skills                TEXT[] NOT NULL DEFAULT '{}',
    seniority             TEXT,
    content_hash          TEXT NOT NULL,
    dup_group_id          TEXT,                       -- job_uid of the canonical posting in its near-dup group
    normalization_version INT NOT NULL,
    source_posted_at      TIMESTAMPTZ,
    source_updated_at     TIMESTAMPTZ,
    first_seen_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at             TIMESTAMPTZ,
    is_active             BOOLEAN NOT NULL DEFAULT TRUE,
    missed_fetches        INT NOT NULL DEFAULT 0,
    UNIQUE (source, board, source_job_id)
);
CREATE INDEX idx_jobs_board_active ON jobs (source, board) WHERE is_active;
CREATE INDEX idx_jobs_company_key ON jobs (company_key) WHERE is_active;
CREATE INDEX idx_jobs_content_hash ON jobs (content_hash);
CREATE INDEX idx_jobs_dup_group ON jobs (dup_group_id);
CREATE INDEX idx_jobs_seniority ON jobs (seniority);

-- Embeddings keyed by model so models never mix and can be compared side by side.
-- Dimension is untyped so models of different sizes can coexist; exact search for now.
CREATE TABLE job_embeddings (
    job_uid     TEXT NOT NULL REFERENCES jobs (job_uid) ON DELETE CASCADE,
    model_id    TEXT NOT NULL,
    dim         INT NOT NULL,
    embedding   vector NOT NULL,
    text_hash   TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (job_uid, model_id),
    CHECK (vector_dims(embedding) = dim)
);

-- Searchable postings: active and canonical within their duplicate group.
CREATE VIEW searchable_jobs AS
SELECT * FROM jobs
WHERE is_active AND (dup_group_id IS NULL OR dup_group_id = job_uid);

DROP TABLE IF EXISTS jobs_enriched;
