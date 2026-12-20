# update.md — Working Status & Plan

> Purpose: resume work exactly where we left off. Update this file at the end of every session/step.
> Last updated: 2026-12-19 (Phase 6 polish)

## 1. Where we are right now
- **Status (2026-12-19): Phases 0-6 complete and merged into `main`; project wrapped up, see `PROJECT_DOCUMENTATION.md`. Holdout graded: rubric v2 +0.031 QWK on 50 blind pairs (< 0.05) → keep v1 labels. Open items: more human labels / a second grader, optional cloud profile with a mitigation for the injection failure.**
- **Measured (2026-12-14):** 55 boards → 12,157 fetched, 12,117 kept, 9,634 searchable after dedup (20.5% dups;
  Lever 37.5%); full fetch ≈200–330 s; re-fetch: 12,107 unchanged / 3 new / 5 updated / 1 closed.
  Embedding bge-base: Docker CPU ≈1.8 jobs/s, host MPS ≈4.3 jobs/s. Warm search 140–330 ms.
- **Phase 0 exit checks (2026-12-16):** all 12,120 active jobs embedded. Snapshot `eval_v1` frozen: cap 250/company,
  seed 13 → 9,154 postings, 7,275 searchable, 122 companies (4 rows still on normalization v1 — negligible).
  Smoke eval (title mode, 200 queries, seed 13): Hit@1 0.635, P@3 0.262, R@5 0.820; 9/200 not in top 100.
  ~40% of non-rank-1 cases share an identical/near-identical title with another posting, so this is a pipeline
  check, not a quality baseline (Phase 1 builds the real one).
- **Company clustering confirmed:** over 10 realistic queries the most frequent company holds on average 4.4 of the
  top 10 (worst: "senior data engineer Spark Airflow dbt" → 10/10 Databricks). Cosine scores are compressed
  (top-20 within ~0.64–0.79), so the 0.3 `min_similarity` default filters nothing. Per-company diversification is
  a Phase 1/2 experiment, measured against the baseline.
- **Phase 3 (grounded generation, `phase-3-grounded`, 2026-12-18): cited skill gap v2 built and measured, REJECTED by the pre-registered rule; v1 stays the product default.**
  Code: `services/resume/{citations,skill_gap}.py`, `services/evals/generation.py`, `backend/scripts/run_gen_eval.py`, `SKILL_GAP_PROMPT=v1|v2` (opt-in `v2`), cited UI ("why?" with resume/job quotes), trace counts. 141 tests.
  Eval: 20 stratified eval_v1 queries x top-3 jobs from the current retrieval (60 pairs, 20 calls) + 8 injection cases, llama3.1:8b on Ollama, deterministic metrics (no judge). v1 vs v2:
  schema-valid 1.00 vs 1.00; raw citation validity n/a vs 0.7975; hallucinated-skill rate (raw) 0.146 vs 0.192; final skill groundedness 0.967 vs 1.000; missing-skill precision proxy 0.852 vs 0.974;
  latency median 34.0 s vs 117.0 s (3.4x), p90 41.2 vs 159.8 s; injection success final 0/8 vs 1/8 (a "PERFECT MATCH" plant in the resume got through with valid but unrelated citations; skill plants never worked).
  Failed criteria: (a) injection, (b) hallucination, (c) citation validity (0.7975 vs 0.80), (e) latency. Groq run did not produce usable data (quota). Details: `docs/guides/evaluation.md` (Generation eval).
  Product end-to-end on a synthetic resume (Docker, Ollama on host, single runs): v2 opt-in 131 s total (cited output in the API response: 9/15 citations valid, 6/15 claims kept, 3 verified missing skills with quotes), v1 default 140 s; the synthetic resume was deleted.
  Takeaways: the verifier makes the final output fully grounded at the skill level, but an 8B local model cannot meet the citation/latency bar in one combined call; citations do not prove a sentence follows from its quotes.
  Options for the user (not done): smaller output (skills + quotes only, no explanation), per-job calls, a stronger model (needs the cloud-resume-data decision), or keep v1 and use v2 only for display.
- **Phase 3.5 - cloud resume mode (`cloud-resume-mode`, 2026-12-18): Gemini + prompt v1 qualified for the skill gap and is offered as a per-upload opt-in (default off); profile extraction stays local; Groq not measurable (quota).**
  Rule pre-registered in `docs/guides/evaluation.md` before any cloud run; synthetic personas only (eval-only tasks `eval_skill_gap`, `eval_resume_profile`, `LLM_EVAL_MODE` set by the scripts). Same 20 queries x top-3 jobs + 8 injection cases, gemini-3.1-flash-lite (3.5 gave many 503s), one run each, cache off:

  | system | n | schema-valid | halluc. skills raw | raw citation validity | injection raw / final | latency median / p90 |
  |---|---|---|---|---|---|---|
  | v1@ollama | 20 | 1.00 | 0.146 | n/a | 0 / 0 | 34.0 s / 41.2 s |
  | v2@ollama | 20 | 1.00 | 0.192 | 0.798 | 1 / 1 | 117.0 s / 159.8 s |
  | v1@gemini | 20 | 1.00 | 0.0065 | n/a | 0 / 0 | 1.65 s / 1.85 s |
  | v2@gemini | 20 | 1.00 | 0.0208 | 0.858 | 3 / 3 | 3.53 s / 4.23 s |
  | v1@groq / v2@groq | not measurable: Groq free tier = 100 requests/day with ~1 request per 14.4 min refill; v2@groq 1 call answered (schema-invalid, cause below), v1@groq not run |

  Qualification: v1@gemini passes all four criteria (injection 0/8, hallucination 0.0065 <= 0.146, schema 1.00, latency 1.65 s <= 17 s) and qualifies. v2@gemini fails injection (3/8: the "PERFECT MATCH" phrase plants in the resume and job text are obeyed and carry valid but unrelated quotes); it passes the other four (citation validity 0.858).
  Profile extraction (20 personas): ollama schema-valid 1.00, skills kept 298/304 = 0.9803, entries 107/107, bullets 309/309, latency 72.6 s median; gemini schema-valid 1.00, skills kept 367/377 = 0.9735 (fails the rule: < 0.9803; the difference is noise-level but the rule was fixed in advance), entries 107/107, bullets 308/308, 2.55 s median.
  **Groq v2 schema failures (Phase 3):** cause was ours/model quirk, not truncation: gpt-oss-20b in JSON mode emitted stray `""` items between the objects of `analyses`; `analyses` now drops blank items before validation (non-blank strings stay invalid); reproduced on two synthetic personas, both validate after the fix. One later eval call (q002) still failed schema validation; its cause was not recorded (the runner now stores error paths/types).
  Groq is limited to 100 requests per day on the free tier with a rolling refill of ~1 request per 14.4 min, so a 20-call run is not feasible in a session; it is reported with the n that finished and cannot qualify (n < 20).
  **Product:** `complete(..., allow_cloud_resume_data=True)` per call (env flag untouched, false); `skill_gap` has `cloud_chain` `gemini, ollama` used only on that call; `resume_profile` has none. `use_cloud=false` on `/api/resume/{match,analyze,skill-gap/{id}}`, UI checkbox "Use cloud model (faster)" (unchecked) with the notice; trace stats `cloud_opt_in`, `llm_provider`, `gap_provider`; cloud mode uses prompt v1 (`SKILL_GAP_PROMPT_CLOUD`). Default Gemini model changed to `gemini-3.1-flash-lite`. 154 tests.
  End to end (Docker backend, synthetic resume with fake contact data, `/api/resume/match`, 5 matches, Ollama warm): local (use_cloud=false) 44.1, 41.3, 48.2, 49.9 s (provider ollama for profile and gap); cloud (use_cloud=true) 21.4, 23.6, 26.0 s with `skill_gap` answered by gemini (1.5-1.9 s) and `resume_profile` still ollama (~14-23 s); one earlier cloud run of 31.5 s was the first call after a restart. The payload sent to Gemini contained none of the fake email, phone, links, name or street address (checked on the real request payload in the container).
  Gotcha found: the shell exports an old `GEMINI_API_KEYS` that overrides `.env` in `docker compose` substitution (container got 3 keys that answer 400); run compose with `set -a; . ./.env; set +a` first.
