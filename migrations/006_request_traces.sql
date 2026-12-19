-- Per-request traces for the HTTP API (Phase 4). Numbers and names only: never resume text, job text, prompts,
-- responses, filenames or contact data. stages = {"extract": ms, "parse": ms, ...}.

CREATE TABLE IF NOT EXISTS request_traces (
    id                 BIGSERIAL PRIMARY KEY,
    request_id         UUID NOT NULL UNIQUE,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    endpoint           TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    http_status        INTEGER,
    total_ms           INTEGER,
    stages             JSONB NOT NULL DEFAULT '{}'::jsonb,
    llm_calls          INTEGER NOT NULL DEFAULT 0,
    prompt_tokens      INTEGER NOT NULL DEFAULT 0,
    completion_tokens  INTEGER NOT NULL DEFAULT 0,
    est_cost_usd       NUMERIC(12, 6),
    cloud_opt_in       BOOLEAN NOT NULL DEFAULT FALSE,
    error_kind         TEXT
);

CREATE INDEX IF NOT EXISTS idx_request_traces_created ON request_traces (created_at DESC);

ALTER TABLE llm_calls ADD COLUMN IF NOT EXISTS request_id UUID;
CREATE INDEX IF NOT EXISTS idx_llm_calls_request ON llm_calls (request_id);
