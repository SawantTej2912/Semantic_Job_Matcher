# LLM providers (`services/llm`)

All LLM calls go through `services.llm.complete(task, prompt=... | messages=..., schema=..., max_tokens, temperature)`.
It returns an `LLMResult` (`text`, `data`, `provider`, `model`, `cached`, `latency_ms`, token counts).

## Providers
One OpenAI-compatible chat-completions client (`requests`, no SDK) for:

| Provider | Endpoint | Key env | Model env (default) |
|---|---|---|---|
| `groq` | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` | `GROQ_MODEL` (`openai/gpt-oss-20b`) |
| `gemini` | `https://generativelanguage.googleapis.com/v1beta/openai` | `GEMINI_API_KEYS` (comma list, rotated on 429) or `GEMINI_API_KEY` | `GEMINI_MODEL` (`gemini-3.5-flash-lite`) |
| `ollama` | `OLLAMA_BASE_URL` (default `http://localhost:11434/v1`) | none | `OLLAMA_MODEL` (`llama3.1:8b`) |

Ollama runs natively on the Mac (no GPU in Docker for Mac); containers reach it at `http://host.docker.internal:11434/v1`.
Timeouts: 60 s cloud, 180 s Ollama (`GROQ_TIMEOUT`, `GEMINI_TIMEOUT`, `OLLAMA_TIMEOUT`).
Note: Ollama's default context is 4096 tokens; long resumes can be truncated by the server.

## Routing (`services/llm/routing.py`)
| Task | Default chain | JSON | Resume data |
|---|---|---|---|
| `resume_profile` | ollama | yes | yes |
| `skill_gap` | ollama | yes | yes |
| `eval_generate` | groq, gemini, ollama | no | no |
| `eval_judge` | gemini, groq | yes | no |
| `eval_skill_gap` | groq | yes | no (SYNTHETIC personas only; generation eval) |

Override a chain with `LLM_ROUTE_<TASK>` (comma list), e.g. `LLM_ROUTE_EVAL_GENERATE=groq,ollama`.
Fallback to the next provider happens on 429 (after trying every Gemini key), 5xx, timeout/connection error,
missing key, empty response, or invalid JSON / schema failure (the same provider is retried once on invalid JSON first).
If the whole chain fails: `LLMUnavailableError` (with per-provider reasons); if every attempt was a 429,
the subclass `RateLimitExhaustedError` (routes return HTTP 429).

## PII guard
Tasks with `contains_resume_data` skip cloud providers (logged as `skipped / pii_guard`) unless
`LLM_ALLOW_CLOUD_RESUME_DATA=true` (default false). Since roadmap 1.b, all resume-derived text is redacted
(`services/resume/redact.py`) before ANY provider call, local included, so enabling the flag would send redacted text
only. Whether to enable it is a decision for the user; resume tasks are still routed to Ollama only by default.
See [resume-pipeline.md](resume-pipeline.md).

## Cache and call log (migration `003_llm.sql`)
- `llm_cache`: key = sha256(provider, model, messages, params, schema name); only successful, validated responses.
  Disabled with `LLM_CACHE=off`. Resume tasks are never cached (the cache would outlive the resume delete endpoint).
- `llm_calls`: one row per attempt (task, provider, model, status ok/error/skipped, error_kind, latency, token counts,
  cache_hit). No prompt or response text is stored there.
- Cache/DB failures never break a call.

```sql
SELECT task, provider, status, error_kind, latency_ms, cache_hit FROM llm_calls ORDER BY id DESC LIMIT 20;
```

## Eval-only tasks
`eval_*` tasks (`eval_generate`, `eval_judge`, `eval_skill_gap`) bypass the resume-data guard because they only see
synthetic personas. They refuse to run unless `LLM_EVAL_MODE=true`, which the eval scripts set and the backend never
does, so product code cannot route real resume text through them.
