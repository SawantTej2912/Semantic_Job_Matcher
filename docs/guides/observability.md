# Observability, cost and reliability (Phase 4)

Everything here is stored in Postgres (no Phoenix / OpenTelemetry / Prometheus). **Numbers and names only**: request ids,
endpoint names, status codes, timings in ms, token counts, provider/model names, exception type names. Never resume text,
job text, prompts, responses, filenames or contact data.

## Request traces (`request_traces`, migration `006_request_traces.sql`)

`backend/app/middleware.py` (pure ASGI) wraps every `POST /api/resume/*` and `POST /api/search/*`: it creates a request id
(`services/observability/trace.py`, a contextvar), returns it in the `X-Request-ID` response header, and writes one row after the
response is sent. A trace-write failure is logged at WARNING (exception type only) and never affects the request.

| Column | Meaning |
|---|---|
| `request_id` (UUID, unique), `created_at` | id from the `X-Request-ID` header |
| `endpoint` | e.g. `POST /api/resume/match` (route template, no ids) |
| `status` / `http_status` / `error_kind` | `ok` or `error`; error kind is an exception type name, `rate_limit` (429), `client_error` (4xx) or `server_error` |
| `total_ms` | wall time of the request |
| `stages` (JSONB) | `{"extract","parse","profile","embed","search","skill_gap"}` in ms (the existing `timings_ms` of `resume_service` plus search and skill gap; free-text search has `embed` and `search`) |
| `llm_calls`, `prompt_tokens`, `completion_tokens` | LLM calls made for this request (cache hits count as calls, add no tokens; skipped providers are not calls) |
| `est_cost_usd` (NULL = unknown) | see Cost |
| `cloud_opt_in` | the upload ticked "Use cloud model" |

`llm_calls` gained a nullable `request_id` (indexed): `services/llm/store.log_call` stamps each call with the current request id, so a
trace can be joined to its LLM calls (`SELECT * FROM llm_calls WHERE request_id = '<X-Request-ID>'`). Outside a request (eval scripts) it stays NULL.
`resume_traces` (per-upload parsing stats, Phase 0.a) is unchanged.

## Cost (`config/llm_pricing.json`)

USD per 1M input / output tokens per provider and model (lookup: exact model, then `"*"`). Ollama is `0`. **Gemini and Groq prices are `null`
(not invented): fill them from the provider pricing page; the free tier is $0 actual.** `est_cost_usd` is computed only when every call
with tokens in the request has a price, otherwise it is NULL and the dashboard shows "n/a (no price set)"; token counts are always recorded.

## Ops summary and dashboard

`GET /api/ops/summary?days=7` returns, per endpoint and mode (local / cloud opt-in): request count, error rate, p50/p90 of `total_ms` and of each
stage, with the budget and an `over_budget` flag; per task and provider: calls, errors by `error_kind`, p50/p90 latency (cache hits excluded),
tokens, cache-hit rate, calls skipped by the PII guard (`pii_guard`) and other skips, est. cost; plus cost totals. The Streamlit app has an
**Ops** tab (window 1/7/30 days) showing these tables. Percentiles are Postgres `percentile_cont` (linear interpolation).

## Latency budget (`config/latency_budget.json`)

Per-stage budgets for `POST /api/resume/match` in local mode and cloud mode, **budget = ceil(measured p90 x 1.25)**. The ops summary and the
Ops tab flag a stage as "over" when the p90 in the selected window exceeds its budget. Measured and written by
`backend/scripts/measure_stage_latency.py` (synthetic resume, 1 warm-up discarded, then n requests per mode against the Docker backend; the numbers
and the method are recorded inside the JSON and in `update.md`). Re-measure after changing models or hardware.

**Measured 2026-12-19** (n = 5 per mode after 1 discarded warm-up request; synthetic resume with fake contact data, `limit=5`, skill gap on; Docker backend on a 16 GB M4 Mac, embedding on Docker CPU, Ollama `llama3.1:8b` on the host; cloud = `use_cloud=true`, skill gap on `gemini-3.1-flash-lite`, profile extraction still local):

| Stage | local p50 / p90 (ms) | local budget | cloud p50 / p90 (ms) | cloud budget |
|---|---|---|---|---|
| extract | 32 / 37 | 47 | 15 / 41 | 52 |
| parse | 5 / 6 | 8 | 3 / 4 | 5 |
| profile | 53,430 / 55,288 | 69,110 | 51,676 / 52,712 | 65,890 |
| embed | 782 / 936 | 1,170 | 778 / 794 | 993 |
| search | 335 / 634 | 793 | 279 / 456 | 570 |
| skill_gap | 54,424 / 59,586 | 74,483 | 1,931 / 2,172 | 2,715 |
| total | 109,120 / 114,783 | 143,479 | 54,506 / 55,973 | 69,967 |

Reading it: the local LLM dominates. Profile extraction (~53 s) is the same in both modes because it never goes to the cloud; cloud mode only shrinks the skill-gap stage (54 s -> 1.9 s), so the end-to-end p50 falls from 109 s to 55 s. These totals are higher than the Phase 3.5 single runs (44 s local / 21-26 s cloud) because this resume is longer and the run happened on a busier machine, so the profile stage is slower; p90 over n = 5 is close to the maximum, and the budgets are only as good as that sample.

## Health

`GET /health` (not traced): `{"status", "db", "llm_skill_gap_configured"}`, booleans only; HTTP 503 when the DB ping fails. The `backend` service in
`docker-compose.yml` uses it as its healthcheck (120 s start period for the model load). `GET /` stays as the plain liveness route used by the UI.

## Failure paths (tests: `tests/test_phase4_reliability.py`, `tests/test_observability.py`; mocked, no network)

| Failure | Behaviour |
|---|---|
| Ollama down | resume profile falls back to the rules parser (`profile_source: rules`); skill gap falls back to the deterministic set comparison |
| All Gemini keys 429 | `RateLimitExhaustedError` (HTTP 429 from the routes) when only rate limits were seen; otherwise the chain continues to the next provider |
| Gemini key invalid / expired (400, 401 or 403 whose error says `API_KEY_INVALID`, "API key not valid", "expired", ...) | counts as a key failure: rotate to the next key, then fall through the chain (`error_kind: invalid_key`). Any other 400 still fails fast. Before Phase 4 a 400 did not rotate |
| Schema-invalid LLM output | one retry, then the next provider, then the deterministic fallback |
| DB down while persisting the resume | the request succeeds with `resume_id: null` |
| Trace write failure | the request succeeds; WARNING with the exception type only |
| Corrupt, empty or text-less PDF | HTTP 400 with a short fixed message (was 500) |
| `eval_*` LLM task outside eval mode | `PermissionError` |

## CI and the eval gate

`.github/workflows/ci.yml` runs on push and pull requests: Python 3.11, a `pgvector/pgvector:pg15` service, `requirements-ci.txt` (no torch or
sentence-transformers: tests fake the embedding model), migrations, then `pytest`. No secrets are referenced and no LLM or network call is made.

`backend/scripts/eval_gate.py` is the **local** pre-merge retrieval gate (needs the `eval_v1` snapshot and the local embedding model, so it does
**not** run in GitHub Actions). Rule, baseline and usage: `docs/guides/evaluation.md`, "Pre-merge retrieval gate".
