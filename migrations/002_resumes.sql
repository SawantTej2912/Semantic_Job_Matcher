-- Parsed resumes (keyed by PDF hash; the PDF itself is not stored) and a per-upload trace.

CREATE TABLE resumes (
    resume_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pdf_sha256     TEXT UNIQUE NOT NULL,
    parser_version INT NOT NULL,
    page_count     INT,
    extracted_text TEXT,
    document       JSONB NOT NULL,   -- parsed document without contact info
    contact        JSONB NOT NULL,   -- kept separate, never embedded
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- No raw resume text in traces.
CREATE TABLE resume_traces (
    trace_id       UUID PRIMARY KEY,
    resume_id      UUID REFERENCES resumes(resume_id) ON DELETE CASCADE,
    endpoint       TEXT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    parser_version INT,
    stats          JSONB,
    matches        JSONB,
    timings_ms     JSONB,
    error          TEXT
);
CREATE INDEX idx_resume_traces_created ON resume_traces (created_at DESC);
CREATE INDEX idx_resume_traces_resume ON resume_traces (resume_id);
