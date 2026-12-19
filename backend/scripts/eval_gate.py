#!/usr/bin/env python3
"""
Pre-merge retrieval regression gate (local; needs the eval_v1 snapshot and the local embedding model, so it is not run in CI).

  POSTGRES_HOST=localhost python backend/scripts/eval_gate.py                  # compare with gate_baseline.json, exit 0/1
  POSTGRES_HOST=localhost python backend/scripts/eval_gate.py --write-baseline # (re)create the baseline from the current pipeline

Runs the current product retrieval path (pipeline.config_from_env(): dense + diversity cap 2 by default) over the fully
judged eval_v1 queries, scored with the existing LLM labels (no LLM calls, nothing judged). Pre-registered rule
(docs/guides/evaluation.md, "Pre-merge retrieval gate"):
  FAIL if nDCG@10 mean difference < -0.01 AND the paired 95% bootstrap CI upper bound < 0
  FAIL if max_company_share@10 rises by more than 0.05
  FAIL if mean judged@10 coverage of the current rankings is below 0.90
  else PASS
Paired bootstrap over queries: 1000 resamples, seed 13.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
for p in (_ROOT, os.path.join(_ROOT, 'backend'), os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from services.evals import metrics, store  # noqa: E402

EVAL_SET = 'v1'
RESAMPLES, SEED = 1000, 13
NDCG_DROP, NDCG_METRIC = -0.01, 'ndcg@10'
SHARE_RISE, SHARE_METRIC = 0.05, 'max_company_share@10'
MIN_JUDGED = 0.90
GATE_METRICS = ('ndcg@10', 'recall@30', 'mrr@10', 'judged@10', 'max_company_share@10')
BASELINE_NAME = 'gate_baseline.json'


def evaluate(baseline_pq: dict, current_pq: dict, query_ids, resamples: int = RESAMPLES, seed: int = SEED) -> dict:
    """Pure function of per-query metrics ({metric: {query_id: value}}): applies the pre-registered rule."""
    cmp_ = metrics.compare_systems(current_pq, baseline_pq, query_ids, GATE_METRICS, resamples, seed)
    nd, share = cmp_[NDCG_METRIC], cmp_[SHARE_METRIC]
    judged_vals = [v for q, v in current_pq['judged@10'].items() if q in set(query_ids) and v is not None]
    judged = sum(judged_vals) / len(judged_vals) if judged_vals else float('nan')
    reasons = []
    if nd['delta'] < NDCG_DROP and nd['delta_ci95'][1] < 0:
        reasons.append(f"nDCG@10 dropped {nd['delta']:+.3f} (< {NDCG_DROP}) with paired 95% CI upper bound "
                       f"{nd['delta_ci95'][1]:+.3f} < 0")
    if share['delta'] > SHARE_RISE:
        reasons.append(f"max_company_share@10 rose {share['delta']:+.3f} (> {SHARE_RISE})")
    if not judged >= MIN_JUDGED:
        reasons.append(f"judged@10 coverage {judged:.3f} < {MIN_JUDGED}: cannot be measured reliably")
    return {'passed': not reasons, 'reasons': reasons, 'metrics': cmp_, 'judged@10_current': judged,
            'n_queries': len(list(query_ids))}


def print_table(result: dict) -> None:
    print(f"\nGate: current pipeline vs committed baseline on {result['n_queries']} queries "
          f"(paired bootstrap, {RESAMPLES} resamples, seed {SEED})")
    print(f"{'metric':<22}{'current':>9}{'baseline':>10}{'delta':>9}   95% CI of delta")
    for m, c in result['metrics'].items():
        print(f"{m:<22}{c['system_mean']:>9.3f}{c['baseline_mean']:>10.3f}{c['delta']:>+9.3f}   "
              f"[{c['delta_ci95'][0]:+.3f}, {c['delta_ci95'][1]:+.3f}]")
    print(f"\nrules: nDCG@10 delta < {NDCG_DROP} and CI upper < 0 | max_company_share@10 delta > {SHARE_RISE} | "
          f"judged@10 < {MIN_JUDGED}")
    print("RESULT: " + ("PASS" if result['passed'] else "FAIL"))
    for r in result['reasons']:
        print("  - " + r)


def current_run(schema: str):
    """(queries, labels, rankings, per_query metrics, retrieval config) for the product pipeline over eval_v1."""
    from run_eval import TOP_K, company_map
    from services.embeddings.provider import get_provider
    from services.resume.parser import parse_resume, render_for_embedding
    from services.retrieval import pipeline

    labels = store.load_labels(EVAL_SET, 'llm')
    pools_path = os.path.join(store.set_dir(EVAL_SET), 'pools.json')
    pools = json.load(open(pools_path)) if os.path.isfile(pools_path) else {}
    queries = [q for q in store.load_queries(EVAL_SET)
               if q['query_id'] in labels and all(u in labels[q['query_id']] for u in pools.get(q['query_id'], {}).get('pool', []))]
    labels = {q['query_id']: labels[q['query_id']] for q in queries}
    cfg = pipeline.config_from_env()
    provider = get_provider()
    rankings = {}
    for q in queries:
        doc = parse_resume(q['resume_text'])
        vec = provider.embed_query(render_for_embedding(doc))
        rankings[q['query_id']] = [j['id'] for j in pipeline.retrieve(vec, doc, cfg, limit=TOP_K, schema=schema)]
    companies = company_map(schema, {u for r in rankings.values() for u in r})
    return queries, labels, rankings, metrics.per_query_metrics(rankings, labels, companies), cfg, provider.model_id


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--write-baseline', action='store_true', help='write gate_baseline.json from the current pipeline and exit 0')
    ap.add_argument('--baseline', default=None, help='path to the baseline file (default: results/gate_baseline.json)')
    args = ap.parse_args()
    out_dir = os.path.join(store.set_dir(EVAL_SET), 'results')
    path = args.baseline or os.path.join(out_dir, BASELINE_NAME)

    schema = store.snapshot_schema(EVAL_SET)
    queries, labels, rankings, per_query, cfg, model_id = current_run(schema)
    if not queries:
        print("no judged queries in eval_v1")
        return 1
    ids = [q['query_id'] for q in queries]
    meta = {'retrieval_config': cfg.describe(), 'embedding_model_id': model_id, 'eval_set': EVAL_SET,
            'n_queries': len(ids), 'label_source': 'llm'}

    if args.write_baseline:
        doc = {**meta, 'created_at': datetime.now(timezone.utc).isoformat(),
               'note': 'Per-query metrics of the product pipeline (dense + diversity cap 2) on eval_v1 with the LLM labels at this time. '
                       'Regenerate with eval_gate.py --write-baseline only for an accepted, intentional change.',
               'bootstrap': {'resamples': RESAMPLES, 'seed': SEED},
               'summary': {m: sum(v for v in per_query[m].values() if v is not None) / max(1, len([v for v in per_query[m].values() if v is not None]))
                           for m in GATE_METRICS},
               'per_query': {m: per_query[m] for m in GATE_METRICS}, 'rankings': {q: r[:10] for q, r in rankings.items()}}
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(doc, f, indent=1)
            f.write('\n')
        print(f"wrote {path} ({len(ids)} queries); summary {json.dumps({k: round(v, 3) for k, v in doc['summary'].items()})}")
        return 0

    if not os.path.isfile(path):
        print(f"no baseline at {path}; run with --write-baseline first")
        return 1
    base = json.load(open(path))
    if base.get('embedding_model_id') != model_id:
        print(f"note: embedding model differs from the baseline ({base.get('embedding_model_id')} vs {model_id})")
    if base.get('retrieval_config') != cfg.describe():
        print(f"note: retrieval config differs from the baseline: {base.get('retrieval_config')} vs {cfg.describe()}")
    common = [q for q in ids if q in base['per_query']['ndcg@10']]
    if len(common) < len(ids):
        print(f"note: {len(ids) - len(common)} queries are not in the baseline and are skipped")
    result = evaluate(base['per_query'], per_query, common)
    print_table(result)
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