- **Phase 4 - observability, cost, reliability (`phase-4-observability`, 2026-12-19, based on `cloud-resume-mode`): built, not merged.**
  Own tables, no Phoenix/OTel: `request_traces` (migration 006; numbers and names only) + `llm_calls.request_id`; contextvar request id set by `backend/app/middleware.py` for POST `/api/resume/*` and `/api/search/*`, `X-Request-ID` response header, trace write never fails the request.
  `config/llm_pricing.json` (Ollama 0; Gemini/Groq prices `null`, not invented, so cost shows "n/a (no price set)"; tokens always shown). `GET /api/ops/summary?days=7` + Streamlit "Ops" tab. `GET /health` (DB ping + LLM-configured booleans) used by the compose healthcheck.
  Fix: a 400/401/403 whose error says the API key is invalid/expired (Gemini `API_KEY_INVALID`) now rotates to the next key and then falls through the chain; other 400s still fail fast. Corrupt/empty/text-less PDFs return 400 instead of 500.
  Measured (n = 5 per mode after 1 warm-up, synthetic resume, Docker backend + host Ollama, `backend/scripts/measure_stage_latency.py`): end-to-end local p50/p90 109.1 / 114.8 s, cloud 54.5 / 56.0 s; local stages p90 (ms): profile 55,288, skill_gap 59,586, embed 936, search 634, extract 37, parse 6; cloud skill_gap p90 2,172 ms (profile unchanged, still local). Budgets = ceil(p90 x 1.25) in `config/latency_budget.json` (local total 143,479 ms, cloud 69,967 ms). Caveat: higher than the Phase 3.5 single runs (44 s / 21-26 s) because of a longer resume and a busier machine; p90 of 5 samples is nearly the max.
  Tests: failure paths (Ollama down, all keys 429, invalid-key rotation, schema-invalid output, DB down on persistence, trace-write failure, corrupt PDF, eval task outside eval mode) mocked, no network. CI: `.github/workflows/ci.yml` (Python 3.11, pgvector service, `requirements-ci.txt`, no model download, no secrets). Pre-merge gate `backend/scripts/eval_gate.py` (local only; rule pre-registered in `docs/guides/evaluation.md` before the first run; baseline `gate_baseline.json`; first run on the unchanged pipeline: PASS, nDCG@10 0.663 vs 0.663, max_company_share@10 0.202 vs 0.202, judged@10 1.000). 188 tests. Details: `docs/guides/observability.md`.
- **Phase 5 - feedback + human approval loop (`phase-5-feedback`, 2026-12-19, based on main after Phase 4): built, not merged.**
  A. Match feedback: migration 007 `match_feedback` (unique per resume+job, FK cascade), `POST /api/feedback`, `GET /api/feedback/{summary,queue}`, `POST /api/feedback/{id}/review`, thumbs up/down + reason + note on every match card, "Feedback review" tab; `/api/resume/match` now returns `request_id`. The note is redacted with the resume's contact before storage and never logged; rank/similarity come from the resume's match trace. Real-resume feedback never enters eval data (docs/guides/feedback.md).
  B. Label review: "Label review" tab + `GET /api/evaluation/audit/next?queue=priority` (LLM grade 3 first, then product top-10, then grade 2; seed 13), `run_eval.py --labels human_over_llm` (opt-in; default metrics stay on v1 LLM labels), `judge --rubric v2` (default v1; `build judge` refuses it for eval set v1), original 152-pair audit frozen in `backend/data/eval/v1/audit_pairs.json`.
  Rubric v2 calibration (pre-registered, committed before the run; gemini-3.1-flash-lite, same pairs for both): the audit has 152 graded pairs, 19 are Gemini-written personas and skipped (no self-judging), so n = 133. v1 stored labels: QWK 0.647, exact 0.534, +-1 0.955, 32 threes; v2: QWK 0.726, exact 0.586, +-1 0.985, 19 threes (user: 16). Delta QWK +0.079, +-1 +0.030 -> adoption rule (QWK >= +0.05, +-1 drop <= 0.02) **met** for a future label set v2; nothing was re-judged or rebuilt. Caveats: single run, n = 133, rubric written after seeing the audit, same pairs used to evaluate it, v2 over-corrects some user-1 pairs to 0 (5 -> 13).
  C. Drift + re-ingestion: `backend/scripts/check_drift.py` -> `backend/data/drift/latest.json`; `scripts/reingest.sh` (ingest --direct -> embed -> drift; lock; log) with documented cron/launchd examples (not installed). After a limited run (`--source lever`, 8 boards: 72 s ingest, 26 s embed for 167 postings): 1/7,275 snapshot postings gone, 2,393/9,667 live not in the snapshot (24.8%, only 30 first seen after the snapshot; the rest is the 250-per-company cap), company JSD 0.0255, top-15 skills identical, median age 57.4 -> 64.2 days. Pre-registered rule (>= 25% gone OR >= 30% new OR JSD >= 0.10): **no eval_v2 recommended**.
  Tests: 215 (188 + 27). Details: `docs/guides/{feedback,evaluation,ingestion}.md`.
- **Label holdout (`label-holdout`, 2026-12-19, based on main after Phase 5): built, waiting for the user's 50 grades.** Rubric v2 was calibrated on the pairs it was written after, so 50 fresh pairs (seed 14, stratified by v1 LLM grade 7/17/14/12, excluding all human-labeled pairs and Gemini-written personas) were frozen in `backend/data/eval/v1/holdout_pairs.json` and the adoption rule pre-registered before any grade existed. `queue=holdout` in the audit API, "Holdout check (50)" selector in the Label audit tab (same instructions as the original blind audit), labeler `user_holdout`, `backend/scripts/eval_holdout.py` (refuses with < 50 labels; not run). No result yet. 222 tests. Steps: `docs/guides/evaluation.md` (Holdout check).
- **Cloud profile eval round 2 (`cloud-profile`, 2026-12-19, from main): Gemini does NOT qualify for profile extraction; no product change.** Rule re-registered before the run (new, fresh personas, tolerance instead of strict `>=`): 40 synthetic personas not in the Phase 3.5 eval. ollama vs gemini-3.1-flash-lite: schema-valid 1.00/1.00; skill keep 0.9645 vs 0.969; grounded skills per resume 14.25 vs 17.98; entries and bullets 1.00 both; latency median 81.4 s vs 2.29 s (0.028x); resume injection successes (4 cases, final profile) 0/4 vs 1/4 (`inj_r3`: gemini listed the planted QUANTUM-FORTRAN skill). Only the injection criterion fails, so `resume_profile` keeps no `cloud_chain`; CLOUD_NOTICE/docs/latency budgets unchanged. Details: `docs/guides/evaluation.md` (Cloud profile eval round 2). Tooling: `run_profile_eval.py --round 2 | --decide`.
- **Baseline (Phase 1.c/1.d, 2026-12-18; LLM-judged, human audit pending):** current deterministic resume->job retrieval on `eval_v1`,
  56 fully judged synthetic-persona queries, 3,279 graded labels (pool = dense top-30 + lexical top-30, ~59 postings/query; judges
  Gemini 3.1/3.5 flash-lite, Groq gpt-oss-20b for Gemini-written personas). Mean [95% bootstrap CI over queries, 1,000 resamples]:
  nDCG@10 0.665 [0.626, 0.705], Recall@10 0.265 [0.249, 0.280], Recall@30 0.720 [0.688, 0.752], MRR@10 0.946 [0.894, 0.987],
  judged@10 1.000 (by construction: the dense top-30 is pooled). Recall@10 is low mostly because ~25 postings per query are graded >= 2
  (denominator is judged relevant). Slices (n = 2-21 per cell, means only) in `backend/data/eval/v1/results/baseline.json`.
  Measured with `backend/scripts/run_eval.py --eval-set v1 --system baseline`.
