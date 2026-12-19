# Architecture

Companion to the [README](../README.md). Everything here was checked against the code on the `phase-6-polish` branch; for measurements see the README and
[`update.md`](../update.md).

## Diagram: ingestion and serving

```mermaid
flowchart LR
    subgraph ingest["Ingestion (no LLM)"]
        SRC["RemoteOK, Greenhouse,<br/>Lever, Ashby"] --> PROD["kafka_producer<br/>fetch, normalize, filter, enrich"]
        PROD --> K[("Kafka<br/>jobs_raw")]
        K --> CONS["kafka_consumer<br/>upsert, freshness, dedup"]
    end
    CONS --> PG[("Postgres + pgvector<br/>jobs, raw_postings,<br/>job_embeddings, fts")]
    EMB["embedder (loop 60 s)<br/>bge-base-en-v1.5"] <--> PG

    UI["Streamlit frontend"] <--> API["FastAPI backend"]
    API <--> PG
    API -->|"profile + skill gap"| OLL["Ollama (host, local)"]
    API -.->|"skill gap only, per-upload opt-in"| GEM["Gemini"]
    API --> TR["request_traces, llm_calls,<br/>resume_traces"]
    TR --> OPS["Ops tab, /api/ops/summary"]
    API --> FBK["match_feedback<br/>+ review queue"]
    PG --> SNAP["eval_v1 snapshot schema"]
    SNAP --> EV["eval harness, eval_gate.py<br/>(local); CI runs tests only"]
```

## Diagram: `POST /api/resume/match`

```mermaid
flowchart TD
    A["PDF upload (.pdf, non-empty)"] --> B["extract: PyMuPDF, first 3 pages"]
    B --> C["parse: rules parser v1<br/>sections, contact split out, lexicon skills, dates"]
    C --> D["profile: redact + drop injection lines<br/>delimited Ollama call, schema-validated"]
    D --> E["grounding: keep only what appears in the original text<br/>merge with rules document; rules only if the LLM fails"]
    E --> F["embed: contact-free deterministic text, bge-base (512 tokens)"]
    F --> G["search: dense exact top-100 in pgvector<br/>(+ optional hybrid/rerank, off by default)<br/>diversity cap: max 2 per company in top 10"]
    G --> H["skill_gap: top 3 jobs, one combined call<br/>Ollama; Gemini only if use_cloud=true"]
    H --> I["verify: skills grounded in resume/job text<br/>(v2 only: quotes verified)"]
    I --> J["response + resume_traces + request_traces row"]
    G --> J
    D -. "resume row persisted (no PDF)" .-> PGR[("resumes")]
```

## Components and where they live

