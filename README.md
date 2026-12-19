# Semantic Job Matcher

Real-time job recommendation and resume intelligence: a multi-source job ingestion pipeline
(Kafka), a Postgres + pgvector corpus embedded with a local model, a FastAPI backend for
semantic search and resume matching, and a Streamlit UI.

> **Status:** Phase 0 (foundation) of an evaluation-first upgrade. See [`update.md`](update.md)
> for the plan and progress log. No quality numbers are claimed yet: retrieval metrics will
> be reported only once measured on the Phase 1 labeled benchmark.

## Architecture

```
 config/sources.yaml
        │
        ▼
 kafka_producer ── fetch boards: RemoteOK · Greenhouse · Lever · Ashby
   (every 12h)     normalize → filter (English, min length) → deterministic enrich
        │          (seniority from title rules, skills from curated lexicon)
        ▼
 Kafka topic jobs_raw (KRaft, single partition)
        │
        ▼
 kafka_consumer ── upsert jobs + raw payloads, freshness (first/last seen, closed),
        │          near-duplicate groups (MinHash within company, across sources)
        ▼
 PostgreSQL + pgvector  ◄── embedder: local bge-base-en-v1.5 vectors for new/changed jobs
        │
        ▼
 FastAPI backend ── /api/search (semantic search), /api/resume (match + skill gap via Gemini)
        │
        ▼
 Streamlit frontend
```

Key design rules:

- **No LLM calls on the ingest path.** Enrichment is deterministic; the LLM is used only for
  resume profile extraction and skill-gap analysis.
- **One embedding model per index.** Every vector is stored with its `model_id`; search joins on
  the active model, so vectors from different models are never compared. Failures raise errors —
  there are no placeholder/random vectors.
- **Live corpus ≠ evaluation corpus.** `python -m services.db.snapshot create v1` freezes the
  corpus into schema `eval_v1`; evaluation always runs against a snapshot.

## Quick start

Prerequisites: Docker with Compose v2. A Gemini API key is optional (only resume profile
extraction and skill-gap analysis use it).

```bash
cp .env.example .env          # add GEMINI_API_KEYS if you want LLM features
docker compose up -d --build  # postgres, kafka, consumer, producer, embedder, backend, frontend
docker compose logs -f kafka_consumer embedder
```

The producer fetches all configured boards on start-up, then every `INGEST_INTERVAL_HOURS`
(default 12). The embedder picks up new postings within a minute. The first start downloads the
embedding model (~440 MB) into the `model_cache` volume.

| Service | URL |
|---|---|
| Frontend | http://localhost:8501 |
| API docs (Swagger) | http://localhost:8000/docs |
| Health check | http://localhost:8000/ |

### Running ingestion without Kafka

For a bulk backfill or debugging, the same pipeline can write straight to Postgres from the host
(`POSTGRES_HOST=localhost`):

```bash
python -m services.ingestion.probe                     # validate the seed list (no DB writes)
python -m services.ingestion.pipeline --direct         # all boards
python -m services.ingestion.pipeline --direct --source lever --board palantir
python -m services.embeddings.embed_jobs               # embed pending jobs (EMBEDDING_DEVICE=mps on Apple Silicon)
```

See [`docs/guides/ingestion.md`](docs/guides/ingestion.md) for sources, normalization, dedup and
freshness details.

## API

| Method & path | Purpose |
|---|---|
| `GET /` | Health check |
| `POST /api/search/semantic` | Natural-language job search. Body: `query`, `limit`, `min_similarity`, optional `seniority`, `skills`, `workplace_type` |
| `POST /api/search/similar` | Jobs similar to `job_id` (excludes its duplicate group) |
| `GET /api/search/job/{job_id}` | Full posting (`job_id` = `{source}:{board}:{id}`) |
| `GET /api/search/stats` | Corpus size, embedding coverage, source/seniority distribution |
| `POST /api/resume/match` | Upload a PDF resume → profile, matched jobs, skill gap for the top 3 |
| `POST /api/resume/analyze` | Profile extraction only |
| `POST /api/resume/skill-gap/{job_id}` | Skill gap for one job |
| `GET /api/evaluation/latest` | Latest offline retrieval evaluation output |