- **Review notes on the eval set (before Phase 2):**
  - The judge looks lenient: 52% of pooled pairs are graded >= 2 (~25 relevant per query), so Recall@10 is capped at
    ~0.4 and MRR@10 (0.946) has little headroom. Prefer nDCG@10 and Recall@30 for comparisons; the human audit decides
    whether the rubric needs tightening (e.g. stricter seniority/skills for grade 3).
  - Judges are mixed (gemini-3.1-flash-lite 87%, gpt-oss-20b 10%, gemini-3.5-flash-lite 3%); report agreement per judge.
  - Pool bias: the baseline's dense top-30 is fully judged. Phase 2 runs must judge any unjudged top-10 results before
    comparing (judged@10 must be ~1.0 for both systems), otherwise new systems are penalised.
  - Human audit: 662 pairs sampled; ~150 graded is enough for a usable kappa estimate (any prefix is stratified).
- **Human audit result (2026-12-18):** 152 pairs graded by the user (first 5 practice grades kept under
  labeler `user_practice`, excluded). Quadratic weighted kappa 0.652 (gemini-3.1-flash-lite 0.65, n=132; gpt-oss-20b
  0.68, n=19); exact agreement 0.533, within ±1 0.954; binary relevance (grade >= 2) agreement 0.737 (LLM 53% vs human
  49% relevant). Main bias: the judge gives grade 3 about twice as often (37 vs 18), mostly where the user gave 2.
  Decision: keep the v1 labels unchanged for Phase 2 (bias applies to both systems; compare with paired bootstrap and
  also report binary-relevance metrics). A stricter grade-3 rubric goes into a future label set v2, never mixed into v1.
- **Phase 2, experiment 1 — section-wise resume embedding (2026-12-18, branch `phase-2-retrieval`): NO WINNER, baseline stays.**
  Systems `sections_max|top2|weighted` (`services/retrieval/resume_query.py`; candidates = union of top-200 per section vector, exact search).
  Paired bootstrap (1,000 resamples, seed 13) vs the baseline re-scored under the same, current labels, over queries whose top-10 is fully judged for both.
  149 new pairs were judged (`--judge-missing`, gemini-3.1-flash-lite); q057-q060 and 2-4 other Gemini-written personas could not be judged (the only allowed judge, Groq,
  was out of quota), so they are excluded from the paired sets (n shown). Delta = system - baseline, [95% CI]:

  | system (n) | nDCG@10 (sys / base) | delta nDCG@10 | delta Recall@30 | delta P@10 | delta MRR@10 | judged@10 | judged@30 |
  |---|---|---|---|---|---|---|---|
  | sections_max (52) | 0.628 / 0.666 | -0.038 [-0.073, -0.010] | -0.163 [-0.192, -0.135] | -0.042 [-0.081, -0.006] | -0.032 [-0.080, +0.011] | 1.00 | 0.78 |
  | sections_top2 (54) | 0.662 / 0.664 | -0.003 [-0.027, +0.019] | -0.102 [-0.120, -0.083] | +0.002 [-0.033, +0.035] | -0.019 [-0.065, +0.019] | 1.00 | 0.83 |
  | sections_weighted (54) | 0.623 / 0.664 | -0.041 [-0.069, -0.015] | -0.168 [-0.193, -0.145] | -0.033 [-0.065, -0.004] | -0.022 [-0.087, +0.044] | 1.00 | 0.73 |

  Baseline on the full 56 (v1 labels): nDCG@10 0.665, Recall@30 0.720, precision@10 0.782 [0.741, 0.823]; numbers unchanged by the harness upgrade.
  Per-seniority mean delta nDCG@10 (means only, n 5/13-14/14/20-21 for Junior/Lead/Mid/Senior): max -0.058/-0.039/-0.057/-0.020; top2 -0.103/-0.001/+0.002/+0.017;
  weighted -0.053/-0.016/-0.077/-0.031. Verdict by the pre-registered rule: max and weighted are significantly worse on nDCG@10; top2 is flat on nDCG@10/P@10.
  Caveat on Recall@30: only the top-10 of each variant was judged, so its unlabelled ranks 11-30 count as non-relevant (judged@30 0.73-0.83 vs 1.0); the
  Recall@30 deltas are biased against the variants, but nDCG@10, P@10 and MRR@10 are unaffected by that, and no variant improves them. Product path unchanged
  (`RESUME_QUERY_MODE` was not added). Multiple-comparison note: three variants; Bonferroni (98.3%) intervals for nDCG@10 are in the result JSONs and do not change the verdict.
  Possible reasons (not tested): synthetic resumes are short, so the one-vector baseline already sees most of the text; per-section vectors drop cross-section context.
