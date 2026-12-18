#!/usr/bin/env python3
"""
Run a retrieval system against a labelled eval set and write metrics with bootstrap CIs.

  POSTGRES_HOST=localhost python backend/scripts/run_eval.py --eval-set v1 --system baseline
  ... --system sections_max --judge-missing --compare baseline

System 'baseline' = current resume retrieval, deterministic (no LLM):
  parse_resume(text) -> render_for_embedding(doc) -> get_provider().embed_query -> search_similar_jobs(schema=eval_v1)
Systems sections_* embed each resume section separately (services/retrieval/resume_query.py).
Labels are the LLM labels (label_source='llm'). Output: backend/data/eval/<set>/results/<system>.json
--judge-missing judges the system's unlabelled top-10 first; --compare baseline writes <system>_vs_baseline.json
(baseline re-scored from its stored rankings under the current labels, so both systems see the same label set).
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


def _sections_ranking(mode: str):
    def run(resume_text: str, schema: str) -> list:
        from services.resume.parser import parse_resume
        from services.retrieval import resume_query
        doc = parse_resume(resume_text)
        vectors, weights, _ = resume_query.embed_sections(doc)
        if not vectors:
            return baseline_ranking(resume_text, schema)
        return resume_query.rank_jobs(mode, vectors, weights, schema, TOP_K)
    return run


# name -> fn(resume_text, schema) -> ranked job_uids (top 30). Add new systems here.
SYSTEMS = {'baseline': baseline_ranking,
           'sections_max': _sections_ranking('sections_max'),
           'sections_top2': _sections_ranking('sections_top2'),
           'sections_weighted': _sections_ranking('sections_weighted')}
COMPARE_METRICS = ('ndcg@10', 'recall@30', 'precision@10', 'mrr@10', 'recall@10', 'judged@10', 'judged@30')
JUDGE_MODEL = 'gemini-3.1-flash-lite'  # most v1 labels (87%) came from this model; keeps new labels consistent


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


def judge_missing(eval_set, schema, queries, rankings, labels, args):
    """Judge the system's unlabelled top-10 pairs with the existing judge; resumable, stops cleanly on quota."""
    from services.evals import judge, pooling
    pending = judge.unjudged_top(rankings, {q: set(v) for q, v in labels.items()}, k=10)
    n = sum(len(v) for v in pending.values())
    print(f"judge-missing: {n} unjudged top-10 pairs over {len(pending)} queries", flush=True)
    if not n:
        return {'pairs_pending': 0, 'labels': 0, 'stopped': None}
    os.environ['GEMINI_MODEL'] = args.judge_model
    judged = store.judged_pairs(eval_set)
    stats = {'batches': 0, 'labels': 0, 'stopped': None, 'queries_unjudgeable': []}
    for q in queries:
        qid = q['query_id']
        if qid not in pending:
            continue
        chain = judge.judge_chain((q.get('generator') or {}).get('provider'))
        st = judge.run_judging(
            [q], pending, fetch_jobs=lambda uids: pooling.fetch_jobs(uids, schema), judged=judged,
            add_labels=lambda qid_, ls: store.add_labels(eval_set, qid_, ls), sleep=args.sleep,
            retries=args.retries, backoff=args.backoff, log=lambda m: print(m, flush=True))
        stats['batches'] += st['batches']
        stats['labels'] += st['labels']
        if st['stopped']:
            if 'gemini' in chain:  # the main judge is out of quota: stop; the rest stays unjudged
                stats['stopped'] = st['stopped']
                break
            stats['queries_unjudgeable'].append(qid)  # only an exhausted fallback is allowed for this query: skip it
    stats['pairs_pending'] = n
    print(json.dumps(stats), flush=True)
    return stats


def _group_ids(queries, key):
    groups = defaultdict(list)
    for q in queries:
        groups[q['persona'][key]].append(q['query_id'])
    return groups


