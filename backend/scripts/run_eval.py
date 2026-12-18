#!/usr/bin/env python3
"""
Run a retrieval system against a labelled eval set and write metrics with bootstrap CIs.

  POSTGRES_HOST=localhost python backend/scripts/run_eval.py --eval-set v1 --system baseline

System 'baseline' = current resume retrieval, deterministic (no LLM):
  parse_resume(text) -> render_for_embedding(doc) -> get_provider().embed_query -> search_similar_jobs(schema=eval_v1)
Labels are the LLM labels (label_source='llm'). Output: backend/data/eval/<set>/results/<system>.json
"""
import argparse
import json
import os
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
for p in (_ROOT, os.path.join(_ROOT, 'backend')):
    if p not in sys.path:
        sys.path.insert(0, p)

from services.evals import metrics, store  # noqa: E402

TOP_K = 30


def baseline_ranking(resume_text: str, schema: str) -> list:
    from app.services.vector_search import search_similar_jobs
    from services.embeddings.provider import get_provider
    from services.resume.parser import parse_resume, render_for_embedding
    doc = parse_resume(resume_text)
    vec = get_provider().embed_query(render_for_embedding(doc))
    return [j['id'] for j in search_similar_jobs(vec, limit=TOP_K, schema=schema)]


SYSTEMS = {'baseline': baseline_ranking}


def _git(*args) -> str:
    try:
        return subprocess.check_output(['git', *args], cwd=_ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return 'unknown'


def slice_means(per_query, queries, key):
    groups = defaultdict(list)
    for q in queries:
        groups[q['persona'][key]].append(q['query_id'])
    out = {}
    for g, qids in sorted(groups.items()):
        out[g] = {'n_queries': len(qids)}
        for m in ('ndcg@10', 'recall@10', 'mrr@10'):
            vals = [per_query[m][q] for q in qids if per_query[m].get(q) is not None]
            out[g][m] = sum(vals) / len(vals) if vals else None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--eval-set', default='v1')
    ap.add_argument('--system', default='baseline', choices=sorted(SYSTEMS))
    ap.add_argument('--resamples', type=int, default=1000)
    ap.add_argument('--seed', type=int, default=13)
    args = ap.parse_args()

    from services.db.postgres import connection
    from services.embeddings.provider import get_provider
    from services.resume.parser import PARSER_VERSION

    schema = store.snapshot_schema(args.eval_set)
    labels = store.load_labels(args.eval_set, 'llm')
    pools_path = os.path.join(store.set_dir(args.eval_set), 'pools.json')
    pools = json.load(open(pools_path)) if os.path.isfile(pools_path) else {}
    # Only fully judged queries: a partially judged pool would bias recall/nDCG downward.
    queries = [q for q in store.load_queries(args.eval_set)
               if q['query_id'] in labels and all(u in labels[q['query_id']] for u in pools.get(q['query_id'], {}).get('pool', []))]
    labels = {q['query_id']: labels[q['query_id']] for q in queries}
    if not queries:
        sys.exit("no judged queries; run services.evals.build judge first")

    rankings = {q['query_id']: SYSTEMS[args.system](q['resume_text'], schema) for q in queries}
    per_query = metrics.per_query_metrics(rankings, labels)
    summary = metrics.summarize(per_query, args.resamples, args.seed)

    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT manifest FROM {schema}.manifest")
        manifest = cur.fetchone()[0]
    result = {
        'eval_set': args.eval_set, 'system': args.system,
        'created_at': datetime.now(timezone.utc).isoformat(),
        'n_queries': len(queries), 'n_labels': sum(len(labels[q['query_id']]) for q in queries),
        'label_source': 'llm (human audit pending unless noted in docs)',
        'metrics': summary,
        'by_seniority': slice_means(per_query, queries, 'seniority'),
        'by_family': slice_means(per_query, queries, 'family'),
        'per_query': {m: v for m, v in per_query.items()},
        'config': {
            'embedding_model_id': get_provider().model_id, 'parser_version': PARSER_VERSION,
            'top_k': TOP_K, 'bootstrap_resamples': args.resamples, 'bootstrap_seed': args.seed,
            'snapshot': {k: manifest.get(k) for k in ('schema', 'created_at', 'cap_per_company', 'sample_seed',
                                                      'postings_searchable', 'companies')},
            'git_commit': _git('rev-parse', '--short', 'HEAD'), 'git_dirty': bool(_git('status', '--porcelain')),
        },
    }
    out_dir = os.path.join(store.set_dir(args.eval_set), 'results')
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f'{args.system}.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2)

    print(f"{args.system} on {args.eval_set}: {result['n_queries']} queries, {result['n_labels']} LLM labels")
    print(f"{'metric':<11}{'mean':>8}   95% CI          n")
    for m, s in summary.items():
        print(f"{m:<11}{s['mean']:>8.3f}   [{s['ci95'][0]:.3f}, {s['ci95'][1]:.3f}]  {s['n_queries']}")
    for title, key in (('seniority', 'by_seniority'), ('role family', 'by_family')):
        print(f"\nBy {title} (means only; small n):")
        for g, v in result[key].items():
            f = lambda x: '  -  ' if x is None else f"{x:.3f}"
            print(f"  {g:<18} n={v['n_queries']:<3} nDCG@10={f(v['ndcg@10'])} R@10={f(v['recall@10'])} MRR@10={f(v['mrr@10'])}")
    print(f"\nwrote {path}")


if __name__ == '__main__':
    main()