Example:

```bash
curl -s localhost:8000/api/search/semantic -H 'Content-Type: application/json' \
  -d '{"query": "backend engineer, Python and Kafka, remote", "limit": 5, "workplace_type": "remote"}'
```

## Project structure

```
backend/            FastAPI app (routes, services), evaluation script
config/sources.yaml Job-board seed list (tokens per source)
docs/               Design doc, original report/statement, guides
frontend/           Streamlit UI
migrations/         Numbered SQL migrations (applied automatically on start-up)
scripts/smoke/      Manual HTTP smoke scripts against a running backend
services/
  db/               Connection helper, migration runner, eval snapshots
  embeddings/       Local embedding provider + embedding worker
  ingestion/        Source adapters, normalization, enrichment, dedup, store, pipeline
  kafka/            Producer, consumer, Gemini provider (resume LLM calls)
tests/              pytest (unit + Postgres integration)
update.md           Plan, decisions, progress log
```

## Configuration

| Variable | Default | Used by |
|---|---|---|
| `GEMINI_API_KEYS` / `GEMINI_API_KEY` | — | backend (resume profile, skill gap) |
| `EMBEDDING_MODEL` | `BAAI/bge-base-en-v1.5` | backend, embedder |
| `EMBEDDING_DEVICE` | `mps` if available, else `cpu` (Docker: `cpu`) | backend, embedder |
| `INGEST_INTERVAL_HOURS` | `12` (`0` = run once) | producer |
| `POSTGRES_HOST` / `_DB` / `_USER` / `_PASSWORD` | `localhost` / `jobs` / `user` / `pass` | all |
| `KAFKA_BROKER` | `kafka:9092` in Docker, `localhost:29092` from the host | producer, consumer |

Never commit `.env` or paste keys into docs.

## Testing

```bash
pip install -r services/kafka/requirements.txt pytest
pytest                                    # unit tests; Postgres tests are skipped if no DB
docker compose up -d postgres && POSTGRES_HOST=localhost pytest   # include integration tests
```

## Documentation

| Doc | Purpose |
|-----|---------|
| [`update.md`](update.md) | Current upgrade plan, decisions, and progress log |
| [`docs/guides/ingestion.md`](docs/guides/ingestion.md) | Multi-source ingestion, dedup, freshness, snapshots, scheduled re-ingestion |
| [`docs/guides/kafka.md`](docs/guides/kafka.md) | Kafka reference & troubleshooting (written for the earlier ZooKeeper setup) |
| [`docs/guides/search-api.md`](docs/guides/search-api.md) | Semantic search API (written for the earlier version) |
| [`docs/guides/evaluation.md`](docs/guides/evaluation.md) | Running the retrieval evaluation, the pre-merge gate, label review queue, rubric v2, corpus drift |
| [`docs/guides/observability.md`](docs/guides/observability.md) | Request traces, cost, ops dashboard, latency budgets, CI |
| [`docs/guides/feedback.md`](docs/guides/feedback.md) | Match feedback, redaction, review flow, why feedback never enters eval data |
| [`docs/rag-upgrade-design.md`](docs/rag-upgrade-design.md) | Target RAG architecture (its metrics are hypothetical) |
| [`docs/project-report.md`](docs/project-report.md) / [`.pdf`](docs/project-report.pdf) | Original project report |
| [`docs/project-statement.md`](docs/project-statement.md) | Original project statement |

## Acknowledgments

Job data comes from the public job-board APIs of RemoteOK, Greenhouse, Lever and Ashby.
RemoteOK asks for attribution: postings link back to RemoteOK as their source. The collected
postings are for personal research use and are not redistributed in this repository.

## License

MIT