def compare_to_baseline(args, result, queries, labels, per_query, out_dir):
    bpath = os.path.join(out_dir, 'baseline.json')
    base = json.load(open(bpath))
    if base.get('rankings') is None:
        sys.exit("baseline.json has no stored rankings; run --system baseline first")
    # Re-score the baseline's stored rankings under the CURRENT labels so both systems see the same label set.
    bq = {q: r for q, r in base['rankings'].items() if q in labels}
    base_pq = metrics.per_query_metrics(bq, labels)
    ids = [q['query_id'] for q in queries if q['query_id'] in bq
           and per_query['judged@10'][q['query_id']] == 1.0 and base_pq['judged@10'][q['query_id']] == 1.0]
    cmp_ = metrics.compare_systems(per_query, base_pq, ids, COMPARE_METRICS, args.resamples, args.seed)
    kept = [q for q in queries if q['query_id'] in set(ids)]
    deltas = {key: metrics.mean_delta_by_group(per_query, base_pq, _group_ids(kept, key), COMPARE_METRICS[:4])
              for key in ('seniority', 'family')}
    jat = lambda k: sum(per_query[k].values()) / len(per_query[k])
    out = {'system': args.system, 'baseline': 'baseline', 'eval_set': args.eval_set, 'n_queries_compared': len(ids),
           'n_queries_scored': len(queries),
           'excluded_not_fully_judged_at_10': [q['query_id'] for q in queries if q['query_id'] not in set(ids)],
           'judged@10_system_mean': jat('judged@10'), 'judged@30_system_mean': jat('judged@30'),
           'bootstrap': {'resamples': args.resamples, 'seed': args.seed}, 'metrics': cmp_,
           'by_seniority_delta': deltas['seniority'], 'by_family_delta': deltas['family'],
           'created_at': datetime.now(timezone.utc).isoformat(), 'git_commit': _git('rev-parse', '--short', 'HEAD')}
    path = os.path.join(out_dir, f'{args.system}_vs_baseline.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=2)
    print(f"\n{args.system} vs baseline on {len(ids)} queries (paired bootstrap, {args.resamples} resamples, seed {args.seed}):")
    print(f"{'metric':<14}{'system':>8}{'baseline':>10}{'delta':>9}   95% CI of delta")
    for m, c in cmp_.items():
        print(f"{m:<14}{c['system_mean']:>8.3f}{c['baseline_mean']:>10.3f}{c['delta']:>+9.3f}   [{c['delta_ci95'][0]:+.3f}, {c['delta_ci95'][1]:+.3f}]")
    print("\nBy seniority (mean delta, means only):")
    for g, v in deltas['seniority'].items():
        f = lambda x: '  -  ' if x is None else f"{x:+.3f}"
        print(f"  {g:<10} n={v['n_queries']:<3}" + ' '.join(f"{m}={f(v[m])}" for m in COMPARE_METRICS[:4]))
    print(f"wrote {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--eval-set', default='v1')
    ap.add_argument('--system', default='baseline', choices=sorted(SYSTEMS))
    ap.add_argument('--resamples', type=int, default=1000)
    ap.add_argument('--seed', type=int, default=13)
    ap.add_argument('--judge-missing', action='store_true', help="judge this system's unlabelled top-10 before scoring")
    ap.add_argument('--judge-model', default=JUDGE_MODEL, help='GEMINI_MODEL used for --judge-missing')
    ap.add_argument('--sleep', type=float, default=3.0)
    ap.add_argument('--retries', type=int, default=8)
    ap.add_argument('--backoff', type=float, default=20.0)
    ap.add_argument('--compare', choices=['baseline'], help='compare against the baseline on queries fully judged for both')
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
    judging = None
    if args.judge_missing:
        judging = judge_missing(args.eval_set, schema, queries, rankings, labels, args)
        labels = store.load_labels(args.eval_set, 'llm')
        labels = {q['query_id']: labels[q['query_id']] for q in queries}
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
        'judge_missing': judging,
        'rankings': rankings,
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
    if args.compare:
        compare_to_baseline(args, result, queries, labels, per_query, out_dir)


if __name__ == '__main__':
    main()
