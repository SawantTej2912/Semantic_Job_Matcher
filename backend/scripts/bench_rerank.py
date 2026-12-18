#!/usr/bin/env python3
"""
Latency of the cross-encoder rerank step (text fetch + pair construction + scoring) over synthetic eval queries.

  python backend/scripts/bench_rerank.py --eval-set v1 --topk 50 --n 12      (device from RERANK_DEVICE)
Prints median / p90 / max seconds per query. Dense search and embedding are not included (they are timed separately).
"""
import argparse
import json
import os
import statistics
import sys
import time

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
for p in (_ROOT, os.path.join(_ROOT, 'backend')):
    if p not in sys.path:
        sys.path.insert(0, p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--eval-set', default='v1')
    ap.add_argument('--topk', type=int, default=50)
    ap.add_argument('--n', type=int, default=12)
    ap.add_argument('--warmup', type=int, default=1)
    args = ap.parse_args()
    from app.services.vector_search import search_similar_jobs
    from services.embeddings.provider import get_provider
    from services.evals import store
    from services.resume.parser import parse_resume, render_for_embedding
    from services.retrieval import rerank

    schema = store.snapshot_schema(args.eval_set)
    queries = store.load_queries(args.eval_set)[:args.n + args.warmup]
    prov = rerank.get_reranker()
    times = []
    for i, q in enumerate(queries):
        doc = parse_resume(q['resume_text'])
        text = render_for_embedding(doc)
        jobs = search_similar_jobs(get_provider().embed_query(text), limit=100, schema=schema)
        t0 = time.perf_counter()
        rerank.rerank_jobs(jobs, text, schema, args.topk, provider=prov)
        dt = time.perf_counter() - t0
        if i >= args.warmup:
            times.append(dt)
    times.sort()
    p90 = times[min(len(times) - 1, int(round(0.9 * (len(times) - 1))))] if len(times) > 1 else times[0]
    out = {'device': prov.device, 'topk': args.topk, 'n_queries': len(times), 'warmup_discarded': args.warmup,
           'median_s': statistics.median(times), 'p90_s': p90, 'max_s': times[-1], 'all_s': [round(t, 3) for t in times]}
    print(json.dumps(out))


if __name__ == '__main__':
    main()
