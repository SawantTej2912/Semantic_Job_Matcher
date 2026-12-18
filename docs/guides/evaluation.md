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

## Experiments (Phase 2)
Every retrieval change is a *system*: a function `resume_text, schema -> ranked job_uids (top 30)` registered in `SYSTEMS` in
`backend/scripts/run_eval.py` (`baseline`, `sections_max`, `sections_top2`, `sections_weighted`). To add one, write the function, add it to `SYSTEMS`, run it.

```bash
$PY backend/scripts/run_eval.py --eval-set v1 --system baseline
$PY backend/scripts/run_eval.py --eval-set v1 --system sections_max --judge-missing --compare baseline   # run in the background
```
- `--judge-missing` collects the system's top-10 (query, job) pairs that have no label and judges them with the normal judge (same rubric, judge != generator,
  resumable, response cache on). `GEMINI_MODEL` is set to `gemini-3.1-flash-lite` for the run (`--judge-model`), the model behind most v1 labels. Ollama is never a judge.
  If quota runs out it stops cleanly, scoring still happens, and `judged@10` / `judged@30` show how much of the system's output is labelled. Labels are stored in
  `eval_labels`; run `python -m services.evals.build export` afterwards to refresh `labels_llm.jsonl`.
- `--compare baseline` re-scores the baseline's stored rankings (`results/baseline.json` keeps `rankings`) under the *current* labels, so both systems see the same
  label set, then prints per metric: system mean, baseline mean, delta and a paired-bootstrap 95% CI of the delta (1,000 resamples, seed 13) over queries whose
  top-10 is fully judged for both. Written to `results/<system>_vs_baseline.json` together with per-seniority / per-family mean deltas (means only).
- Metrics: nDCG@10, Recall@10/30, MRR@10, `precision@10` (binary, grade >= 2; unjudged = non-relevant), judged@10, judged@30. Recall@30 counts unlabelled results as
  non-relevant and only the top-10 is judged on demand, so it is biased against systems that leave the pool; read it together with judged@30.
- The v1 labels stay fixed (the judge over-grades 3 vs the human audit, kappa 0.65); a stricter rubric belongs in a future label set, never mixed into v1.

### Experiment 1: section-wise resume embedding (`services/retrieval/resume_query.py`)
Each parsed section (heading + text, contact block excluded; sections over the model limit split into windows of <= 400 tokens with 50 overlap) is embedded
with `embed_query`. Candidates = union of the top-200 jobs per section vector (exact search); each vector's cosine to every candidate is then aggregated:
`sections_max` (max), `sections_top2` (mean of the two best, max if one), `sections_weighted` (weighted mean; experience 1.0, projects 0.8, skills 0.8, summary 0.6,
other 0.4, education 0.3; chunks of a section share its weight).

**Decision rule (written before the results were seen).** A variant wins only if (a) the 95% CI of its nDCG@10 delta excludes 0 on the paired query set and
(b) the Recall@30 and precision@10 deltas are not significantly worse (CI upper bound > 0). With three variants, the winner is the one with the largest nDCG@10
gain; since three comparisons are made, a marginal CI is treated with caution (no multiple-comparison correction is applied; a Bonferroni 98.3% interval is also
reported where it changes the verdict). If no variant wins, the baseline stays and the product path is not touched.

**Result (2026-12-18, v1 labels, 52-54 paired queries):** no variant won. nDCG@10 delta vs baseline: `sections_max` -0.038 [-0.073, -0.010], `sections_top2`
-0.003 [-0.027, +0.019], `sections_weighted` -0.041 [-0.069, -0.015]. The baseline stays; see `update.md` section 1 for the full table. Queries whose only allowed judge
(Groq, for Gemini-written personas) was out of quota are excluded from the paired sets.