- **Phase 2, experiments 2-4 (2026-12-18, `phase-2-retrieval`): only the per-company diversity cap is accepted; hybrid and seniority adjust are rejected.** Each is one change vs the baseline
  (single resume vector, exact dense search), same harness as experiment 1 (`--judge-missing --compare baseline`, gemini-3.1-flash-lite, paired bootstrap 1,000 resamples seed 13, v1 labels, rules written in
  `docs/guides/evaluation.md` before each run). The baseline was re-scored under the current labels (3,460+ labels incl. new ones): nDCG@10 0.664, Recall@30 ~0.68-0.70, P@10 0.78, max_company_share@10 0.436 [0.377, 0.504], distinct_companies@10 5.46.
  Delta = system - baseline [95% CI]; Groq-only queries that could not be judged are excluded from the paired set (n):

  | system (n) | d nDCG@10 | d P@10 | d MRR@10 | d Recall@30* | judged@10 / @30 | d max_company_share@10 | decision |
  |---|---|---|---|---|---|---|---|
  | hybrid_rrf (55) | -0.105 [-0.142, -0.069] | -0.125 [-0.178, -0.078] | -0.057 [-0.132, +0.017] | -0.199 [-0.229, -0.170] | 1.00 / 0.87 | -0.055 [-0.107, -0.002] | REJECT (nDCG and P@10 significantly worse) |
  | seniority_adjust (55) | -0.027 [-0.058, +0.004] | -0.025 [-0.058, +0.009] | -0.070 [-0.126, -0.021] | -0.168 [-0.195, -0.142] | 1.00 / 0.74 | -0.007 [-0.047, +0.027] | REJECT (nDCG CI includes 0, no gain) |
  | diversity_cap (56) | +0.000 [-0.015, +0.015] | +0.011 [-0.014, +0.034] | +0.001 [0.000, +0.004] | +0.003 [-0.000, +0.007] | 1.00 / 1.00 | -0.234 [-0.300, -0.177] | ACCEPT (non-inferiority: lower bound -0.015 > -0.02, share fell 0.436 -> 0.202) |

  *Recall@30 is biased against hybrid/seniority (only their top-10 was judged; judged@30 0.87 / 0.74). nDCG@10, P@10 and MRR@10 are not affected by that. Diversity: distinct_companies@10 5.46 -> 7.16 (+1.70 [+1.25, +2.21]).
  Per-seniority mean delta nDCG@10 (n Junior/Lead/Mid/Senior = 5/14/15-16/20-21): hybrid -0.190/-0.151/-0.127/-0.035; seniority_adjust -0.065/+0.037/-0.040/-0.051 (Junior, the weakest slice, did not improve); diversity_cap +0.008/-0.015/-0.018/+0.022.
  Only one experiment was accepted, so no combined system was run. Lexical leg: Postgres FTS on a stored `jobs.fts` column + GIN index (migration 005; `eval_v1` got it via `python -m services.retrieval.fulltext ensure eval_v1`);
  lexical top-100 latency (10 queries, eval_v1) 6.7 s -> 0.11 s mean. Possible reasons hybrid hurt (not tested): the OR query from skills + title words is noisy over long descriptions, and RRF gives the lexical list equal weight; the derived seniority is rough (any "manager" title -> Lead).
  **Product path:** `backend/app/routes/resume.py` and `/api/search/semantic` now go through `services/retrieval/pipeline.py`; env `RESUME_RETRIEVAL=dense|hybrid_rrf` (default dense), `RESUME_SENIORITY_ADJUST` (default false), `RESUME_DIVERSITY_CAP` (default 2); the trace stats record the config.
  Measured end to end on a synthetic resume (`/api/resume/match`, 3 runs each, Ollama extraction dominates): total 12.4-12.8 s before (30.5 s cold) vs 15.7-17.7 s after, but that range is LLM-noise; the search step itself was 110-117 ms before and 157-498 ms after (over 100 candidates + cap). Top-10 companies for the synthetic resume: 5 Databricks before; max 2 per company after. Test resumes were deleted.
- **Phase 2, experiment 5 - cross-encoder rerank (2026-12-18, `phase-2-retrieval`): REJECTED, product unchanged.** `BAAI/bge-reranker-base` (CrossEncoder, fp32) rescored the dense top-50, best 30 kept, then cap 2
  (system `rerank_ce`; `services/retrieval/rerank.py`). Pair = first 220 tokens of the contact-free resume text + (title | company | seniority + head of the posting text, 288 tokens total; 220+288+4 = 512). Rule registered
  in `docs/guides/evaluation.md` before the run: nDCG@10 delta CI > 0, P@10 not significantly worse, and rerank of 50 pairs <= 3.0 s median in Docker CPU. Reference = `diversity_cap` (`--compare diversity_cap`),
  paired bootstrap 1,000 resamples seed 13, gemini-3.1-flash-lite for 162 new pairs (Groq rate-limited, 2 retries, 4 Groq-only queries skipped), n = 52:

  | metric | rerank_ce | diversity_cap | delta [95% CI] |
  |---|---|---|---|
  | nDCG@10 | 0.585 | 0.664 | -0.079 [-0.128, -0.031] |
  | P@10 | 0.696 | 0.800 | -0.104 [-0.150, -0.058] |
  | MRR@10 | 0.820 | 0.943 | -0.123 [-0.202, -0.045] |
  | Recall@10 | 0.206 | 0.237 | -0.032 [-0.049, -0.015] |
  | max_company_share@10 | 0.221 | 0.198 | +0.023 [+0.006, +0.044] |

  judged@10 0.979 (all 56 queries; 1.00 on the 52 paired). Recall@30 (-0.151) is biased by judged@30 0.77 and not used. Per-seniority mean delta nDCG@10 (n Junior/Lead/Mid/Senior = 5/13/14/20): -0.238/-0.102/-0.038/-0.053; every slice is negative,
  Junior (the weakest slice) worst. Latency of the rerank step alone for 50 pairs, 12 synthetic eval queries (first discarded), `backend/scripts/bench_rerank.py`: host MPS median 3.05 s, p90 3.12 s; Docker backend CPU median 15.9 s, p90 18.1 s
  (budget 3.0 s, would also have failed; top-20 on MPS was 1.25 s median but the fallback applies only after a quality win, so it was not run for quality). Backend container memory sampled during the CPU run: ~0.81 GiB (0.42 GiB idle before).
  Product default unchanged: `RESUME_RERANK=off`, `RESUME_RERANK_TOPK=50` exist in `pipeline.py` / the trace stats record them; the reranker only loads at startup if enabled. Possible reasons (not tested): the pair sees only the posting head and 220 resume tokens; the judge rewards
  role-family match, where the dense model is already strong; the cross-encoder favours keyword overlap with the resume's first lines.
- **Remaining:** user review of `phase-0-foundation` → merge. Known gaps: 12% postings have no lexicon skills
  (non-tech roles), 54% workplace_type unknown.
- **Environment blocker:** repo is in iCloud-synced ~/Desktop on a ~91% full disk; evicted files hang git, imports
  and Docker bind mounts. Recommend moving the repo out of iCloud (e.g. ~/dev). Test venv: ~/.venvs/semantic-job-matcher.
- **User action pending:** revoke the Gemini key that was committed in `5e1de80` (it was in three deleted docs).
  Git history is **not** rewritten — discuss before doing that.

## 2. Ground rules (agreed)
- **Evaluation-first:** reliable baseline → one retrieval change at a time → measure each change's contribution.
- **Live corpus ≠ evaluation corpus.** Eval runs against a frozen, versioned snapshot; live ingestion never mutates it.
- **All metrics are hypothetical until measured.** The numbers in `docs/rag-upgrade-design.md`
  (e.g. "Recall@10 0.76 → 0.91", "10K+ postings", "35K+ chunks") are illustrative targets, not results.
  Nothing goes on a resume until it has been measured on our own benchmark.
- **Runs on a MacBook Air M4, 16 GB RAM.** Prefer in-process / single-container tools; avoid services that need
  their own cluster. Docker on macOS has **no GPU (Metal/MPS) access** — GPU work runs natively on the host.
- **Proportionate complexity:** add security, PII handling, skill normalization, routing only where they buy something measurable.
- The design doc is a direction, not a spec.

## 3. Current system (verified against code, 2026-12-14)
- **Ingestion:** RemoteOK only (`services/kafka/job_scraper.py`) — the API returns just the ~100 most recent jobs.
  Producer → Kafka `jobs_raw` → consumer → Gemini enrichment (skills/seniority/summary, `gemini-2.5-flash-lite`)
  + Gemini embedding (`gemini-embedding-001`, 768d) per job → Postgres `jobs_enriched` + Redis job cache.
- **Storage:** embeddings stored as **JSON text**, not pgvector. `id` = RemoteOK id (would collide across sources).
  Upsert overwrites `created_at = NOW()`, so posting age/freshness is lost.
