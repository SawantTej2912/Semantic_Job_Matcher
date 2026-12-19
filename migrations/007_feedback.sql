-- Match feedback from real users (Phase 5). Lives and dies with the resume row (ON DELETE CASCADE).
-- It informs what to fix next (aggregated reasons) and never enters eval data (docs/guides/feedback.md).
-- `note` is stored only after redaction (services/resume/redact.py) and is never logged.

CREATE TABLE IF NOT EXISTS match_feedback (
    id            BIGSERIAL PRIMARY KEY,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    request_id    UUID,
    resume_id     UUID NOT NULL REFERENCES resumes (resume_id) ON DELETE CASCADE,
    job_uid       TEXT NOT NULL,
    rank          INTEGER,
    similarity    REAL,
    rating        SMALLINT NOT NULL CHECK (rating IN (-1, 1)),
    reason        TEXT CHECK (reason IN ('wrong_role', 'wrong_seniority', 'wrong_location', 'missing_key_skills',
                                         'company_repeat', 'posting_stale', 'other')),
    note          TEXT CHECK (char_length(note) <= 280),
    review_status TEXT NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending', 'accepted', 'rejected')),
    reviewed_at   TIMESTAMPTZ,
    reviewer      TEXT,
    UNIQUE (resume_id, job_uid)
);

CREATE INDEX IF NOT EXISTS idx_match_feedback_created ON match_feedback (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_match_feedback_status ON match_feedback (review_status, created_at DESC);
