# Resume pipeline (parser v2)

```
PDF -> extract text (first 3 pages) -> rules parse (v1) -> redact -> delimited LLM extraction (Ollama)
    -> grounding check -> merge -> embed -> store
```

1. **Extract**: PyMuPDF, first 3 pages (`resume_service.extract_pdf`).
2. **Rules parse** (`services/resume/parser.py`): sections, contact block, lexicon skills, education, experience years.
   Rules always win for contact, dates / `experience_years` and lexicon skills.
3. **Redact** (`services/resume/redact.py`): emails, phones, URLs/handles, the contact name (full name and each token of
   3+ chars, whole word) and street-address lines become `[EMAIL]`, `[PHONE]`, `[URL]`, `[NAME]`, `[ADDRESS]`.
   Applied to every resume-derived text sent to any provider, local Ollama included, in both resume extraction and
   skill gap. Lines that are obvious injection attempts ("ignore previous instructions...") are dropped from what the
   LLM sees and counted (`injection_lines_removed`).
4. **Delimited LLM call** (`services/resume/extract.py`, `services/llm/untrusted.py`): resume text goes inside
   `<resume>...</resume>`, jobs inside `<job id="...">...</job>`; delimiter look-alikes (tags, code fences) are
   neutralized first and the system message says tagged content is data. Task `resume_profile` -> `ResumeExtractOut`
   (skills, experience, projects, key_strengths, summary), schema-validated JSON.
5. **Grounding** (`services/resume/grounding.py`, deterministic, against the ORIGINAL unredacted text):
   - skills kept only if the name, its canonical name or a lexicon alias appears (word boundary, case-insensitive);
   - titles, orgs, project names and dates kept only if found (normalized substring, or >= 0.8 token overlap), else set
     to null; entries survive if any field or bullet is grounded; bullets need >= 50% of their content words in the text;
   - redaction placeholders echoed by the model are stripped.
   Skill gap: missing skills must appear in the job text, matching skills in the resume text.
   Dropped values are only logged at DEBUG.
6. **Merge**: rules skills + grounded LLM skills (`source='llm'`); LLM experience, projects, key strengths; LLM summary
   only when the resume has no summary section (max 3 sentences). `to_profile` fills `job_titles` from grounded
   experience titles. If the LLM fails or Ollama is down, the rules document is used (`profile_source = 'rules'`).
7. **Embed**: unchanged (`render_for_embedding`; the contact block is never embedded; the LLM profile template is used
   only with `RESUME_EMBED_LLM_PROFILE=true`; see "Embedding input" below).

## What is stored where
- `resumes` (Postgres): extracted text, parsed `document` (parser v2 fields included) and `contact`; removed by
  `DELETE /api/resume/{id}` (traces cascade).
- `resume_traces.stats`: counts only, no resume text: `redaction`, `grounding`, `gap_grounding`,
  `injection_lines_removed`, `experience_entries`, `projects`, `llm_provider`, `llm_latency_ms`, `llm_error`.
  The same counts are returned as `parse_stats` by `/api/resume/match` and shown under "Parsing details".
- `llm_calls`: task/provider/status/latency/tokens, never prompt or response text. Resume tasks are never cached.

## PII guard
Resume tasks are routed to Ollama only. Cloud providers are skipped for them (`pii_guard`) unless
`LLM_ALLOW_CLOUD_RESUME_DATA=true` (default false). Redaction is applied regardless, so the flag would only ever
release redacted text; redaction is best effort (e.g. employer and school names are not redacted).

## Embedding input
The baseline embeds `render_for_embedding(doc)` (deterministic, contact-free) even when the LLM profile succeeds, so
matching does not depend on LLM output and eval queries need no LLM call. `RESUME_EMBED_LLM_PROFILE=true` embeds the
LLM-enriched profile template instead; that is a Phase 2 experiment, to be measured against the baseline.
