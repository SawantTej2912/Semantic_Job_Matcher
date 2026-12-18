import math
import types

import pytest

from services.evals import audit, judge, metrics, personas


# ---- metrics (hand computed) ----------------------------------------------------------------

def test_ndcg_hand_computed():
    labels = {'a': 3, 'b': 2, 'c': 0, 'd': 1}
    ranking = ['b', 'c', 'a']  # gains 3, 0, 7
    dcg = 3 / math.log2(2) + 0 + 7 / math.log2(4)
    ideal = 7 / math.log2(2) + 3 / math.log2(3) + 1 / math.log2(4)
    assert metrics.ndcg_at_k(ranking, labels, 10) == pytest.approx(dcg / ideal)
    assert metrics.ndcg_at_k(['a', 'b', 'd'], labels, 3) <= 1.0
    assert metrics.ndcg_at_k(['a', 'b', 'd', 'c'], labels, 10) == pytest.approx(
        (7 + 3 / math.log2(3) + 1 / math.log2(4) + 0) / ideal)
    assert metrics.ndcg_at_k(['a'], {'a': 0}, 10) is None


def test_recall_mrr_judged():
    labels = {'a': 3, 'b': 2, 'c': 1, 'd': 0, 'e': 2}  # relevant: a, b, e
    ranking = ['x', 'c', 'b', 'y', 'a']  # x, y unjudged
    assert metrics.recall_at_k(ranking, labels, 3) == pytest.approx(1 / 3)
    assert metrics.recall_at_k(ranking, labels, 5) == pytest.approx(2 / 3)
    assert metrics.mrr_at_k(ranking, labels, 10) == pytest.approx(1 / 3)
    assert metrics.mrr_at_k(['x', 'c'], labels, 10) == 0.0
    assert metrics.judged_at_k(ranking, labels, 5) == pytest.approx(3 / 5)
    assert metrics.recall_at_k(ranking, {'a': 1}, 5) is None
    assert metrics.mrr_at_k(ranking, {'a': 1}, 5) is None


def test_bootstrap_deterministic_and_bounds():
    vals = [0.1, 0.5, 0.9, 0.3, 0.7, 0.2]
    r1 = metrics.bootstrap_ci(vals, 500, seed=7)
    r2 = metrics.bootstrap_ci(vals, 500, seed=7)
    assert r1 == r2
    mean, lo, hi = r1
    assert lo <= mean <= hi and mean == pytest.approx(sum(vals) / len(vals))
    assert metrics.bootstrap_ci([0.4] * 5, 100) == (0.4, 0.4, 0.4)


def test_paired_bootstrap_sign():
    a = {f'q{i}': 0.2 for i in range(20)}
    b = {f'q{i}': 0.2 + 0.1 + (i % 3) * 0.01 for i in range(20)}
    better = metrics.paired_bootstrap(a, b)
    assert better['mean_diff'] > 0 and better['ci'][0] > 0 and better['p_le_zero'] == 0.0
    worse = metrics.paired_bootstrap(b, a)
    assert worse['mean_diff'] < 0 and worse['ci'][1] < 0
    assert metrics.paired_bootstrap(a, a)['mean_diff'] == 0


# ---- persona plan ---------------------------------------------------------------------------

def test_persona_plan_deterministic_and_synthetic():
    p1, p2 = personas.build_plan(60, 13), personas.build_plan(60, 13)
    assert p1 == p2 and len(p1) == 60
    assert len({p['name'] for p in p1}) == 60
    assert all(p['email'].endswith('@example.com') for p in p1)
    assert len({p['family'] for p in p1}) >= 15


# ---- label batch validation ----------------------------------------------------------------

def test_validate_batch():
    ok = {'grades': [{'job_uid': 'a', 'grade': 2, 'reason': 'x'}, {'job_uid': 'b', 'grade': 0, 'reason': ''}]}
    assert {l['job_uid']: l['grade'] for l in judge.validate_batch(ok, ['b', 'a'])} == {'a': 2, 'b': 0}
    with pytest.raises(judge.BatchValidationError):
        judge.validate_batch({'grades': [{'job_uid': 'a', 'grade': 1}]}, ['a', 'b'])
    with pytest.raises(judge.BatchValidationError):
        judge.validate_batch({'grades': [{'job_uid': 'a', 'grade': 1}, {'job_uid': 'a', 'grade': 1}]}, ['a', 'b'])
    with pytest.raises(judge.BatchValidationError):
        judge.validate_batch({'grades': [{'job_uid': 'a', 'grade': 1}, {'job_uid': 'z', 'grade': 1}]}, ['a', 'b'])
    with pytest.raises(ValueError):
        judge.validate_batch({'grades': [{'job_uid': 'a', 'grade': 5}, {'job_uid': 'b', 'grade': 1}]}, ['a', 'b'])


