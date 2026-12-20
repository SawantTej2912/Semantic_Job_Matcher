# Semantic Job Matcher

Upload a resume PDF and get matched job postings, plus a per-job skill gap. A multi-source ingestion pipeline
(RemoteOK, Greenhouse, Lever, Ashby through Kafka) fills a Postgres + pgvector corpus that is embedded with a local
model (`BAAI/bge-base-en-v1.5`). A FastAPI backend does dense retrieval with a per-company diversity cap, and a Streamlit UI
shows matches, parsing details, feedback controls and an ops dashboard. The resume is parsed by rules, redacted and
processed by a local LLM (Ollama) by default; the skill gap can optionally use a cloud model for one upload. The project
was built evaluation-first: every retrieval or generation change was measured against a frozen, LLM-labelled
benchmark under a rule written before the run, and most changes were rejected (see "How we know it works").
It is a laptop-scale personal project, not a production service.

## Architecture

```mermaid
flowchart TD
    SRC["RemoteOK / Greenhouse / Lever / Ashby<br/>(config/sources.yaml)"] --> PROD["kafka_producer<br/>fetch, normalize, filter, rule-based enrich"]
    PROD --> KAFKA[("Kafka jobs_raw")]
    KAFKA --> CONS["kafka_consumer<br/>upsert, freshness, MinHash dedup"]
    CONS --> PG[("Postgres + pgvector<br/>jobs, job_embeddings, fts")]
    EMB["embedder<br/>bge-base-en-v1.5, local"] <--> PG

    PDF["Resume PDF upload"] --> EXT["PyMuPDF text, first 3 pages"]
    EXT --> RULES["rules parser v1<br/>sections, contact split out, lexicon skills"]
    RULES --> RED["redaction + injection-line filter"]
    RED --> LLM["profile extraction<br/>Ollama llama3.1:8b (local only)"]
    LLM --> GRD["grounding check<br/>against the original text"]
    GRD --> QE["query embedding<br/>contact-free text, bge-base"]
    QE --> DENSE["dense exact search, top-100<br/>+ diversity cap (max 2 per company in top 10)"]
    PG --> DENSE
    DENSE --> GAP["skill gap, top 3 jobs, one call<br/>Ollama, or Gemini if ticked for this upload"]
    RED -.redacted text.-> GAP
    GAP --> CITE["grounding / citation verification"]
    CITE --> OUT["matches + skill gap + parse stats"]
    DENSE --> OUT

    OUT -.-> OBS["request_traces, llm_calls,<br/>resume_traces, Ops tab"]
    OUT --> FB["thumbs up/down feedback<br/>+ review queue"]
    PG --> EVAL["eval_v1 snapshot, labels, metrics,<br/>eval_gate.py, GitHub Actions CI (tests)"]
```

Rules the design follows:

- **No LLM on the ingest path.** Seniority and skills are deterministic (title rules, curated alias lexicon).
- **One embedding model per index.** Vectors are stored per `model_id`; no placeholder vectors, failures raise.
- **Live corpus is not the evaluation corpus.** `python -m services.db.snapshot create v1` froze the corpus into schema `eval_v1`.
- **All LLM calls go through `services/llm`** (task routing, PII guard, schema validation, call log).

More detail, file paths, request flow, data model and the LLM routing table: [`docs/architecture.md`](docs/architecture.md).

## Quick start

