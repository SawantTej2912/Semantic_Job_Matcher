# Evaluation harness (`services/evals`)

Retrieval quality is measured on a frozen snapshot (`eval_v1`: 7,275 searchable postings, 122 companies; see
`services/db/snapshot.py`) with a labelled query set. The live corpus (`public`) is never used for evaluation.
Numbers recorded in `update.md` come from `backend/data/eval/v1/results/*.json`.

## Query set: synthetic personas
- `services/evals/personas.py` builds a deterministic (seeded) plan: 18 role families present in the corpus
  (backend, frontend, full stack, ML, data eng, data science, infra/SRE, security, mobile, product, design,
  sales AE, solutions, customer success, marketing, recruiting, finance, ops) x seniority (Junior/Mid/Senior/Lead,
  roughly corpus-weighted) x varied skills, location and remote preference. Default 60 personas.
- Each persona's plain-text resume is written by `complete(task="eval_generate")` (Groq first). Names come from a fixed fake
  list, emails are `@example.com`. Personas are **not** derived from any posting (that would be circular).
- Stored in Postgres (`eval_queries`) and committed as `backend/data/eval/v1/queries.jsonl` (synthetic, no real data).
  Each row records the generator provider and model.

## Candidate pooling
For every query the pool is the union of
1. dense top-30: the baseline path itself (`parse_resume` -> `render_for_embedding` -> `embed_query` -> `search_similar_jobs(schema='eval_v1')`), and
2. lexical top-30: Postgres full-text (`ts_rank_cd`, title weight A, description weight B, OR-query of the persona's title words and parsed
   skills), computed on the fly over `eval_v1.searchable_jobs` (no changes to the snapshot).
The two legs overlap little, so pools are ~59 postings per query. Only canonical (searchable) postings exist in the snapshot's search view, so
labels are at dup-group level by construction.

## Judging (graded 0-3, LLM)
Task `eval_judge` (Gemini first, Groq fallback). **The judge must differ from the generator**: the generator's provider is removed from the
judge chain; if nothing else is available the query is skipped and reported, never self-judged. Rubric (also in the prompt):

| Grade | Meaning |
|---|---|
| 3 | strong fit: role family, seniority and core skills match; the candidate would plausibly apply |
| 2 | reasonable fit: same role family, minor seniority or skill gaps |
| 1 | weak: adjacent role family or large gaps |
| 0 | not relevant |

7 candidates per call (resume once, jobs delimited as data: title, company, seniority, locations, workplace type, first 1200 chars of the
description), shuffled deterministically so retrieval rank does not leak. The JSON answer `{grades:[{job_uid, grade, reason}]}` must contain exactly the
batch's job_uids (otherwise one re-ask, then the batch is skipped). Responses are cached. Judging is resumable (already-labelled pairs are skipped),
retries transient 503/429 with backoff and stops cleanly when quota runs out.

Labels live in `eval_labels` (`label_source` `llm` or `human`) and are exported to `backend/data/eval/v1/labels_llm.jsonl`.

## Human audit
`audit.audit_sample` deterministically picks ~20% of judged pairs, stratified by LLM grade (md5 order, interleaved across strata so stopping early still
gives a stratified prefix). The Streamlit tab **Label audit** shows one pair at a time (candidate summary and full resume, job title, company,
seniority, description excerpt), hides the LLM grade, and stores the user's 0-3 grade as `label_source='human', labeler='user'`.
API: `GET /api/evaluation/audit/next`, `POST /api/evaluation/audit/label`, `GET /api/evaluation/audit/agreement`.

```bash
POSTGRES_HOST=localhost ~/.venvs/semantic-job-matcher/bin/python backend/scripts/eval_agreement.py --eval-set v1
```
prints weighted Cohen's kappa (quadratic), exact and +-1 agreement and the confusion matrix, or "no human labels yet".

## Metrics (`services/evals/metrics.py`)
Per query, then mean over queries with a 95% percentile bootstrap CI (1,000 resamples over queries, fixed seed):
nDCG@10 (gain 2^g-1, ideal from all judged labels of the query), Recall@10 / Recall@30 (relevant = grade >= 2, denominator = judged relevant for that
query), MRR@10 (first grade >= 2), judged@10 (share of the top 10 that has a label; unjudged count as grade 0). Queries with no relevant judged
posting are excluded from recall/MRR/nDCG (count reported). `paired_bootstrap(a, b)` compares two systems on shared queries (mean difference, CI,
P(diff <= 0)); Phase 2 uses it.

Caveat: the dense top-30 is pooled, so the baseline's judged@10 is 1.0 by construction; a different system's top results that are unjudged score 0.
Judged@10 shows how much a new system leaves the labelled pool; label its new results before trusting it.

## How to run
```bash
set -a; . ./.env; set +a; export POSTGRES_HOST=localhost
PY=~/.venvs/semantic-job-matcher/bin/python
$PY -m services.db.migrate     # applies migrations/004_evalsets.sql
$PY -m services.evals.build generate --n 60      # resumable
$PY -m services.evals.build judge                # resumable; run in the background
$PY -m services.evals.build export               # queries.jsonl + labels_llm.jsonl
$PY -m services.evals.build import               # fresh clone: load the committed JSONL into Postgres
$PY backend/scripts/run_eval.py --eval-set v1 --system baseline   # writes results/baseline.json and prints the table
$PY -m pytest -q tests/test_evals.py
```
`backend/scripts/evaluate_retrieval.py` (title/synthetic smoke test) remains as a pipeline check only; it is not a quality baseline.