| Component | Path | Role |
|---|---|---|
| Source adapters, normalization, filters | `services/ingestion/sources/`, `models.py`, `text.py`, `enrich.py`, `skills.py` | One adapter per source behind a shared HTTP client; canonical `JobPosting`; English and min-length filter; seniority from title rules, skills from an alias lexicon |
| Dedup, store, pipeline | `services/ingestion/dedup.py`, `store.py`, `pipeline.py`, `probe.py` | Identity / exact / MinHash near-duplicate groups, freshness (`first_seen`, `last_seen`, `closed_at`), `--direct` mode without Kafka |
| Kafka producer / consumer | `services/kafka/producer.py`, `consumer.py` | Producer publishes board fetches to `jobs_raw` (single partition, KRaft); consumer writes through the same store functions |
| Embeddings | `services/embeddings/provider.py` (`get_provider()`), `embed_jobs.py` | Local sentence-transformers `BAAI/bge-base-en-v1.5` (device `cpu` in Docker, `mps` on host); the `embedder` service embeds new or changed postings |
| DB and migrations | `services/db/postgres.py`, `migrate.py`, `snapshot.py` | Connection helper, numbered SQL migrations applied at backend start, immutable `eval_<version>` snapshot schemas |
| Resume pipeline | `services/resume/` (`parser.py`, `redact.py`, `extract.py`, `grounding.py`, `skill_gap.py`, `citations.py`, `seniority.py`, `store.py`) and `backend/app/services/resume_service.py` | PDF text, rules parser, redaction, delimited LLM extraction, grounding, skill gap, resume persistence |
| LLM layer | `services/llm/` (`client.py`, `routing.py`, `schemas.py`, `untrusted.py`, `store.py`) | One OpenAI-compatible client for Groq / Gemini / Ollama, task routing, PII guard, schema validation, cache and call log |
| Retrieval | `services/retrieval/` (`pipeline.py`, `diversity.py`, `hybrid.py`, `fulltext.py`, `resume_query.py`, `rerank.py`) and `backend/app/services/vector_search.py` | pgvector cosine search; the diversity cap is on by default, hybrid / seniority adjustment / rerank exist as opt-in experiments that lost |
| Backend API | `backend/app/main.py`, `middleware.py`, `routes/{search,resume,feedback,ops,evaluation}.py` | FastAPI; request-id middleware for `POST /api/resume/*` and `/api/search/*`; `/health` (DB ping, booleans) |
| Frontend | `frontend/app.py`, `components/`, `utils/api_client.py` | Streamlit tabs: Resume Intelligence, System Analytics, Label audit, Ops, Feedback review, Label review |
| Observability | `services/observability/` (`trace.py`, `ops.py`, `pricing.py`), `config/latency_budget.json`, `config/llm_pricing.json` | Request traces, stage latency percentiles, token and cost accounting (prices are `null`), budgets |
| Feedback | `services/feedback/store.py`, `backend/app/routes/feedback.py` | Thumbs up/down, redacted notes, review status |
| Evaluation | `services/evals/` (`personas.py`, `pooling.py`, `judge.py`, `metrics.py`, `audit.py`, `generation.py`, `build.py`, `store.py`), `backend/scripts/` (`run_eval.py`, `eval_gate.py`, `run_gen_eval.py`, `run_profile_eval.py`, `rubric_calibration.py`, `eval_holdout.py`, `check_drift.py`, ...), data in `backend/data/eval/v1/` | Synthetic personas, pooled candidates, LLM judge, human audit, metrics with bootstrap CIs, experiments, pre-merge gate |
| CI | `.github/workflows/ci.yml`, `requirements-ci.txt` | Python 3.11, pgvector service, migrations, `pytest`; no secrets, no model download, no LLM calls |
| Redis | `docker-compose.yml`, `services/redis/` | Container is started, but the backend does not use it (only a config default remains) |

## Request flow: `POST /api/resume/match`

Code: `backend/app/routes/resume.py`, `backend/app/services/resume_service.py`. Query parameters: `limit` (5), `min_similarity` (0.3), `include_skill_gap` (true), `use_cloud` (false).
`request_traces.stages` holds the six stage timings in ms; the stage names below are the keys.

1. **Middleware** creates a request id (`X-Request-ID`), and writes one `request_traces` row after the response; a trace-write failure never fails the request.
2. **`extract`**: PyMuPDF reads the first 3 pages. Corrupt, empty or text-less PDFs return HTTP 400.
3. **`parse`**: the rules parser finds sections, splits the contact block out (never embedded), extracts lexicon skills, education and experience years. Rules always win for contact, dates and lexicon skills.
4. **`profile`**: redaction, injection-line filter, delimited Ollama call (`resume_profile`, schema `ResumeExtractOut`), deterministic grounding against the original text, merge. If Ollama fails the rules document is used (`profile_source: rules`).
   The resume row is persisted (`resumes`, keyed by PDF hash; the PDF is not stored); a DB failure here yields `resume_id: null`, not an error.
5. **`embed`**: the deterministic contact-free text (`render_for_embedding`) is embedded with bge-base, so matching does not depend on LLM output.
6. **`search`**: `services/retrieval/pipeline.py` with the env-selected config (default dense, diversity cap 2, no reranking). The embedding model of the index is checked; mixed models raise.
7. **`skill_gap`**: the top 3 jobs go into one combined call (`skill_gap` task: Ollama; with `use_cloud=true` Gemini then Ollama). Prompt v1 by default (v2 cited prompt opt-in via `SKILL_GAP_PROMPT`);
   missing skills must appear in the job text and matching skills in the resume text. If the call fails or the JSON is invalid, a deterministic set comparison is returned.
8. **Response**: `profile`, `matches` (with `skill_gap` for the top 3), `total_matches`, `processing_time_ms`, `resume_id`, `trace_id` (`resume_traces`), `request_id`, `parse_stats` (counts only). `total` is stored in the trace as `total_ms`.