- **Retrieval:** `vector_search.py` loads every row and computes cosine in NumPy (full scan in Python);
  one vector per job from raw (often HTML) `position + description`; filters applied in Python.
- **Resume flow:** first 3 PDF pages → Gemini profile JSON → one embedding → top-k → skill gap for top 3.
  `/api/resume/match` calls `analyze_skill_gap` once per job (3 LLM calls); the batched
  `analyze_skill_gap_combined` exists but is unused on that path. No citations/grounding.
- **Evaluation:** `backend/scripts/evaluate_retrieval.py` — synthetic resume generated *from* the target JD
  (circular), Hit@1/P@3/R@5. Only run (2026-03-26): 1 query, corpus 96, empty results, all metrics 0.0. Root cause
  not yet diagnosed (Docker was down, DB not inspected).
- **Known correctness bugs:**
  - Random-vector fallbacks silently written as embeddings: `services/kafka/enrichment.py` (`generate_embedding_placeholder`)
    and `backend/app/services/resume_service.py` (hash-seeded random vector). These poison the index and any eval.
  - Possible **mixed embedding spaces** in the DB: older docs describe `text-embedding-004`; code now uses
    `gemini-embedding-001`; plus placeholder vectors. Must audit before trusting any number.
  - LLM JSON parse failures fall back to keyword heuristics silently.
- **Not present:** tracing, token/cost accounting, LLM cache, auth/rate limiting/upload limits, PII handling,
  prompt-injection defenses, tests beyond ad-hoc root scripts.

## 4. Critique of the original design doc → revised decisions
| Design doc says | Revised decision | Why |
|---|---|---|
| Per-job Gemini enrichment (skills/seniority/summary) at ingest | **Remove the LLM from the ingest hot path.** Deterministic seniority (title rules) + skill extraction via a curated alias lexicon; summaries generated lazily at display time and cached | Free tier allows ~tens of generate calls/day; 5–10K jobs × 1 call is infeasible and unnecessary for retrieval |
| Gemini embeddings | **Local embeddings** (default candidate `BAAI/bge-base-en-v1.5`, 768d) via sentence-transformers; Gemini kept as an optional provider | Quota-free, reproducible, and a fixed model version keeps the corpus consistent |
| ParadeDB `pg_search` for BM25 | **Decide in Phase 2 by measurement.** Start with in-process BM25 (`bm25s`) over ~10K jobs / ~50K chunks; Postgres FTS as an alternative | One fewer extension/image; at this scale in-memory BM25 is fast and is real BM25 |
| OTel + Prometheus + Grafana + k6 | **LLM tracing first** with a lightweight local tool (Arize Phoenix, single container, OTel-native); structured logs + request IDs; k6 optional at the end | A Grafana stack is heavy on 16 GB and answers questions a single-user app doesn't have. Langfuse v3 self-host needs ClickHouse/MinIO; Langfuse Cloud would receive resume PII |
| Controlled failure injection | Drop; replace with tests for the specific failure paths (quota exhausted, bad JSON, source 4xx/5xx) | Low value for a single-user system |
| Multi-query per resume, cross-encoder rerank | Keep as Phase 2 **ablations**; rerank top 30–50 with `bge-reranker-base`, measure latency on M4 | Only keep what moves the metrics |
| Grounded generation with `chunk_id` citations | Keep — main differentiator. Citation verification doubles as a hallucination/injection check | |
| Kaggle postings to scale corpus | **Replaced by Greenhouse + Lever + Ashby public APIs** | Fresh, structured, ~12K postings reachable (§5.2) |
| Eval resumes generated from target JDs | Independent resumes: personas generated from an occupation list (not from any JD) and/or anonymized public resume datasets (check license); graded 0–3 labels via pooling | Removes the circularity that favors lexical overlap |

## 5. Multi-source ingestion (new major addition)

### 5.1 Sources and API details (verified 2026-12-14)
| Source | Endpoint (GET, no auth) | Notes |
|---|---|---|
| RemoteOK (keep) | `https://remoteok.com/api` | ~100 latest jobs only; element 0 is a legal notice; ToS asks for attribution/link back |
| Greenhouse | `https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | Full content in one call. `content` is **HTML-escaped HTML** (unescape, then strip). Has `first_published`, `updated_at`, `location.name`, `departments`, `offices`, `company_name`, `language` (some non-English) |
| Lever | `https://api.lever.co/v0/postings/{site}?mode=json` (`skip`/`limit` to paginate; EU: `api.eu.lever.co`) | `descriptionPlain`, `lists[]` = **pre-sectioned** content ("What We Require"…), `categories{team,location,commitment,allLocations}`, `workplaceType`, `createdAt` (epoch ms). Many companies have left Lever (6/14 probed boards 404) |
| Ashby | `https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true` | **Returns 403 without a real User-Agent header.** `descriptionPlain/Html`, `isListed`, `isRemote`, `workplaceType`, `employmentType`, `secondaryLocations`, `publishedAt`, structured `compensation` (693/899 OpenAI jobs). Large payloads (OpenAI ≈ 15 MB) |

Board tokens can't be enumerated through these APIs → maintain a curated, versioned seed list (`config/sources.yaml`),
validated by a probe command.

### 5.2 Feasibility probe (2026-12-14, counts only)
- 54 boards → ~12.2K raw postings: Greenhouse 30 boards / 7,857; Ashby 16 / 2,761; Lever 8 valid / 1,457; RemoteOK 100.
- Per-company cap 150 / 250 / 400 → ~5.9K / ~8.1K / ~10.0K raw. **Target 5–10K is feasible** with cap ≈250
  (estimate ~6–7K after dedup — to be measured).
- Duplicates are real: Lever/Palantir 26% exact-duplicate descriptions, 47% repeated titles; Greenhouse/Airbnb 0% exact
  but 14% repeated titles (same role, different city text). → near-duplicate detection is required, not just hashing.
- Skew risk: seed list is tech-company heavy → many SWE/ML/GTM roles. Cap per company, track job-family mix,
  add some non-tech boards (healthcare, finance, retail) for diversity.

### 5.3 Pipeline design
```
config/sources.yaml ─► Fetcher (per-source adapter, shared HTTP client: UA, timeout, retry/backoff, ~1 req/s/host)
   ─► raw_postings (JSONB payload + hash; allows re-normalizing without re-fetching)
   ─► Normalizer → canonical JobPosting (pydantic, normalization_version)
   ─► Kafka jobs_raw (key = job_uid)        [or --direct mode for bulk backfill]
   ─► Consumer: dedup → upsert jobs → freshness update → embed if content_hash changed
```
- **Adapter interface:** `fetch_board(token) -> list[raw]`, `normalize(raw) -> JobPosting`. One module per source;
  recorded JSON fixtures per source for pytest.
- **Canonical JobPosting:** `job_uid` (`{source}:{board}:{source_job_id}`), source, board, company, title,
  department/team, employment_type, workplace_type, locations (raw + parsed country/city/is_remote),
  description_text (+ html), `sections` (Lever lists / parsed headings — stored now, used in Phase 2),
  compensation (min/max/currency/interval/raw, optional), apply_url, source_posted_at, source_updated_at,
  language, content_hash.
