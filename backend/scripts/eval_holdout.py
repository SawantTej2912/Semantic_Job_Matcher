#!/usr/bin/env python3
"""
Rubric v2 holdout check (synthetic personas only, so cloud judging is allowed).

  POSTGRES_HOST=localhost python backend/scripts/eval_holdout.py [--model gemini-3.1-flash-lite]

Needs all 50 user_holdout labels (graded in the "Label audit" tab, "Holdout check (50)"); refuses otherwise, before any LLM call.
Judges the 50 frozen pairs (backend/data/eval/v1/holdout_pairs.json) with rubric v2 (gemini, eval mode); v1 grades are the stored
LLM labels. Nothing is written to eval_labels. Rule (pre-registered in docs/guides/evaluation.md, "Holdout check"): adopt rubric v2 for
label set v2 if QWK(v2 vs user) - QWK(v1 vs user) >= 0.05 and within-1 agreement does not drop by more than 0.02; otherwise keep v1.
Result: backend/data/eval/v1/results/rubric_v2_holdout.json
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
for p in (_ROOT, os.path.join(_ROOT, 'backend'), os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from services.evals import audit, store  # noqa: E402

EPS = 1e-9


def holdout_grades(eval_set: str):
    """({pair: user grade} for the frozen holdout pairs, the frozen list)."""
    frozen = audit.holdout_list(eval_set)
    human = store.load_labels(eval_set, 'human', audit.HOLDOUT_LABELER)
    return {p: human[p[0]][p[1]] for p in frozen if p[1] in human.get(p[0], {})}, frozen


def require_complete(eval_set: str):
    graded, frozen = holdout_grades(eval_set)
    if len(frozen) != audit.HOLDOUT_N:
        sys.exit(f"REFUSED: the frozen holdout has {len(frozen)} pairs, expected {audit.HOLDOUT_N}")
    if len(graded) < len(frozen):
        sys.exit(f"REFUSED: {len(graded)} of {len(frozen)} holdout pairs are graded (labeler {audit.HOLDOUT_LABELER}); "
                 f"grade the rest in the Label audit tab first.")
    return graded, frozen


def rule(c: dict) -> dict:
    d = c['delta_v2_minus_v1']
    r = {'qwk_gain_at_least_0.05': d['qwk'] >= 0.05 - EPS, 'within_1_drop_at_most_0.02': d['within_1'] >= -0.02 - EPS}
    r['adopt_v2'] = all(r.values())
    return r


def main():
    os.environ.setdefault('LLM_EVAL_MODE', 'true')
    ap = argparse.ArgumentParser()
    ap.add_argument('--eval-set', default='v1')
    ap.add_argument('--model', default='gemini-3.1-flash-lite')
    ap.add_argument('--sleep', type=float, default=2.0)
    ap.add_argument('--retries', type=int, default=6)
    ap.add_argument('--backoff', type=float, default=20.0)
    args = ap.parse_args()
    graded, _ = require_complete(args.eval_set)  # refuses before anything else happens
    os.environ['GEMINI_MODEL'] = args.model

    from services.evals import judge, pooling
    from services.llm import LLMUnavailableError
    from rubric_calibration import compare
    schema = store.snapshot_schema(args.eval_set)
    llm = store.load_labels(args.eval_set, 'llm')
    queries = {q['query_id']: q for q in store.load_queries(args.eval_set)}
    by_q = defaultdict(list)
    for q, u in graded:
        by_q[q].append(u)
    new = {}
    for q, uids in sorted(by_q.items()):
        jobs_by_uid = pooling.fetch_jobs(uids, schema)
        for batch in judge.pending_batches(uids, set(), seed_key=q):
            jobs = [jobs_by_uid[u] for u in batch if u in jobs_by_uid]
            for attempt in range(args.retries + 1):
                try:
                    labels, _, _ = judge.judge_batch(queries[q]['resume_text'], jobs, ['gemini'], rubric='v2')
                    for l in labels:
                        new[(q, l['job_uid'])] = l['grade']
                    break
                except LLMUnavailableError as e:
                    if attempt == args.retries:
                        sys.exit(f"STOP {q}: {type(e).__name__}")
                    time.sleep(args.backoff * (attempt + 1))
                except judge.BatchValidationError as e:
                    print(f"{q}: batch skipped: {e}")
                    break
            time.sleep(args.sleep)
    pairs = [p for p in graded if p in new]
    if len(pairs) < len(graded):
        print(f"WARNING: only {len(pairs)} of {len(graded)} pairs got a v2 grade; the rule needs all {len(graded)}")
    h = [graded[p] for p in pairs]
    c = compare(h, [llm[q][u] for q, u in pairs], [new[p] for p in pairs])
    c['adopt_rule'] = rule(c)
    c['adopt_rule']['complete'] = len(pairs) == len(graded)
    res = {'eval_set': args.eval_set, 'judge_model': args.model, 'pairs': len(pairs), 'comparison': c,
           'v2_grades': [[q, u, new[(q, u)]] for q, u in pairs]}
    path = os.path.join(store.set_dir(args.eval_set), 'results', 'rubric_v2_holdout.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(res, f, indent=2)
    print(f"{'rubric':8} {'QWK':>6} {'exact':>6} {'+-1':>6} {'3s':>4} {'user 3s':>8}")
    for k in ('v1', 'v2'):
        a = c[k]
        print(f"{k:8} {a['weighted_kappa_quadratic']:6.3f} {a['exact']:6.3f} {a['within_1']:6.3f} {a['grade3_llm']:4d} {a['grade3_human']:8d}")
    print('delta (v2 - v1)', {k: round(v, 3) for k, v in c['delta_v2_minus_v1'].items()})
    print('rule', c['adopt_rule'], '->', 'ADOPT rubric v2 for label set v2' if c['adopt_rule']['adopt_v2'] and c['adopt_rule']['complete']
          else 'KEEP v1')
    print(f"wrote {path}")


if __name__ == '__main__':
    main()