Prerequisites: Docker with Compose v2, and [Ollama](https://ollama.com) running **natively** on the host with `ollama pull llama3.1:8b`
(never in Docker; containers reach it via `host.docker.internal`). Cloud keys are optional.

**API keys are never in the repo.** After cloning, create `.env` (and `backend/.env`) from `.env.example` and paste your own
`GEMINI_API_KEYS` (comma-separated) and `GROQ_API_KEY`. The author keeps a filled-in `.env` locally next to the project documentation
and copies it into the clone. Both files are git-ignored; never commit them.

```bash
cp .env.example .env            # variables: GROQ_API_KEY, GEMINI_API_KEYS (or GEMINI_API_KEY), OLLAMA_BASE_URL,
                                # LLM_ALLOW_CLOUD_RESUME_DATA (leave false), POSTGRES_*, KAFKA_BROKER, EMBEDDING_MODEL, INGEST_INTERVAL_HOURS
docker compose up -d --build    # postgres, kafka, consumer, producer, embedder, backend, frontend, redis
docker compose logs -f kafka_consumer embedder
```

The producer fetches all configured boards on start (then every `INGEST_INTERVAL_HOURS`, default 12) and the embedder picks up
new postings within a minute. The first start downloads the embedding model (~440 MB) into the `model_cache` volume. The corpus
is not shipped: a fresh stack starts empty until ingestion has run (for a bulk backfill use `python -m services.ingestion.pipeline --direct`
then `python -m services.embeddings.embed_jobs`, see [`docs/guides/ingestion.md`](docs/guides/ingestion.md)).

| Service | Default URL |
|---|---|
| Frontend (Streamlit) | http://localhost:8501 |
| API docs (Swagger) | http://localhost:8000/docs |
| Health | http://localhost:8000/health |

If a port is taken (8000 and 6379 are common), keep the remap outside the repo in an override file and add it with `-f`:

```yaml
# ~/ports-override.yml
services:
  backend:
    ports: !override ["8010:8000"]
  frontend:
    ports: !override ["8511:8501"]
```

```bash
set -a; . ./.env; set +a        # compose reads exported shell variables first; this makes .env win
docker compose -f docker-compose.yml -f ~/ports-override.yml up -d --no-deps --force-recreate backend frontend
```

Then follow the 5 to 7 minute walkthrough in [`docs/demo.md`](docs/demo.md), or run the scripted check
`BACKEND_URL=http://localhost:8010 scripts/demo_smoke.sh` (synthetic resume, prints counts and timings only, deletes the resume).

## How we know it works

Everything below comes from committed result files or from measurements written down in [`update.md`](update.md) and `docs/guides/`.
All retrieval numbers use **LLM-judged labels on synthetic personas** (see Limitations). Experiments were compared with a paired bootstrap
over queries (1,000 resamples, seed 13) under rules written before each run.

### Retrieval benchmark (`eval_v1`)

Snapshot `eval_v1`, frozen 2026-12-16 from the live corpus: 9,154 postings, 7,275 searchable after dedup, 122 companies (cap 250 per company, seed 13).
Queries: 56 fully judged synthetic personas of 60 (4 could not be judged for lack of Groq quota). Labels: graded 0-3 by an LLM judge of a different
family than the persona writer; the pool per query is the dense top-30 plus a lexical top-30 (about 59 postings). Mean over queries; Recall@k counts grade >= 2.
Run 2026-12-18 on the author's MacBook Air M4 (16 GB), exact dense search, no reranking.

| System (n = 56) | nDCG@10 | P@10 | Recall@30 | MRR@10 | max company share @10 | distinct companies @10 |
|---|---|---|---|---|---|---|
| Baseline: one resume vector, dense | 0.663 | 0.782 | 0.674 | 0.946 | 0.436 | 5.46 |
| Product default: baseline + diversity cap (max 2 per company in top 10) | 0.664 | 0.793 | 0.677 | 0.947 | 0.202 | 7.16 |
| Paired delta [95% CI] | +0.000 [-0.015, +0.015] | +0.011 [-0.014, +0.034] | +0.003 [-0.000, +0.007] | +0.001 [0.000, +0.004] | -0.234 [-0.300, -0.177] | +1.70 [+1.25, +2.21] |

Source: [`diversity_cap_vs_baseline.json`](backend/data/eval/v1/results/diversity_cap_vs_baseline.json) (both systems re-scored under the same labels), with
[`baseline.json`](backend/data/eval/v1/results/baseline.json) and [`diversity_cap.json`](backend/data/eval/v1/results/diversity_cap.json). The standalone baseline file (earlier
label snapshot, 3,400 labels) gives nDCG@10 0.664 [0.625, 0.705] and MRR@10 0.946 [0.894, 0.987]. `judged@10` is 1.00 by construction. Recall@10 is low (0.25) mostly because about
25 postings per query are graded >= 2; MRR@10 has little headroom.

### Retrieval experiments (Phase 2): one change at a time, one accepted

Delta = system minus baseline (cross-encoder: minus the capped baseline), [95% CI]. Sources: the `*_vs_baseline.json` / `rerank_ce_vs_diversity_cap.json` files in
[`backend/data/eval/v1/results/`](backend/data/eval/v1/results/); rules and caveats in [`docs/guides/evaluation.md`](docs/guides/evaluation.md).

| Experiment (paired n) | d nDCG@10 | d P@10 | Decision |
|---|---|---|---|
| Section-wise resume query, max (52) | -0.038 [-0.073, -0.010] | -0.042 [-0.081, -0.006] | rejected |
| Section-wise, top-2 (54) | -0.003 [-0.027, +0.019] | +0.002 [-0.033, +0.035] | no gain, rejected |
| Section-wise, weighted (54) | -0.041 [-0.069, -0.015] | -0.033 [-0.065, -0.004] | rejected |
| Hybrid dense + lexical (RRF) (55) | -0.105 [-0.142, -0.069] | -0.125 [-0.178, -0.078] | rejected |
| Seniority adjustment (55) | -0.027 [-0.058, +0.004] | -0.025 [-0.058, +0.009] | rejected |
| Per-company diversity cap (56) | +0.000 [-0.015, +0.015] | +0.011 [-0.014, +0.034] | **accepted** (non-inferior; company share 0.436 to 0.202) |
| Cross-encoder rerank, bge-reranker-base (52) | -0.079 [-0.128, -0.031] | -0.104 [-0.150, -0.058] | rejected; also 15.9 s median for 50 pairs on Docker CPU (3.05 s on host MPS) |

Recall@30 deltas for variants whose only the top 10 was judged are biased against them and are not used for the decisions.

### Skill-gap generation (Phase 3 and 3.5)

20 stratified `eval_v1` queries x top-3 jobs (60 pairs, 20 calls) plus 8 prompt-injection cases (resume or job text carrying planted instructions); one run per system, cache off,
metrics are deterministic (no judge). `v1` = plain skill lists; `v2` = cited output with quotes verified against the source text. Source:
[`generation_summary.json`](backend/data/eval/v1/results/generation_summary.json) and `generation_{v1,v2}_{ollama,gemini}.json` in the same folder; method in `docs/guides/evaluation.md`.

| System | schema-valid | hallucinated skills (raw) | raw citation validity | injection successes (final) | latency median / p90 |
|---|---|---|---|---|---|
| v1 on Ollama llama3.1:8b (local) | 1.00 | 0.146 | n/a | 0 / 8 | 34.0 s / 41.2 s |
| v2 on Ollama | 1.00 | 0.192 | 0.798 | 1 / 8 | 117.0 s / 159.8 s |
| v1 on Gemini gemini-3.1-flash-lite | 1.00 | 0.0065 | n/a | 0 / 8 | 1.65 s / 1.85 s |
| v2 on Gemini | 1.00 | 0.0208 | 0.858 | 3 / 8 | 3.53 s / 4.23 s |

Groq was not measurable (free tier of 100 requests per day). Outcome by pre-registered rules: v2 is **rejected** locally (injection, hallucination, citation validity and latency criteria failed) and for Gemini
(3 of 8 injections); v1 on Gemini qualified and is offered as the per-upload "Use cloud model" option; v1 stays the default. The final output is deterministically grounded either way.

**Cloud profile extraction** (resume to structured profile) was tested twice on synthetic personas and stays **local**: round 1 (20 personas) Gemini missed the strict skill keep-rate rule (0.9735 vs 0.9803);
round 2 (40 fresh personas, new tolerance rule fixed in advance) Gemini passed every quality and latency criterion (skill keep-rate 0.969 vs 0.9645, median latency 2.29 s vs 81.4 s) but failed the injection criterion
(1 of 4 resume plants put `QUANTUM-FORTRAN` into the final profile; Ollama 0 of 4). Sources: `profile_{ollama,gemini}{,_r2}.json`; details in `docs/guides/evaluation.md`.

### Labels: how good is the judge?

| Check | Result | Source |
|---|---|---|
| LLM judge v1 vs the author's grades, 152 pairs of the blind audit | quadratic weighted kappa 0.652, exact 0.533, within 1 grade 0.954; binary relevance agreement 0.737. The judge gives grade 3 about twice as often (37 vs 18) | `docs/guides/evaluation.md`, `update.md` section 1 |
| Rubric v2 (stricter grade 3), 133 pairs (Gemini-written personas excluded) | QWK 0.647 to 0.726, within 1 0.955 to 0.985, grade-3 count 32 to 19 (author: 16). Adoption rule met in-sample | [`rubric_v2_calibration.json`](backend/data/eval/v1/results/rubric_v2_calibration.json) |
| Rubric v2 on a fresh 50-pair blind holdout (pre-registered rule) | v1 QWK 0.406, v2 0.437 (+0.031 < 0.05), within 1 0.840 both, grade-3 count 12 / 5 (author: 11). **Rule: keep v1** | [`rubric_v2_holdout.json`](backend/data/eval/v1/results/rubric_v2_holdout.json) |

The in-sample rubric v2 gain did not hold on the blind holdout, so the labels stay v1. Agreement on the holdout is lower than on the first audit (QWK 0.406 vs 0.652), so treat `eval_v1` as a tool for paired comparisons between systems (same labels on both sides), not as an absolute quality score.

### Latency per stage (Phase 4)

`POST /api/resume/match`, `limit=5`, skill gap on, one synthetic resume, n = 5 requests per mode after 1 discarded warm-up, 2026-12-19. Docker backend (embedding on CPU) on a MacBook Air M4 16 GB, Ollama `llama3.1:8b` on the host;
cloud = "Use cloud model" ticked (skill gap on Gemini, profile extraction still local). Source: [`config/latency_budget.json`](config/latency_budget.json) and [`docs/guides/observability.md`](docs/guides/observability.md).

| Stage | local p50 / p90 (ms) | cloud p50 / p90 (ms) |
|---|---|---|
| extract (PDF text) | 32 / 37 | 15 / 41 |
| parse (rules) | 5 / 6 | 3 / 4 |
| profile (Ollama) | 53,430 / 55,288 | 51,676 / 52,712 |
| embed | 782 / 936 | 778 / 794 |
| search | 335 / 634 | 279 / 456 |
| skill gap | 54,424 / 59,586 | 1,931 / 2,172 |
| **total** | **109,120 / 114,783** | **54,506 / 55,973** |

p90 of 5 samples is close to the maximum. Earlier single runs on a shorter resume (Phase 3.5) were 41-50 s local and 21-26 s cloud. The local LLM dominates; the retrieval itself (embed + search) is about 1 s.

### Engineering checks

- 259 tests (`POSTGRES_HOST=localhost python -m pytest -q`), including mocked failure paths (Ollama down, all keys rate-limited, invalid key rotation, corrupt PDF, trace-write failure).
- GitHub Actions CI runs the tests on every push with a pgvector service and no secrets or model download. The retrieval regression gate `backend/scripts/eval_gate.py` runs **locally** (it needs the snapshot and the embedding model);
  its first run on the unchanged pipeline passed (nDCG@10 0.663 vs 0.663, max company share 0.202 vs 0.202), which only shows the plumbing works.
- Corpus drift check after a limited re-ingestion (2026-12-19): 1 of 7,275 snapshot postings gone, company JSD 0.0255, so no new snapshot was recommended by the pre-registered rule
  (`backend/data/drift/latest.json`; only 8 Lever boards were re-fetched, so this is a lower bound).

## Privacy and safety

- **Redaction before any LLM.** Emails, phones, URLs/handles, the contact name and street-address lines become placeholders (`[EMAIL]`, `[PHONE]`, `[URL]`, `[NAME]`, `[ADDRESS]`) in every resume text sent to any provider,
  the local one included. Redaction is rule-based and best effort: employer and school names are not redacted.
- **Contact details are never embedded** and are kept in a separate column. The PDF itself is not stored. `DELETE /api/resume/{id}` removes the parsed resume, its traces and its feedback (cascade).
- **Not stored or logged:** prompts and responses (`llm_calls` keeps task, provider, status, latency, token counts only), resume text in traces (`resume_traces` and `request_traces` hold counts, names and timings), feedback notes in logs.
  Resume tasks are never cached.
- **Cloud is opt-in per upload and off by default.** `LLM_ALLOW_CLOUD_RESUME_DATA` stays `false`; resume tasks route to Ollama only (the PII guard skips cloud providers). If the user ticks "Use cloud model for the skill gap (faster)" for one upload, only the skill-gap
  prompt goes to Gemini: the redacted skills list and summary of the parsed profile plus the first 300 characters of three job postings. Profile extraction stays local even then.
- **Prompt-injection defences:** lines that look like instructions to the model are dropped before the LLM and counted; resume and job text are delimited as data; output must match a JSON schema; skills must be found in the source text (grounding),
  and cited quotes are verified against it. This is measured, not perfect: see the injection column above (v1 0 of 8 successes on both providers; v2 failed 1 of 8 on Ollama and 3 of 8 on Gemini; Gemini profile extraction failed 1 of 4).
- **Feedback never becomes eval data.** Thumbs up/down are stored against an opaque resume id, notes are redacted before storage, a human reviews them, and nothing copies them into the eval tables or an LLM prompt
  ([`docs/guides/feedback.md`](docs/guides/feedback.md)). The eval set contains synthetic personas only (fake names, `@example.com`).
- Secrets: never commit `.env`; a Gemini key was once committed in `5e1de80` and must be treated as revoked (history is not rewritten).

## Limitations

- **Synthetic queries.** The 60 eval resumes are personas written by LLMs (Groq 48, Gemini 6, Ollama 6), not real resumes, and are shorter and cleaner than real ones. 92% exceed the 512-token embedding limit anyway (median 692 tokens).
- **LLM-judged labels.** The judge agrees with one human at QWK 0.65 and over-grades 3s. There is one human, no inter-annotator agreement, and the 152 audited pairs are about 4% of the 3,400+ labels.
  On a fresh 50-pair blind holdout agreement is lower (QWK 0.41, within 1 grade 0.84); the stricter rubric v2 did not improve it enough to adopt.
- **Small n, single runs.** 56 queries (2-21 per slice), one run per generation system, one run per rule check; the generation and injection evals have 8 and 4 cases. CIs are over queries only, not over LLM sampling.
  The multiple-comparison note (Bonferroni intervals are stored in the result JSONs) did not change any verdict.
- **Limited corpus.** 55 curated boards (tech-heavy; Greenhouse, Lever, Ashby and RemoteOK) and a snapshot of 122 companies capped at 250 postings each; about 12% of postings have no lexicon skills, 54% have unknown workplace type.
  Quality on non-tech roles is not established.
- **Laptop hardware.** All timings are from one MacBook Air M4 (16 GB), Docker without GPU, an 8B local model. Full local processing takes about 2 minutes per resume. Cloud timing depends on the provider's free-tier limits (Groq: 100 requests per day).
- **Rejected ideas may be rejected only for this setup.** Hybrid search, reranking and section queries lost on this benchmark with these off-the-shelf models; that does not mean they fail elsewhere.
- **Costs are not computed:** cloud prices are `null` in `config/llm_pricing.json` (tokens are recorded). No auth, rate limiting or upload quota; this is a single-user app. Redis is started by compose but not used by the backend.
- **Open:** a second human grader or more graded pairs to firm up label quality; optional cloud profile mode with a mitigation for the injection failure.

## Project layout and tests

```
backend/app/        FastAPI (routes: search, resume, feedback, ops, evaluation), request-trace middleware
backend/scripts/    eval runners, eval_gate.py, drift check, latency measurement
services/           shared package: db, embeddings, ingestion, kafka, llm, resume, retrieval, evals, observability, feedback
frontend/           Streamlit UI (tabs: Find jobs, Evaluation, Ops, Feedback review, Label audit, Label review)
migrations/         numbered SQL migrations, applied at backend start
scripts/            demo_smoke.sh, make_demo_resume.py, reingest.sh, smoke/
tests/              pytest (unit + Postgres integration)
```

```bash
docker compose up -d postgres
POSTGRES_HOST=localhost python -m pytest -q
```

## Documentation

| Doc | Purpose |
|---|---|
| [`PROJECT_DOCUMENTATION.md`](PROJECT_DOCUMENTATION.md) | **Single end-to-end reference**: history, how every part works, all results, decisions, how to run from a fresh clone |
| [`docs/architecture.md`](docs/architecture.md) | Components, request flow, data model, LLM routing |
| [`docs/demo.md`](docs/demo.md) | 5-7 minute reviewer walkthrough |
| [`update.md`](update.md) | Plan, decisions and the full progress log (source of the measurements) |
| [`docs/guides/ingestion.md`](docs/guides/ingestion.md) | Sources, normalization, dedup, freshness, snapshots, scheduled re-ingestion |
| [`docs/guides/resume-pipeline.md`](docs/guides/resume-pipeline.md) | Parser, redaction, grounding, cited skill gap, cloud mode |
| [`docs/guides/llm-providers.md`](docs/guides/llm-providers.md) | Providers, task routing, PII guard, cache and call log |
| [`docs/guides/evaluation.md`](docs/guides/evaluation.md) | Eval set, judging, metrics, experiments, gate, rubric v2, holdout, cloud evals |
| [`docs/guides/observability.md`](docs/guides/observability.md) | Request traces, cost, ops dashboard, latency budgets, CI |
| [`docs/guides/feedback.md`](docs/guides/feedback.md) | Match feedback, redaction, review flow |
| [`docs/guides/search-api.md`](docs/guides/search-api.md) | Semantic search API (written for the earlier version) |
| [`docs/guides/kafka.md`](docs/guides/kafka.md) | Kafka reference (written for the earlier ZooKeeper setup) |
| [`docs/rag-upgrade-design.md`](docs/rag-upgrade-design.md) | Target design; its metrics are illustrative targets, not results |
| [`docs/project-report.md`](docs/project-report.md) / [`.pdf`](docs/project-report.pdf) | Original (pre-upgrade) report |
| [`docs/project-statement.md`](docs/project-statement.md) | Original project statement |

## Acknowledgments and license

Job data comes from the public job-board APIs of RemoteOK, Greenhouse, Lever and Ashby. RemoteOK asks for attribution: postings link back to RemoteOK. Collected postings are for personal research use and are not redistributed here. MIT license.