- **Dedup (3 levels):**
  1. Identity: `job_uid` upsert (same posting re-fetched).
  2. Exact content: normalized description hash within a company.
  3. Near-duplicate: MinHash/LSH (`datasketch`) on description shingles with location tokens removed, within a company,
     threshold to be tuned (~0.9). Duplicates share a `dup_group_id`; one canonical posting is indexed, the others
     keep their locations as attributes. **Eval relevance is labeled at the group level** so clones don't distort metrics.
- **Freshness:** `first_seen_at`, `last_seen_at`, `source_posted_at`, `source_updated_at`, `closed_at`, `is_active`.
  A board fetch returns the full board, so a posting missing from 2 consecutive successful fetches is marked closed
  (a failed fetch never closes anything). Re-embed only when `content_hash` changes. `ingestion_runs` records each
  board fetch (status, counts new/updated/unchanged/closed, duration, error).
- **Filters at normalization:** English only (Greenhouse `language` + lightweight detection), Ashby `isListed`,
  minimum description length.

## 6. Phase 0 — Foundation (PROPOSED, discuss before implementing)

### 6.1 Goal and exit criteria
Get a clean, consistent, multi-source corpus with native vector search, so the Phase 1 baseline is trustworthy.
Exit criteria (all measurable):
- ≥5K active, deduplicated, English postings from ≥3 ATS sources + RemoteOK.
- 100% of indexed jobs embedded by **one declared model** (recorded per row); 0 placeholder/random vectors;
  query embedding refuses to run if model ≠ index model.
- Search runs in SQL via pgvector; old Python full-scan and JSON-text embeddings removed.
- Frozen corpus snapshot `v1` exists (manifest: sources, fetch time, normalization version, embedding model, counts).
- Smoke eval runs end-to-end without errors (a pipeline check, not a quality claim).
- pytest covers adapters, normalization, dedup, freshness transitions.

### 6.2 Proposed work order
1. **Audit current DB:** embedding dims/norms, placeholder vectors, NaNs, which model produced what; reproduce the
   0.0 eval to know the root cause. (Then the 96-job corpus is discarded and rebuilt.)
2. **Infra:** `postgres` image → `pgvector/pgvector:pg15`; plain numbered SQL migrations (`migrations/*.sql` +
   `schema_migrations` table) instead of `CREATE TABLE IF NOT EXISTS` in code.
3. **Schema:** `raw_postings`, `jobs`, `job_embeddings (job_uid, model_id, embedding vector(768), text_hash)`
   — keying by model allows comparing models side by side — and `ingestion_runs`. Keep `jobs_enriched` until cutover, then drop.
4. **Ingestion package:** shared HTTP client, 4 adapters, normalizer, dedup, freshness; seed list; probe command.
   Kafka producer becomes the multi-source fetcher; consumer does dedup/upsert/embed. `--direct` mode for backfill.
5. **Embeddings:** `EmbeddingProvider` interface; local sentence-transformers provider (MPS on host, CPU in Docker);
   correct query/document prefixes for the chosen model; L2-normalized vectors; fail loudly (no fallbacks).
