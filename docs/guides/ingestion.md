# Multi-source Ingestion

## Sources

| Source | Endpoint | Notes |
|---|---|---|
| RemoteOK | `GET https://remoteok.com/api` | ~100 most recent remote jobs; element 0 is a legal notice; attribution required |
| Greenhouse | `GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | `content` is HTML-escaped HTML; has `language`, `first_published`, `updated_at`, sometimes a "Workplace Type" metadata field |
| Lever | `GET https://api.lever.co/v0/postings/{site}?mode=json&skip=&limit=` | `lists[]` are pre-split sections; `createdAt` in epoch ms; EU boards use `api.eu.lever.co` (`region: eu`) |
| Ashby | `GET https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true` | **403 without a real User-Agent**; structured salary in `compensation.summaryComponents`; skip `isListed: false` |

Board tokens can't be listed through these APIs, so `config/sources.yaml` is a curated seed list.
Validate it with `python -m services.ingestion.probe` (add `--normalize` to count postings that
survive filtering).

## Flow

1. **Fetch** (`services/ingestion/sources/*`): one adapter per source behind a shared HTTP client
   (identifying User-Agent, 60 s timeout, retry with backoff on 429/5xx, ≥1 s between requests to a host).
2. **Normalize** to `JobPosting` (`services/ingestion/models.py`): `job_uid = {source}:{board}:{id}`,
   plain-text description + original HTML, heading-based `sections`, locations, workplace type,
   compensation, posted/updated timestamps. `NORMALIZATION_VERSION` is stored on every row.
3. **Filter**: drop non-English postings (source language field + stopword heuristic) and
   descriptions under 200 characters.
4. **Enrich** deterministically (`enrich.py`, `skills.py`): seniority from title rules
   (Junior/Mid/Senior/Lead), skills from a curated alias lexicon (e.g. `k8s → Kubernetes`).
5. **Publish** to Kafka (`posting`, `board_complete`, `board_failed` messages), or write directly
   with `--direct`. Both paths call the same functions in `store.py`.
6. **Store**: raw payload in `raw_postings` (re-normalize without re-fetching), normalized row in `jobs`.
7. **Embed** (`services/embeddings/embed_jobs.py`): new or changed postings get a vector in
   `job_embeddings`, keyed by `(job_uid, model_id)`.

## Deduplication

- **Identity:** the same posting re-fetched updates its row (`job_uid`).
- **Near-duplicates:** within a normalized company name (`company_key`, so RemoteOK reposts of an
  ATS job are caught too), postings are grouped when the MinHash estimate of description-shingle
  Jaccard is ≥ 0.9 (location words removed), title token Jaccard is ≥ 0.5, and the inferred
  seniority is the same. The canonical posting prefers ATS sources, then the earliest seen.
- Only canonical postings are searchable (`searchable_jobs` view). Evaluation labels should be
  applied per `dup_group_id`.

Thresholds are starting points, not tuned values; check groups with:

```sql
SELECT dup_group_id, count(*), array_agg(DISTINCT title), array_agg(locations[1])
FROM jobs GROUP BY 1 HAVING count(*) > 1 ORDER BY 2 DESC LIMIT 20;
```

## Freshness

- `first_seen_at` is set once; `last_seen_at` is updated on every successful fetch.
- A posting missing from **2 consecutive successful** fetches of its board is closed
  (`is_active = false`, `closed_at` set). A failed fetch never closes anything.
- A closed posting that reappears is reopened.
- `ingestion_runs` records each board fetch: status, fetched/filtered/new/updated/unchanged/closed, error.

```sql
SELECT source, board, status, fetched, new, updated, unchanged, closed, started_at
FROM ingestion_runs ORDER BY started_at DESC LIMIT 20;
```

## Evaluation snapshots

```bash
python -m services.db.snapshot create v1 --cap-per-company 250 --seed 13
python -m services.db.snapshot list
```

Creates schema `eval_v1` with active postings (canonical ones sampled up to the per-company cap,
plus their duplicates), their embeddings, a `searchable_jobs` view and a manifest. Snapshots are
immutable — create `v2` instead of changing `v1`. The manifest is also written to
`backend/data/snapshots/`; the postings themselves stay out of git.

**Full-text column (migration 005).** `jobs.fts` is a generated, stored `tsvector` (title weight A, description weight B) with a
GIN index, used by the lexical leg of hybrid retrieval. New snapshots copy it and index it. `eval_v1` predates it, so it was added
once with `python -m services.retrieval.fulltext ensure eval_v1` (adds the derived column + GIN index and re-creates the
`searchable_jobs` view; no posting row, embedding or manifest value changes). Lexical top-100 over `eval_v1` measured on 10 queries:
mean 6.7 s on the fly (pooling query) -> 0.11 s with the stored column (an expression index alone gave 6.0 s: it speeds the match, not the ranking).

## Scheduled re-ingestion (Phase 5)

Today ingestion is a manual command (`python -m services.ingestion.pipeline --direct`; `--source` / `--board` limit it) followed by the embedder
(`services.embeddings.embed_jobs`, which in Docker runs as a polling `embedder` service). No scheduler existed. `scripts/reingest.sh` chains the steps
for a scheduler on the host (no new service, no Kafka, no LLM call): ingest `--direct` -> embed new/changed postings -> `backend/scripts/check_drift.py`.
Extra arguments go to the ingestion pipeline (`scripts/reingest.sh --source lever` is a limited run). It takes a lock so runs never overlap, appends to
`logs/reingest/<timestamp>.log` (git-ignored; no secrets or resume data) and exits non-zero on any failure. Postgres must be up; the script talks to
`localhost` (override with `REINGEST_POSTGRES_HOST`) and uses `~/.venvs/semantic-job-matcher/bin/python` (override with `PYTHON`).

Measured once (2026-12-19, `--source lever`, 8 boards, host MPS embedding, Postgres in Docker): ingestion 72 s (1,478 fetched, 1,477 kept), embedding 26 s
(167 postings, 9.6/s), drift check about 1 s. A full run is about 200-330 s of fetching (Phase 0 measurement) plus embedding of whatever is new (4.3 jobs/s on host MPS).
A posting is only closed after two consecutive successful fetches, so run it at least daily to keep the corpus fresh; daily is also enough for drift checks.

Example crontab (`crontab -e`; runs daily at 06:15; adjust the path):
```
15 6 * * * /Users/you/path/to/Semantic_Job_Matcher/scripts/reingest.sh >/dev/null 2>&1
```
Example launchd agent (`~/Library/LaunchAgents/com.semantic-job-matcher.reingest.plist`, load with `launchctl load <plist>`; unlike cron it runs a missed job after wake-up):
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.semantic-job-matcher.reingest</string>
  <key>ProgramArguments</key><array><string>/Users/you/path/to/Semantic_Job_Matcher/scripts/reingest.sh</string></array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>6</integer><key>Minute</key><integer>15</integer></dict>
  <key>StandardOutPath</key><string>/tmp/reingest.launchd.log</string>
  <key>StandardErrorPath</key><string>/tmp/reingest.launchd.log</string>
</dict></plist>
```
Neither is installed on this machine. Keep the repo outside iCloud-synced `~/Desktop` for unattended runs (evicted files make Python imports hang).
After each run read `backend/data/drift/latest.json` (or the end of the log): `new_snapshot_recommended` is the pre-registered rule from `docs/guides/evaluation.md`.
The drift report never creates a snapshot; cutting `eval_v2` also needs new labels and is a user decision.