Stages for a free-text search (`POST /api/search/semantic`) are `embed` and `search`.

## Data model (migrations `001`-`007`)

| Table / view | Migration | One line |
|---|---|---|
| `ingestion_runs` | 001 | One row per board fetch: status, counts new/updated/unchanged/closed, duration, error |
| `raw_postings` | 001 | Raw source payload (JSONB) + hash, so postings can be re-normalized without re-fetching |
| `jobs` | 001 | Canonical normalized postings with freshness fields, `dup_group_id`, `content_hash`, normalization version, seniority and lexicon skills |
| `job_embeddings` | 001 | `(job_uid, model_id)` pgvector embedding with `dim` and `text_hash`; models never mix |
| `searchable_jobs` (view) | 001, 005 | Active postings that are the canonical member of their duplicate group |
| `resumes` | 002 | Parsed resume keyed by PDF sha256: extracted text, `document` JSONB, separate `contact` JSONB, parser version; PDF not stored |
| `resume_traces` | 002 | Per-upload stats, matches and stage timings (counts only, no resume text); cascade-deleted with the resume |
| `llm_cache` | 003 | Cached validated LLM responses (never for resume tasks) |
| `llm_calls` | 003, 006 | One row per provider attempt: task, provider, model, status, error kind, latency, tokens, cache hit, `request_id` (no prompt or response text) |
| `eval_queries` | 004 | Synthetic persona resumes of an eval set, with generator provider and model |
| `eval_labels` | 004 | Graded 0-3 labels per (query, job), `label_source` `llm` or `human`, labeler |
| `jobs.fts` + GIN index | 005 | Stored full-text vector used by the lexical leg (eval pooling and the rejected hybrid experiment) |
| `request_traces` | 006 | One row per traced request: endpoint, status, `total_ms`, `stages`, LLM call and token counts, estimated cost, `cloud_opt_in` |
| `match_feedback` | 007 | Thumbs up/down per (resume, job) with reason, redacted note, rank and similarity from the match trace, review status; cascade-deleted with the resume |
| `eval_v1` (schema) | `snapshot.py` | Frozen copy of `jobs`, `job_embeddings` and its own `searchable_jobs`; evaluation never touches the live schema |

## LLM task routing (`services/llm/routing.py`)

| Task | Default chain | Cloud chain (per-call opt-in only) | JSON | Resume data |
|---|---|---|---|---|
| `resume_profile` | ollama | none (Gemini failed the injection criterion in the profile eval round 2) | yes | yes |
| `skill_gap` | ollama | gemini, ollama | yes | yes |
| `eval_generate` | groq, gemini, ollama | n/a | no | no (eval-only) |
| `eval_judge` | gemini, groq | n/a | yes | no (eval-only) |
| `eval_skill_gap` | groq (set per run) | n/a | yes | no (eval-only, synthetic personas) |
| `eval_resume_profile` | gemini (set per run) | n/a | yes | no (eval-only, synthetic personas) |

Rules: resume tasks skip cloud providers (`pii_guard`) unless the call passes `allow_cloud_resume_data=True` (the "Use cloud model" checkbox) or `LLM_ALLOW_CLOUD_RESUME_DATA=true`, which stays `false`.
`eval_*` tasks raise `PermissionError` unless `LLM_EVAL_MODE=true`, which only the eval scripts set. Fallback to the next provider happens on 429, 5xx, timeout, missing key, empty response and invalid JSON.
Overrides: `LLM_ROUTE_<TASK>` and `LLM_ROUTE_<TASK>_CLOUD`. See [`guides/llm-providers.md`](guides/llm-providers.md).

## Where each guarantee is enforced

| Guarantee | Enforced in |
|---|---|
| No LLM on ingest | `services/ingestion/*` makes no LLM call (rules and lexicon only) |
| Redaction before any provider | `services/resume/redact.py`, applied in `extract.py` and `skill_gap.py` |
| Cloud only by explicit opt-in | `services/llm/routing.py` (`resolve_chain`), `use_cloud` parameter |
| Grounded output | `services/resume/grounding.py`, `citations.py` |
| Eval vs live corpus | `services/db/snapshot.py`, `schema='eval_v1'` parameter in search |
| Feedback is not eval data | no code path copies `match_feedback` into `eval_*` (see [`guides/feedback.md`](guides/feedback.md)) |
