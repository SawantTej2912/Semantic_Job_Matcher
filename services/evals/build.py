"""
Build the eval set.

  python -m services.evals.build generate --eval-set v1 [--n 60] [--seed 13]
  python -m services.evals.build judge    --eval-set v1 [--sleep 3] [--limit-queries N]
  python -m services.evals.build export   --eval-set v1
  python -m services.evals.build import   --eval-set v1      # load committed JSONL into Postgres
  python -m services.evals.build status   --eval-set v1

Run from the host with POSTGRES_HOST=localhost and API keys in the environment. All steps are resumable.
"""
import argparse
import json
import logging
import os
import sys
import time
from collections import Counter

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
for p in (_ROOT, os.path.join(_ROOT, 'backend')):
    if p not in sys.path:
        sys.path.insert(0, p)

from services.evals import judge, personas, pooling, store  # noqa: E402


def cmd_generate(args):
    from services.llm import LLMUnavailableError
    plan = personas.build_plan(args.n, args.seed)
    have = {q['query_id'] for q in store.load_queries(args.eval_set)}
    for p in plan:
        if p['query_id'] in have:
            continue
        try:
            out = personas.generate_resume(p)
        except LLMUnavailableError as e:
            print(f"STOP at {p['query_id']}: {e}")
            break
        except ValueError as e:
            print(f"skip {e}")
            continue
        store.save_query(args.eval_set, p['query_id'], p, out['resume_text'],
                         {'provider': out['provider'], 'model': out['model']})
        print(f"{p['query_id']} {p['family']}/{p['seniority']} via {out['provider']}:{out['model']}", flush=True)
        time.sleep(args.sleep)
    print(f"{len(store.load_queries(args.eval_set))}/{len(plan)} personas stored")


def cmd_judge(args):
    if args.rubric != 'v1' and args.eval_set == 'v1':
        raise SystemExit("eval set v1 is frozen on rubric v1; rubric v2 labels belong to a future label set (never mixed into v1). "
                         "Use backend/scripts/rubric_calibration.py to compare rubrics on the audited pairs.")
    schema = store.snapshot_schema(args.eval_set)
    queries = store.load_queries(args.eval_set)
    if args.limit_queries:
        queries = queries[:args.limit_queries]
    pools_path = os.path.join(store.set_dir(args.eval_set), 'pools.json')
    cached = json.load(open(pools_path)) if os.path.isfile(pools_path) and not args.refresh_pools else {}
    changed = False
    for q in queries:
        if q['query_id'] not in cached:
            cached[q['query_id']] = pooling.pool_for_query(q, args.eval_set)
            changed = True
            print(f"{q['query_id']}: pool={len(cached[q['query_id']]['pool'])}", flush=True)
    if changed:
        with open(pools_path, 'w') as f:
            json.dump(cached, f)
    pools = {q['query_id']: cached[q['query_id']]['pool'] for q in queries}
    judged = store.judged_pairs(args.eval_set)
    t0 = time.time()
    stats = judge.run_judging(
        queries, pools, fetch_jobs=lambda uids: pooling.fetch_jobs(uids, schema), judged=judged,
        add_labels=lambda qid, labels: store.add_labels(args.eval_set, qid, labels), sleep=args.sleep,
        retries=args.retries, backoff=args.backoff, log=lambda m: print(m, flush=True), rubric=args.rubric)
    stats['wall_s'] = round(time.time() - t0)
    print(json.dumps(stats))


def cmd_status(args):
    queries = store.load_queries(args.eval_set)
    labels = store.load_labels(args.eval_set)
    print(f"queries={len(queries)} judged_queries={len(labels)} llm_labels={sum(len(v) for v in labels.values())}")
    print('generators', Counter((q['generator'] or {}).get('model') for q in queries))
    print('families', Counter(q['persona']['family'] for q in queries))
    print('seniority', Counter(q['persona']['seniority'] for q in queries))
    print('grades', sorted(Counter(g for v in labels.values() for g in v.values()).items()))


def main():
    os.environ.setdefault('LLM_EVAL_MODE', 'true')  # enables eval_* LLM tasks (synthetic data only)
    logging.basicConfig(level=os.getenv('LOG_LEVEL', 'WARNING'))
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('generate', 'judge', 'export', 'import', 'status'):
        sp = sub.add_parser(name)
        sp.add_argument('--eval-set', default='v1')
        if name == 'generate':
            sp.add_argument('--n', type=int, default=60)
            sp.add_argument('--seed', type=int, default=13)
            sp.add_argument('--sleep', type=float, default=1.0)
        if name == 'judge':
            sp.add_argument('--sleep', type=float, default=3.0)
            sp.add_argument('--limit-queries', type=int, default=0)
            sp.add_argument('--retries', type=int, default=8)
            sp.add_argument('--backoff', type=float, default=20.0)
            sp.add_argument('--refresh-pools', action='store_true')
            sp.add_argument('--rubric', default='v1', choices=sorted(judge.RUBRICS),
                            help='grading rubric in the judge prompt (default v1; v2 = stricter grade 3, not for eval set v1)')
    args = ap.parse_args()
    if args.cmd == 'export':
        print(f"exported {store.export_queries(args.eval_set)} queries, {store.export_labels(args.eval_set)} labels, "
              f"{store.export_human_labels(args.eval_set)} human labels")
    elif args.cmd == 'import':
        print("imported queries/labels:", store.import_jsonl(args.eval_set))
    else:
        {'generate': cmd_generate, 'judge': cmd_judge, 'status': cmd_status}[args.cmd](args)


if __name__ == '__main__':
    main()