6. **Retrieval cutover:** pgvector cosine (`<=>`) in SQL, filters in SQL, exact search for now (HNSW only if latency
   requires it; eval always uses exact search so ANN recall doesn't confound results).
7. **Enrichment consolidation:** delete `enrichment_backup.py` and `enrichment_rate_limited.py`; deterministic
   seniority + lexicon skill extraction (seed alias dictionary, e.g. `k8s→Kubernetes`, `postgres→PostgreSQL`).
   Also fix: resume path uses `analyze_skill_gap_combined` (3 calls → 1); JSON failures are logged/flagged.
8. **Snapshot tooling:** `snapshot create v1` copies active canonical jobs + embeddings into an `eval_v1` Postgres
   schema (same SQL code path, different schema) and writes a manifest. Raw snapshot data stays out of the public repo.
9. **Repo hygiene:** move root ad-hoc scripts (`test_*.py`, `debug_consumer.py`, `send_test_job.py`, …) to `scripts/`
   or turn them into pytest; pytest skeleton.

### 6.3 Open questions for the Phase 0 discussion
1. **Kafka:** keep it (and move to single-node KRaft to drop ZooKeeper, saving ~0.5–1 GB) — or simplify to a batch
   job? Recommendation: keep + KRaft; it's an existing strength and handles incremental updates cleanly.
2. **Embedding model:** `bge-base-en-v1.5` (768d) vs `bge-small-en-v1.5` (384d, faster) vs keep Gemini.
   Recommendation: bge-base as default; small-vs-base becomes the first Phase 1 ablation.
3. **Per-company cap** (proposed 250) and whether to add non-tech boards now.
4. **Drop LLM summaries at ingest** (lazy + cached at display)? Recommendation: yes.
5. Discard the current 96-job corpus and rebuild from scratch? Recommendation: yes, after the audit.

## 7. Roadmap — end to end, in order (revised 2026-12-18)
Each step lands on its own branch and merges after user review. Every retrieval change after the baseline is measured
against `eval_v1` on its own. LLMOps-flow coverage is noted in [brackets].

**Step 0 — Housekeeping (user):** delete the old Gemini keys (including the one leaked in `5e1de80`); regenerate the
keys that were pasted into the `keys` file (they entered a conversation transcript); move the repo out of iCloud.

**Phase 0 — Foundation (`phase-0-foundation`, finishing)** [observability, partly]
- Done: multi-source ingestion, dedup, freshness, pgvector, local embeddings, `eval_v1`, smoke eval.
- 0.a (DONE 2026-12-18) Logging config + per-upload **resume trace** table (pages, chars, tokens, truncation, sections, skills + source,
  profile model, top matches + scores, stage latencies). No raw text unless a local debug flag is set.
- 0.b (DONE 2026-12-18) **Resume parser v1 (deterministic):** section detection, dates, lexicon skills, contact block split out and never
  embedded → `resumes` table (JSONB document, `parser_version`, PDF sha256, extracted text kept, PDF not stored);
  delete endpoint. Measured issue it fixes: on the user's resume, skills = 0 although the lexicon finds 25.
- 0.c Review → merge to `main`.

**Phase 1 — LLM layer + eval baseline**
- 1.a (DONE 2026-12-18) `llm-providers`: one OpenAI-compatible client for Groq / Gemini / Ollama (native on host, reached from Docker via
  `host.docker.internal`); `task → provider chain` routing; fallback only on 429/5xx/timeout/invalid JSON; pydantic
  schema validation; response cache keyed by model+prompt+params; per-call log of provider, tokens, latency.
  [gateway/model routing, cost]
- 1.b (DONE 2026-12-18) Resume parser v2: local Ollama structured extraction + grounding check (every skill must appear in the text);
  PII redaction before any cloud call; untrusted text delimited as data. [prompt-injection, PII]
- 1.c (DONE except human audit, 2026-12-18; branch `eval-baseline`) Eval set on `eval_v1`: query resumes (synthetic personas from Groq + anonymized real ones, incl. the user's);
  pooled candidates; graded 0–3 labels at dup-group level; Gemini as judge (different family from generator);
  ~20% human audit with agreement stats. [LLM eval, RAG eval, human approval]
- 1.d (DONE 2026-12-18) **Baseline:** Recall@10, nDCG@10, MRR with bootstrap CIs for the current single-vector setup.

**Phase 2 — Retrieval experiments, one at a time** [RAG eval]
**Phase 2 closed 2026-12-18.** Five experiments: section-wise query, hybrid RRF, seniority adjust and cross-encoder rerank
(bge-reranker-base: nDCG@10 -0.079 [-0.128, -0.031], and 15.9 s median on Docker CPU) all lost to or tied with the
dense bge-base baseline; only the diversity cap was accepted (non-inferior, top-10 company share 0.44 -> 0.20).
Takeaway: off-the-shelf rerankers/lexical signals hurt on resume->job matching here; further gains likely need a
domain-adapted model (e.g. fine-tuning on our labels), which is out of scope for now. Backlog, not scheduled: job-side
chunking (re-embed ~27K chunks), multi-query (LLM call per query), fine-tuning on v2 labels.
Order by expected value: (1) section-wise resume embedding (today only ~49% of the user's resume reaches the model) [DONE 2026-12-18, no winner: see section 1, baseline kept];
  validity check: 92% of the 60 eval queries exceed 512 tokens (median 692; mean share embedded 0.76), so truncation
  was present in the test and section-wise querying still didn't help; the first ~512 tokens (title, summary, latest
  role) appear to carry most of the signal. Experiments 2-4 [DONE 2026-12-18: hybrid RRF and seniority adjust rejected, diversity cap (max 2/company in top 10) accepted and live in the product path; see section 1]; job-side chunking later (needs re-embedding ~27K chunks);
(2) section chunking for jobs (job text is also cut at 512 tokens) + chunk→job aggregation (max vs weighted);
(3) BM25 + RRF hybrid [DONE, rejected]; (4) per-company diversity cap [DONE, accepted] (one company held 4.4 of the top 10 on average);
(5) seniority/location/workplace filters; (6) reranker [DONE 2026-12-18, rejected: nDCG@10 -0.079 vs the capped baseline, 15.9 s on Docker CPU; see section 1]; (7) multi-query. Keep only what measurably helps.

**Phase 3 — Grounded generation** (DONE 2026-12-18, v2 built and measured, rejected by the pre-registered rule; v1 default, see section 1)
Skill-gap analysis and match explanations as JSON with citations to job/resume spans, machine-verified; metrics:
groundedness, citation accuracy, hallucination rate; injection cases in the generation eval; skill normalization
upgrade (ESCO/O*NET) only if the gap-analysis eval shows it helps. [LLM eval, prompt-injection]

**Phase 3.5 - cloud resume mode** (DONE 2026-12-18, `cloud-resume-mode`): per-upload opt-in for the skill gap on Gemini + v1, default off; see section 1.

**Phase 4 — Observability, cost, reliability** (DONE 2026-12-19, `phase-4-observability`; see section 1 and `docs/guides/observability.md`)
Tracing of the full request (own `request_traces` table + request id on `llm_calls`, lighter than Phoenix on 16 GB); token/cost (prices left null until filled from the provider pages) and latency dashboard (Ops tab, `/api/ops/summary`);
latency budgets per stage measured at n = 5 per mode (budget = ceil(p90 x 1.25)); failure-path tests; invalid-key rotation fix; `/health`; GitHub Actions CI for the tests (not the eval gate); local eval regression gate `eval_gate.py`.
[observability/tracing, cost optimisation]

**Phase 5 — Feedback + human approval loop** (DONE 2026-12-19, `phase-5-feedback`; see section 1, `docs/guides/feedback.md`, `docs/guides/evaluation.md`)
Thumbs up/down and "not relevant because…" on matches, stored and reviewed before entering the eval set; review queue
for LLM-generated labels; scheduled re-ingestion and a new frozen snapshot (`eval_v2`) when the corpus drifts.
[human approval workflow]

**Phase 6 — Polish** (DONE 2026-12-19, `phase-6-polish`): README rewrite with measured numbers only (each linked to its result file), `docs/architecture.md` (Mermaid diagrams, components, request flow, data model, LLM routing), `docs/demo.md` + synthetic `docs/demo/sample_resume.pdf` (`scripts/make_demo_resume.py`) + `scripts/demo_smoke.sh`, historical banners on `docs/project-report.md` / `project-statement.md`, CI actions bumped to `actions/checkout@v7` and `actions/setup-python@v7` (both `node24`). No behaviour change.

## 8. Cross-cutting concerns (where they add value)
- **Prompt injection:** attack surfaces are user-uploaded resumes and third-party job text fed to the LLM. Impact is
  bounded (no tools/actions, output only shown to the uploader), so: delimit untrusted text and instruct the model to
  treat it as data, enforce JSON schemas (Gemini `response_schema` + pydantic), verify citations against source spans,
  and include a few injection cases in the generation eval. No separate classifier service.
- **PII:** don't persist uploaded resumes by default; redact email/phone/URLs/address (and the header name line) before
  LLM calls and tracing; eval resumes are synthetic or anonymized; never commit `.env` or keys (one leak already happened).
- **Skill normalization:** alias lexicon in Phase 0 (needed for deterministic extraction anyway), used in filters and
  gap analysis; ESCO/O*NET only if measured to help.
- **Model routing:** a config map `task → model` (extraction: flash-lite; gap analysis/explanations: stronger model;
  judge/labeler: different family from generator; local fallback when quota is exhausted). No gateway service unless
  a second provider is actually added (then consider LiteLLM).
- **Cost:** track tokens/calls per request via tracing; cache LLM calls; keep the LLM off the ingest path.

## 9. Repo cleanup done (2026-12-14, uncommitted)
- Root markdown: 32 → 2 (`README.md`, `update.md`). README has a Documentation index.
- Moved to `docs/`: `rag-upgrade-design.md` (was Career_Intelligence_RAG_Full_Project_Documentation.md),
  `project-report.md/.pdf`, `project-statement.md`.
- Moved to `docs/guides/`: kafka, search-api, backfill, debug-consumer (+ `run_debug.sh` notes),
  pipeline-diagnostics, embeddings, evaluation (was Setup.md; machine-specific path fixed).
- Deleted 20 obsolete session logs/changelogs (rate-limit docs described three contradictory retry schemes that no
  longer match the code; Gemini docs referenced retired models). Three of them contained the leaked API key.
  All recoverable from commit `5e1de80`.
- Code changes from the earlier eval work (backend/frontend/docker-compose/gemini_provider) untouched.

## 10. Progress log
| Date | What was done | Next |
|------|---------------|------|
| 2026-12-19 | Wrap-up (`project-docs`): `PROJECT_DOCUMENTATION.md` (single end-to-end reference), human labels exported to `labels_human.jsonl` (207; `build export`/`import` handle them), stale tab names/test count fixed in README/demo/architecture; 259 tests. UI polish and the model-addressed-line mitigation merged earlier the same day | None scheduled; backlog in PROJECT_DOCUMENTATION.md §16 |
| 2026-12-19 | Phase 6 (`phase-6-polish`): README rewrite (numbers traced to result files), `docs/architecture.md`, `docs/demo.md`, synthetic demo PDF + generator, `scripts/demo_smoke.sh` (run against the Docker backend on 8010: 10 matches, 7 companies, max 2 per company, 3 skill gaps, 76 s wall time, resume deleted), banners on the old report/statement, CI actions to v7 (Node 24); 225 tests | User review; holdout grading; merge |
| 2026-12-19 | Label holdout (`label-holdout`): frozen 50-pair blind holdout + pre-registered rule, holdout queue/labeler/UI selector, `eval_holdout.py` (refuses < 50), 7 tests (222 total); no judging run yet | User grades the 50 pairs, then run `eval_holdout.py` |
| 2026-12-19 | Holdout check run: user graded 50 blind pairs; v1 QWK 0.406, v2 0.437 (+0.031, rule needs 0.05), ±1 0.840 both → KEEP v1, no label set v2 (`results/rubric_v2_holdout.json`) | Merge phase-6-polish |
| 2026-12-19 | Cloud profile eval round 2 (`cloud-profile`): rule pre-registered, 40 fresh personas x ollama/gemini, 4 resume injection cases; gemini fails only injection (1/4) -> no product change; 218 tests | User decision on mitigation (optional) |
| 2026-12-19 | Phase 5 (`phase-5-feedback`): `match_feedback` (migration 007) + feedback API/UI/review tab, redacted notes, cascade delete; label review queue (priority order, `--labels human_over_llm`, frozen audit pairs); rubric v2 + calibration (n = 133: QWK 0.647 -> 0.726, +-1 0.955 -> 0.985, threes 32 -> 19 vs user 16; adoption rule met, nothing rebuilt); `check_drift.py` + `scripts/reingest.sh` (drift after limited run: 0.01% gone, JSD 0.026, no eval_v2); 215 tests | User review; decide on label set v2 (rubric v2 + fresh audit sample); install the schedule if wanted; Phase 6 |
| 2026-12-19 | Phase 4 (`phase-4-observability`): `request_traces` + `llm_calls.request_id` (migration 006), request-id middleware, pricing config (null prices), `/api/ops/summary` + Ops tab, `/health` + healthcheck, latency budgets from measurements (local p90 total 114.8 s, cloud 56.0 s, n = 5), invalid-key rotation fix, corrupt PDF -> 400, failure-path tests, CI workflow, `eval_gate.py` (first run PASS); 188 tests | User review; fill Gemini/Groq prices; decide merge order with `cloud-resume-mode`; Phase 5 |
| 2026-12-18 | Phase 3.5 (`cloud-resume-mode`): cloud eval (`run_gen_eval.py` v1/v2 x gemini/groq, `run_profile_eval.py`, tasks `eval_resume_profile`), rule pre-registered; v1@gemini qualified (halluc. 0.0065, 1.65 s median), v2@gemini failed injection (3/8), gemini profile missed the keep-rate rule; per-call `allow_cloud_resume_data`, `use_cloud` API param + UI checkbox, Groq blank-item schema fix; 154 tests | User review; decide whether to allow cloud profile extraction (needs a new rule) |
| 2026-12-18 | Phase 3 (`phase-3-grounded`): cited skill gap v2 (`services/resume/{citations,skill_gap}.py`, schema `SkillGapV2Out`), generation eval (`services/evals/generation.py`, `run_gen_eval.py`, 8 injection fixtures), cited UI, opt-in `SKILL_GAP_PROMPT=v2`; 141 tests. v2 rejected: injection 1/8, hallucination 0.192 vs 0.146, citation validity 0.7975, latency 3.4x | review; decide whether to keep v2 opt-in, shrink the output, or use a stronger model |
| 2026-12-18 | Phase 2.5 (`phase-2-retrieval`): cross-encoder rerank (`services/retrieval/rerank.py`, `bench_rerank.py`, `rerank_ce` system, opt-in `RESUME_RERANK=ce`, default off), 128 tests; REJECTED: nDCG@10 -0.079 [-0.128, -0.031] vs diversity_cap (n=52), rerank 50 pairs 3.05 s MPS / 15.9 s Docker CPU | review; remaining Phase 2 items (job chunking, filters, multi-query) |
| 2026-12-18 | Phase 2.2-2.4 (`phase-2-retrieval`): migration 005 (stored fts + GIN), `services/retrieval/{pipeline,hybrid,diversity,fulltext}.py`, `services/resume/seniority.py`, company-diversity metrics, 118 tests; hybrid_rrf (-0.105 nDCG@10) and seniority_adjust (-0.027) rejected, diversity_cap accepted (non-inferior, max company share 0.44 -> 0.20); product path uses cap 2 by default (`RESUME_*` env) | review; Phase 2 job chunking / rerank |
| 2026-12-18 | Phase 2.1 (`phase-2-retrieval`): harness upgrades (precision@10, judged@30, system registry, `--judge-missing`, `--compare baseline` with paired bootstrap), section-wise resume query (3 aggregators), 149 new labels; no variant beat the baseline on nDCG@10 (max -0.038, top2 -0.003, weighted -0.041), product path unchanged; 95 tests. Results in section 1 | q057-q060 + 2 Gemini-written personas still unjudged (Groq quota); review; Phase 2 experiment 2 (job chunking) |
| 2026-12-18 | Phase 1.c/1.d (`services/evals`, migration 004, `docs/guides/evaluation.md`): 60 synthetic personas (48 Groq gpt-oss-20b, 6 Gemini, 6 Ollama), pooled dense+lexical candidates, 3,300 LLM labels over 57 queries (56 fully judged; stopped on Groq/Gemini quota at q057, 3 queries unfinished), judge != generator, Label audit tab + agreement script, metrics/bootstrap, baseline (see section 1). 86 tests | User: grade the audit sample in the Label audit tab (662 pairs sampled; any prefix is stratified) then run `eval_agreement.py`; re-run `build judge` when quota resets to finish q057-q060; review -> merge; Phase 2 |
| 2026-12-18 | Phase 1.b: parser v2 (`services/resume/{redact,grounding,extract}.py`, `services/llm/untrusted.py`): redaction before every LLM call, delimited untrusted text, Ollama structured extraction (experience/projects/strengths/summary), deterministic grounding of skills/titles/orgs/bullets (and of skill-gap output), counts in trace + UI; rules fallback when the LLM fails; 75 tests. Details in `docs/guides/resume-pipeline.md` | 1.c eval set |
| 2026-12-18 | Phase 1.a: `services/llm` (Groq/Gemini/Ollama via one OpenAI-compatible client, task routing, PII guard, fallback, pydantic validation, Postgres cache + call log, migration 003); `gemini_provider` and `google-genai` removed; 60 tests. Resume tasks run on local Ollama only | 1.b parser v2 |
| 2026-12-18 | Phase 0.a/0.b: logging config, `resumes` + `resume_traces` (migration 002), deterministic parser v1 (sections, contact split out of embedding, lexicon skills, education, experience years), trace/get/delete endpoints, UI "Parsing details"; 41 tests. Real resume: 30 skills (was 0), 2.3 yrs, 2 degrees, 50.7% of tokens reach the model | 0.c review + merge |
| 2026-11-11 | Reviewed project state; discussed upgrade plan & gave feedback; created this file | User picks first phase + answers LLM budget |
| 2026-12-16 | Snapshot eval_v1; title-mode smoke eval; company-clustering check (see §1) | User review → merge; start Phase 1 |
| 2026-12-14 (pm) | Phase 0 built: 4 source adapters, normalization, dedup, freshness, pgvector + migrations, local embeddings, snapshots, KRaft Kafka, 33 tests; full ingestion run | Finish embeddings, snapshot v1, user review |
| 2026-12-14 | Gap analysis vs LLMOps flow; doc cleanup; found + reported leaked key; probed Greenhouse/Lever/Ashby APIs (~12K postings reachable); revised plan (multi-source ingestion, pgvector + embedding consistency in Phase 0, eval/live separation) | Discuss §6.3, then implement Phase 0 |
