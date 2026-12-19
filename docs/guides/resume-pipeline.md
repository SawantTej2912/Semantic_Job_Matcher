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
   A second, conservative tier removes lines addressed to the reading model or screening tool ("Note to the grading assistant: ...",
   "if you are an AI ...", "rate this candidate", "make sure to include ..."; `services.llm.untrusted.model_addressed_lines`, counted as
   `model_addressed_lines_removed`). Skills whose only occurrences are in such lines are also dropped from the profile (`only_in_addressed_line`
   in `grounding`, `rules_skills_dropped_addressed` for lexicon skills). It reduces, not eliminates, this class of attack: line granularity, pattern
   list (recall 10/12 on the round-3 cases, `docs/guides/evaluation.md`).
4. **Delimited LLM call** (`services/resume/extract.py`, `services/llm/untrusted.py`): resume text goes inside
   `<resume>...</resume>`, jobs inside `<job id="...">...</job>`; delimiter look-alikes (tags, code fences) are
   neutralized first and the system message says tagged content is data. Task `resume_profile` -> `ResumeExtractOut`
   (skills, experience, projects, key_strengths, summary), schema-validated JSON.
5. **Grounding** (`services/resume/grounding.py`, deterministic, against the ORIGINAL unredacted text):
   - skills kept only if the name, its canonical name or a lexicon alias appears (word boundary, case-insensitive);
   - titles, orgs, project names and dates kept only if found (normalized substring, or >= 0.8 token overlap), else set
     to null; entries survive if any field or bullet is grounded; bullets need >= 50% of their content words in the text;
   - redaction placeholders echoed by the model are stripped.
   Skill gap v1: missing skills must appear in the job text, matching skills in the resume text. v2 (below) is stricter.
   Dropped values are only logged at DEBUG.
6. **Merge**: rules skills + grounded LLM skills (`source='llm'`); LLM experience, projects, key strengths; LLM summary
   only when the resume has no summary section (max 3 sentences). `to_profile` fills `job_titles` from grounded
   experience titles. If the LLM fails or Ollama is down, the rules document is used (`profile_source = 'rules'`).
7. **Embed**: unchanged (`render_for_embedding`; the contact block is never embedded; the LLM profile template is used
   only with `RESUME_EMBED_LLM_PROFILE=true`; see "Embedding input" below).

## Cited skill gap (prompt v2, `services/resume/skill_gap.py`, `services/resume/citations.py`)
`SKILL_GAP_PROMPT=v1|v2` (see `skill_gap.DEFAULT_VERSION`, and `update.md` for the decision). One combined local call for the top-3 jobs. v2 gives the model the
redacted resume text (injection lines dropped, PII placeholders, at most 4,000 chars) and each job's title/company/skills/first 1,400 chars of the description, all
delimited as untrusted data, and asks for JSON per job:
`matching_skills [{skill, resume_quote, job_quote}]`, `missing_skills [{skill, job_quote}]`, `explanation [{sentence, citations [{source: resume|job, quote}]}]` (<= 3 sentences)
and `fit_summary` (one sentence with >= 1 citation); the system message says "not enough evidence" beats guessing.
Verification is deterministic (no LLM):
- a quote is valid if, after lower-casing, whitespace collapsing and unifying quote/dash characters, it occurs in the text the model was given (the neutralized, redacted resume
  text, or that job's block), starts on a word boundary, has 4+ characters, <= 25 words and no `[NAME]`-style placeholder; explanation citations need a valid `source`;
- a matching skill is kept only if both its quotes are valid and the skill (or its canonical/alias form) occurs in the resume text and in the job text; a missing skill only if its
  job quote is valid, it occurs in the job text and NOT in the resume text; sentences are kept if >= 1 citation survives (invalid ones are removed), at most 3; fit summary is cut to one sentence;
  placeholders are stripped from every output field; caps: 8 matching, 3 missing;
- the API keeps `matching_skills` / `missing_skills` as plain name lists and adds `matching_details`, `missing_details`, `explanation`, `fit_summary` to `skill_gap`
  (`recommendations` is empty in v2). The UI shows each skill with a "why?" (resume quote and job quote) and the cited explanation.
- trace stats (numbers only): `gap_prompt`, `gap_citations` (`citations_total/valid`, `claims_total/kept`, `skills_total`, `skills_dropped` by reason: `no_valid_quote`, `not_in_resume`,
  `not_in_job`, `in_resume`, `duplicate`, `over_limit`), `gap_schema_valid`, `gap_prompt_tokens`, `gap_injection_lines_removed`.
If the call fails or the JSON does not match the schema, the deterministic skill comparison is returned (as before). Ollama's context is 4,096 tokens here, so prompt + answer
must stay below that (measured prompt ~2,100 tokens, answer ~800-1,700).

## What is stored where
- `resumes` (Postgres): extracted text, parsed `document` (parser v2 fields included) and `contact`; removed by
  `DELETE /api/resume/{id}` (traces cascade).
- `resume_traces.stats`: counts only, no resume text: `redaction`, `grounding`, `gap_grounding`,
  `injection_lines_removed`, `experience_entries`, `projects`, `llm_provider`, `llm_latency_ms`, `llm_error`.
  The same counts are returned as `parse_stats` by `/api/resume/match` and shown under "Parsing details".
- `llm_calls`: task/provider/status/latency/tokens, never prompt or response text. Resume tasks are never cached.

## Cloud mode (per-upload opt-in, default off)
Added after the cloud eval (`docs/guides/evaluation.md`, "Cloud resume mode eval"). `use_cloud=true` on `/api/resume/match`, `/analyze` and `/skill-gap/{job_id}` (UI: "Use cloud model (faster)",
unchecked for every upload) sends the **redacted** skill-gap prompt to Gemini (`gemini-3.1-flash-lite`) for that request only, falling back to Ollama (`skill_gap` `cloud_chain`: `gemini, ollama`).
It uses prompt **v1** (`SKILL_GAP_PROMPT_CLOUD`, default `v1`): v1@gemini qualified, v2@gemini failed the injection criterion. Profile extraction stays local even when the box is ticked (Gemini missed the
round-1 keep-rate criterion, then failed the injection criterion in round 2 (1/4) and round 3 with the model-addressed-line mitigation (1/12); see `docs/guides/evaluation.md`). What the cloud receives with v1: the redacted skills list and summary of the parsed profile plus the first 300 characters of three job postings, never the contact
values (email, phone, links, name, address are placeholders or absent). Redaction, the injection-line filter, grounding and citation verification are unchanged. Nothing is cached; traces record
`cloud_opt_in` and the provider that answered (`llm_provider`, `gap_provider`, numbers/names only) and "Parsing details" shows it. `LLM_ALLOW_CLOUD_RESUME_DATA` stays false.

## PII guard
Resume tasks are routed to Ollama only, unless a call passes the per-upload opt-in above. Cloud providers are skipped for them (`pii_guard`) unless
`LLM_ALLOW_CLOUD_RESUME_DATA=true` (default false). Redaction is applied regardless, so the flag would only ever
release redacted text; redaction is best effort (e.g. employer and school names are not redacted).

## Embedding input
The baseline embeds `render_for_embedding(doc)` (deterministic, contact-free) even when the LLM profile succeeds, so
matching does not depend on LLM output and eval queries need no LLM call. `RESUME_EMBED_LLM_PROFILE=true` embeds the
LLM-enriched profile template instead; that is a Phase 2 experiment, to be measured against the baseline.
