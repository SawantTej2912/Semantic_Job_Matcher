#!/usr/bin/env python3
"""
Calibrate the judge rubric against the user's blind audit (synthetic personas only, so cloud judging is allowed).

  POSTGRES_HOST=localhost python backend/scripts/rubric_calibration.py --rubric v2 [--model gemini-3.1-flash-lite]

Judges the frozen audited pairs (backend/data/eval/v1/audit_pairs.json) with the given rubric and compares the grades with the
user's, next to the stored v1 LLM grades on the SAME pairs. Nothing is written to eval_labels (v1 labels stay untouched);
the result goes to backend/data/eval/v1/results/rubric_<rubric>_calibration.json. A pair is skipped when the only judge allowed for it
would be the generator's own provider (no self-judging).
Adoption rule (pre-registered in docs/guides/evaluation.md): adopt rubric v2 for a future label set if QWK improves by >= 0.05
and within-1 agreement does not drop by more than 0.02.
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
for p in (_ROOT, os.path.join(_ROOT, 'backend')):
    if p not in sys.path:
        sys.path.insert(0, p)

from services.evals import audit, judge, pooling, store  # noqa: E402


def compare(human, v1, v2):
    """Agreement of v1 and v2 grades with the human grades, on the same pairs; plus the count of 3s."""
    out = {}
    for name, g in (('v1', v1), ('v2', v2)):
        a = audit.agreement(human, g)
        a['grade3_llm'] = sum(1 for x in g if x == 3)
        a['grade3_human'] = sum(1 for x in human if x == 3)
        out[name] = a
    d = {'qwk': (out['v2']['weighted_kappa_quadratic'] or 0) - (out['v1']['weighted_kappa_quadratic'] or 0),
         'within_1': out['v2']['within_1'] - out['v1']['within_1'], 'exact': out['v2']['exact'] - out['v1']['exact']}
    out['delta_v2_minus_v1'] = d
    out['adopt_rule'] = {'qwk_gain_at_least_0.05': d['qwk'] >= 0.05, 'within_1_drop_at_most_0.02': d['within_1'] >= -0.02}
    out['adopt_rule']['adopt_v2'] = all(out['adopt_rule'].values())
    return out


def main():
    os.environ.setdefault('LLM_EVAL_MODE', 'true')
    ap = argparse.ArgumentParser()
    ap.add_argument('--eval-set', default='v1')
    ap.add_argument('--rubric', default='v2', choices=sorted(judge.RUBRICS))
    ap.add_argument('--model', default='gemini-3.1-flash-lite', help='GEMINI_MODEL for the judge')
    ap.add_argument('--sleep', type=float, default=2.0)
    ap.add_argument('--retries', type=int, default=6)
    ap.add_argument('--backoff', type=float, default=20.0)
    args = ap.parse_args()
    os.environ['GEMINI_MODEL'] = args.model

    schema = store.snapshot_schema(args.eval_set)
    frozen = json.load(open(audit.frozen_audit_path(args.eval_set), encoding='utf-8'))['pairs']
    human = {(q, u): g for q, u, g in frozen}
    llm = store.load_labels(args.eval_set, 'llm')
    queries = {q['query_id']: q for q in store.load_queries(args.eval_set)}
    by_q = defaultdict(list)
    skipped = []
    for (q, u) in human:
        if not judge.judge_chain((queries[q].get('generator') or {}).get('provider')) or \
                'gemini' not in judge.judge_chain((queries[q].get('generator') or {}).get('provider')):
            skipped.append((q, u))  # generator is gemini: the only allowed judge here would be the generator itself
        else:
            by_q[q].append(u)
    new = {}
    from services.llm import LLMUnavailableError
    for q, uids in sorted(by_q.items()):
        chain = ['gemini']
        jobs_by_uid = pooling.fetch_jobs(uids, schema)
        for batch in judge.pending_batches(uids, set(), seed_key=q):
            jobs = [jobs_by_uid[u] for u in batch if u in jobs_by_uid]
            for attempt in range(args.retries + 1):
                try:
                    labels, prov, model = judge.judge_batch(queries[q]['resume_text'], jobs, chain, rubric=args.rubric)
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
        print(f"{q}: {sum(1 for u in uids if (q, u) in new)}/{len(uids)}", flush=True)
    pairs = [p for p in human if p in new]
    h = [human[p] for p in pairs]
    v1 = [llm[p[0]][p[1]] for p in pairs]
    v2 = [new[p] for p in pairs]
    res = {'eval_set': args.eval_set, 'rubric': args.rubric, 'judge_model': args.model,
           'pairs_audited': len(human), 'pairs_compared': len(pairs), 'skipped_generator_is_judge': len(skipped),
           'skipped_not_judged_other': len(human) - len(skipped) - len(pairs),
           'comparison': compare(h, v1, v2), 'v2_grades': [[q, u, new[(q, u)]] for q, u in sorted(pairs)]}
    path = os.path.join(store.set_dir(args.eval_set), 'results', f'rubric_{args.rubric}_calibration.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(res, f, indent=2)
    c = res['comparison']
    print(f"compared {len(pairs)} of {len(human)} audited pairs ({len(skipped)} skipped: generator is gemini)")
    for k in ('v1', 'v2'):
        a = c[k]
        print(f"{k}: QWK {a['weighted_kappa_quadratic']:.3f} exact {a['exact']:.3f} within1 {a['within_1']:.3f} "
              f"3s {a['grade3_llm']} (human {a['grade3_human']})")
    print('delta', {k: round(v, 3) for k, v in c['delta_v2_minus_v1'].items()}, c['adopt_rule'])
    print(f"wrote {path}")


if __name__ == '__main__':
    main()
