"""The pre-registered gate rule (pure function over per-query metrics; no DB, no model)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend', 'scripts'))
import eval_gate  # noqa: E402

QIDS = [f"q{i}" for i in range(30)]


def pq(ndcg, share=0.2, judged=1.0):
    return {'ndcg@10': {q: ndcg(i) for i, q in enumerate(QIDS)}, 'recall@30': {q: 0.5 for q in QIDS},
            'mrr@10': {q: 0.9 for q in QIDS}, 'judged@10': {q: judged for q in QIDS},
            'max_company_share@10': {q: share for q in QIDS}}


BASE = pq(lambda i: 0.6 + 0.01 * (i % 5))


def test_identical_passes():
    r = eval_gate.evaluate(BASE, BASE, QIDS)
    assert r['passed'] and r['reasons'] == []


def test_consistent_ndcg_drop_fails():
    r = eval_gate.evaluate(BASE, pq(lambda i: 0.6 + 0.01 * (i % 5) - 0.03), QIDS)
    assert not r['passed'] and "nDCG@10" in r['reasons'][0]


def test_small_drop_within_tolerance_passes():
    assert eval_gate.evaluate(BASE, pq(lambda i: 0.6 + 0.01 * (i % 5) - 0.005), QIDS)['passed']


def test_noisy_drop_with_ci_straddling_zero_passes():
    # mean drop beyond 0.01 but wildly inconsistent per query: CI upper bound >= 0, so no fail
    cur = pq(lambda i: (0.6 + 0.01 * (i % 5)) + (-0.35 if i % 2 else 0.31))
    r = eval_gate.evaluate(BASE, cur, QIDS)
    assert r['metrics']['ndcg@10']['delta'] < -0.01 and r['passed']


def test_company_share_rise_fails():
    r = eval_gate.evaluate(BASE, pq(lambda i: 0.6 + 0.01 * (i % 5), share=0.30), QIDS)
    assert not r['passed'] and any("max_company_share" in x for x in r['reasons'])


def test_low_judged_coverage_fails():
    r = eval_gate.evaluate(BASE, pq(lambda i: 0.6 + 0.01 * (i % 5), judged=0.85), QIDS)
    assert not r['passed'] and any("judged@10" in x for x in r['reasons'])