# ---- resumable judging with a fake LLM -----------------------------------------------------

def _fake_llm(calls):
    def fn(task, prompt, schema, max_tokens, temperature):
        import re
        uids = re.findall(r'job_uid=(\S+?)>>>', prompt)
        calls.append(uids)
        return types.SimpleNamespace(data={'grades': [{'job_uid': u, 'grade': 2, 'reason': 'fine'} for u in uids]},
                                     provider='gemini', model='fake')
    return fn


def _run(queries, pools, judged, store, complete_fn):
    return judge.run_judging(
        queries, pools,
        fetch_jobs=lambda uids: {u: {'job_uid': u, 'title': 't', 'company': 'c', 'description': 'd'} for u in uids},
        judged=judged, add_labels=lambda q, ls: store.extend((q, l['job_uid']) for l in ls),
        complete_fn=complete_fn, log=lambda m: None, backoff=0.0, sleep_fn=lambda s: None)


def test_resume_skips_judged_and_never_self_judges(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEYS', 'k')
    monkeypatch.setenv('GROQ_API_KEY', 'k')
    pool = [f'j{i}' for i in range(10)]
    queries = [{'query_id': 'q1', 'resume_text': 'r', 'generator': {'provider': 'groq'}}]
    stored, calls = [], []
    judged = {('q1', 'j0'), ('q1', 'j1'), ('q1', 'j2')}
    stats = _run(queries, {'q1': pool}, judged, stored, _fake_llm(calls))
    assert sorted(u for _, u in stored) == sorted(pool[3:])  # only the unjudged 7
    assert stats['labels'] == 7 and stats['queries_complete'] == 1
    n_calls = len(calls)
    _run(queries, {'q1': pool}, judged, stored, _fake_llm(calls))
    assert len(calls) == n_calls  # fully judged: nothing re-sent
    # generator == the only available judge family -> skipped
    monkeypatch.setenv('LLM_ROUTE_EVAL_JUDGE', 'groq')
    stats = _run([{'query_id': 'q2', 'resume_text': 'r', 'generator': {'provider': 'groq'}}], {'q2': pool}, set(), [], _fake_llm([]))
    assert stats['skipped_self_judge'] == ['q2'] and stats['labels'] == 0


def test_judging_stops_cleanly_on_quota(monkeypatch):
    from services.llm import RateLimitExhaustedError
    monkeypatch.setenv('GEMINI_API_KEYS', 'k')

    def boom(**kw):
        raise RateLimitExhaustedError('eval_judge', [('gemini', 'rate_limit')])
    queries = [{'query_id': 'q1', 'resume_text': 'r', 'generator': {'provider': 'groq'}}]
    stats = _run(queries, {'q1': ['a', 'b']}, set(), [], boom)
    assert stats['stopped'] and stats['labels'] == 0


# ---- audit sampling and agreement ----------------------------------------------------------

def test_audit_sample_deterministic_stratified():
    labels = {f'q{i}': {f'j{k}': (k % 4) for k in range(24)} for i in range(4)}  # 96 pairs, 24 per grade
    s1, s2 = audit.audit_sample(labels), audit.audit_sample(labels)
    assert s1 == s2 and len(s1) == 4 * 5
    grades = [labels[q][j] for q, j in s1]
    assert all(grades.count(g) == 5 for g in range(4))
    assert set(grades[:4]) == {0, 1, 2, 3}  # prefix is stratified too


def test_kappa_and_agreement():
    assert audit.cohen_kappa_quadratic([0, 1, 2, 3, 2], [0, 1, 2, 3, 2]) == pytest.approx(1.0)
    res = audit.agreement([0, 1, 2, 3], [0, 2, 2, 1])
    assert res['exact'] == 0.5 and res['within_1'] == 0.75
    assert res['confusion_human_rows_llm_cols'][3][1] == 1
    assert audit.cohen_kappa_quadratic([0, 1, 2, 3], [3, 2, 1, 0]) < 0
