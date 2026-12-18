-- LLM layer: response cache and per-call log. Neither table stores prompt or response text
-- in the log (PII); the cache stores validated responses keyed by a hash of the request.

CREATE TABLE IF NOT EXISTS llm_cache (
    key         TEXT PRIMARY KEY,
    response    JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS llm_calls (
    id                 BIGSERIAL PRIMARY KEY,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    task               TEXT NOT NULL,
    provider           TEXT NOT NULL,
    model              TEXT,
    status             TEXT NOT NULL CHECK (status IN ('ok', 'error', 'skipped')),
    error_kind         TEXT,
    latency_ms         INTEGER,
    prompt_tokens      INTEGER,
    completion_tokens  INTEGER,
    cache_hit          BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS idx_llm_calls_created ON llm_calls (created_at DESC);
