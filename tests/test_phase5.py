"""Phase 5: match feedback (API + Postgres), label review queue, human_over_llm metrics, rubric v2, drift maths.
Synthetic data only. Postgres tests are skipped when the database is not available."""
import hashlib
import importlib.util
import logging
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from services.evals import audit, judge, store as eval_store

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


def _load_script(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, 'backend', 'scripts', f'{name}.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- label review queue ----------------------------------------------------------------------------

def _labels():
    return {'q1': {'a': 3, 'b': 2, 'c': 1, 'd': 0, 'e': 3, 'f': 2}, 'q2': {'g': 3, 'h': 1, 'i': 2, 'j': 0}}


def test_priority_queue_order_tiers_and_top10_first():
    top10 = {'q1': ['c', 'e', 'x'], 'q2': ['h']}
    q = audit.priority_queue(_labels(), set(), top10)
    tier = {('q1', 'a'): 0, ('q1', 'e'): 0, ('q2', 'g'): 0, ('q1', 'c'): 1, ('q2', 'h'): 1,
            ('q1', 'b'): 2, ('q1', 'f'): 2, ('q2', 'i'): 2, ('q1', 'd'): 3, ('q2', 'j'): 3}
    assert sorted(q) == sorted(tier) and [tier[p] for p in q] == sorted(tier.values())
    assert q.index(('q1', 'e')) < q.index(('q1', 'a'))  # product top-10 first inside tier 0
    assert q[:3].count(('q1', 'e')) == 1


def test_priority_queue_is_stable_skips_done_and_depends_on_seed():
    top10 = {'q1': ['c']}
    assert audit.priority_queue(_labels(), set(), top10) == audit.priority_queue(_labels(), set(), top10)
    done = {('q1', 'e'), ('q1', 'a')}
    q = audit.priority_queue(_labels(), done, top10)
    assert not done & set(q) and len(q) == 8
    assert audit.priority_queue(_labels(), set(), top10, seed=14) != audit.priority_queue(_labels(), set(), top10, seed=13)
    assert audit.priority_queue({}, set(), {}) == []


def test_next_priority_item_hides_nothing_but_pair(monkeypatch):
    monkeypatch.setattr(eval_store, 'load_labels',
                        lambda es, source='llm', labeler=None: _labels() if source == 'llm' else {'q1': {'a': 2}})
    monkeypatch.setattr(audit, 'product_top10', lambda es, system=audit.QUEUE_SYSTEM: {})
    item = audit.next_priority_item('v1')
    assert item['done'] == 1 and item['total'] == 10 and item['pair'] not in (None, ('q1', 'a'))
    assert set(item) == {'done', 'total', 'pair'}  # no LLM grade in the payload


# ---- human_over_llm ----------------------------------------------------------------------------

def test_merge_human_over_llm_replaces_only_graded_pairs_and_never_adds():
    llm = {'q1': {'a': 3, 'b': 2}, 'q2': {'c': 1}}
    human = {'q1': {'a': 1, 'zz': 3}, 'q9': {'a': 2}}
    out = eval_store.merge_human_over_llm(llm, human)
    assert out == {'q1': {'a': 1, 'b': 2}, 'q2': {'c': 1}}
    assert llm['q1']['a'] == 3  # input untouched


def test_metric_labels_default_is_llm_and_mode_validated(monkeypatch):
    calls = []
    monkeypatch.setattr(eval_store, 'load_labels', lambda es, source='llm', labeler=None: calls.append(source) or {'q': {'a': 3}})
    assert eval_store.load_metric_labels('v1') == {'q': {'a': 3}} and calls == ['llm']
    with pytest.raises(ValueError):
        eval_store.load_metric_labels('v1', 'human')
    assert 'human_over_llm' in eval_store.LABEL_MODES


# ---- rubric v2 ------------------------------------------------------------------------------

JOB = {'job_uid': 'j1', 'title': 'Data Engineer', 'company': 'Acme', 'description': 'Build pipelines.'}


def test_rubric_v1_prompt_unchanged_and_v2_selected_on_request():
    p1 = judge.build_prompt('resume', [JOB])
    assert p1 == judge.build_prompt('resume', [JOB], 'v1') and judge.RUBRIC in p1 and judge.RUBRIC_V2 not in p1
    p2 = judge.build_prompt('resume', [JOB], 'v2')
    assert judge.RUBRIC_V2 in p2 and judge.RUBRIC not in p2
    assert 'LOWER' in judge.RUBRIC_V2 and 'ALL three hold' in judge.RUBRIC_V2
    assert set(judge.RUBRICS) == {'v1', 'v2'}


def test_judge_batch_passes_rubric_to_prompt():
    seen = []

    def fake(task, prompt, **kw):
        seen.append(prompt)
        import types
        return types.SimpleNamespace(data={'grades': [{'job_uid': 'j1', 'grade': 2, 'reason': 'x'}]}, provider='gemini', model='m')
    labels, _, _ = judge.judge_batch('resume', [JOB], ['gemini'], complete_fn=fake, rubric='v2')
    assert labels[0]['grade'] == 2 and judge.RUBRIC_V2 in seen[0]
    judge.judge_batch('resume', [JOB], ['gemini'], complete_fn=fake)
    assert judge.RUBRIC in seen[1]


def test_build_judge_refuses_rubric_v2_on_frozen_set(monkeypatch):
    from services.evals import build
    args = type('A', (), {'rubric': 'v2', 'eval_set': 'v1'})()
    with pytest.raises(SystemExit):
        build.cmd_judge(args)


def test_calibration_adoption_rule():
    cal = _load_script('rubric_calibration')
    human = [3, 3, 2, 2, 1, 1, 0, 0, 1, 2]
    v1 = [3, 3, 3, 3, 3, 1, 0, 0, 2, 3]  # over-grades
    v2 = [3, 2, 2, 2, 2, 1, 0, 0, 1, 2]  # closer
    out = cal.compare(human, v1, v2)
    assert out['v1']['grade3_llm'] == 6 and out['v2']['grade3_llm'] == 1 and out['v2']['grade3_human'] == 2
    assert out['delta_v2_minus_v1']['qwk'] > 0.05 and out['adopt_rule']['adopt_v2'] is True
    assert cal.compare(human, v2, v1)['adopt_rule']['adopt_v2'] is False


# ---- drift maths -----------------------------------------------------------------------------

def test_jsd_properties():
    drift = _load_script('check_drift')
    assert drift.jsd({'a': 1, 'b': 1}, {'a': 5, 'b': 5}) == pytest.approx(0.0)
    assert drift.jsd({'a': 1}, {'b': 1}) == pytest.approx(1.0)
    assert drift.jsd({'a': 3, 'b': 1}, {'a': 1, 'b': 3}) == pytest.approx(drift.jsd({'a': 1, 'b': 3}, {'a': 3, 'b': 1}))
    # hand computed: p = (1, 0), q = (.5, .5), m = (.75, .25)
    import math
    expect = 0.5 * math.log2(1 / 0.75) + 0.5 * 0.5 * math.log2(0.5 / 0.75) + 0.5 * 0.5 * math.log2(0.5 / 0.25)
    assert drift.jsd({'a': 1}, {'a': 1, 'b': 1}) == pytest.approx(expect)
    assert drift.jsd({}, {'a': 1}) != drift.jsd({}, {'a': 1})  # nan


def test_set_shares_and_recommendation_rule():
    drift = _load_script('check_drift')
    s = drift.set_shares({'a', 'b', 'c', 'd'}, {'c', 'd', 'e'})
    assert s['snapshot_gone'] == 2 and s['snapshot_gone_share'] == 0.5
    assert s['live_not_in_snapshot'] == 1 and s['live_not_in_snapshot_share'] == pytest.approx(1 / 3)
    r = drift.recommend(s, 0.0)
    assert r['triggered'] == {'gone_share': True, 'new_share': True, 'company_jsd': False} and r['new_snapshot_recommended']
    calm = drift.set_shares({'a', 'b', 'c', 'd'}, {'a', 'b', 'c', 'd'})
    assert not drift.recommend(calm, 0.0999)['new_snapshot_recommended']
    assert drift.recommend(calm, 0.10)['triggered']['company_jsd'] is True
    edge = drift.set_shares({str(i) for i in range(100)}, {str(i) for i in range(25, 100)} | set())
    assert edge['snapshot_gone_share'] == 0.25 and drift.recommend(edge, 0)['triggered']['gone_share']
    assert drift.set_shares(set(), set())['snapshot_gone_share'] is None


def test_company_and_skill_shift_and_age():
    drift = _load_script('check_drift')
    same = drift.company_shift(['a'] * 5 + ['b'] * 5, ['a'] * 50 + ['b'] * 50)
    assert same['jsd'] == pytest.approx(0.0)
    moved = drift.company_shift(['a'] * 10, ['b'] * 10)
    assert moved['jsd'] == pytest.approx(1.0) and moved['largest_share_changes'][0]['company'] in ('a', 'b')
    capped = drift.company_shift(['a', 'b', 'c', 'd'], ['a', 'b', 'c', 'e'], top=2)  # tail goes to "(other)"
    assert 0 <= capped['jsd'] <= 1
    sk = drift.skill_shift([['Python', 'SQL'], ['Python']], [['Python'], ['Go'], ['Python', 'Go']], top=2)
    shares = {r['skill']: (r['snapshot_share'], r['live_share']) for r in sk['skills']}
    assert shares['Python'] == (1.0, pytest.approx(0.6667, abs=1e-3)) and shares['Go'][0] == 0
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert drift.median_age_days([now - timedelta(days=d) for d in (10, 20, 60)] + [None], now) == 20.0
    assert drift.median_age_days([None], now) is None


# ---- feedback: validation (no database needed) ------------------------------------------------

@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


RID = str(uuid.uuid4())


@pytest.mark.parametrize("body", [
    {"resume_id": RID, "job_uid": "x", "rating": 0},
    {"resume_id": RID, "job_uid": "x", "rating": 2},
    {"resume_id": RID, "job_uid": "x", "rating": -1, "reason": "bad_reason"},
    {"resume_id": RID, "job_uid": "x", "rating": -1, "note": "n" * 281},
    {"resume_id": RID, "job_uid": "x", "rating": 1, "reason": "wrong_role"},
    {"resume_id": RID, "job_uid": "x", "rating": 1, "note": "hello"},
    {"resume_id": "not-a-uuid", "job_uid": "x", "rating": 1},
    {"resume_id": RID, "job_uid": "x", "rating": 1, "request_id": "nope"},
])
def test_feedback_bad_input_is_400(client, body):
    assert client.post("/api/feedback", json=body).status_code == 400


def test_feedback_review_validation_and_summary_bounds(client):
    assert client.get("/api/feedback/summary?days=0").status_code == 422
    assert client.post("/api/feedback/1/review", json={"decision": "maybe"}).status_code == 400


# ---- feedback: Postgres ---------------------------------------------------------------------

pytestmark_db = pytest.mark.integration


@pytest.fixture(scope='module')
def db():
    try:
        from services.db.migrate import apply_migrations
        from services.db.postgres import get_connection
        get_connection().close()
        apply_migrations()
    except Exception as e:
        pytest.skip(f"Postgres not available: {e}")
    from services.db.postgres import connection
    yield connection
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM jobs WHERE source = 'pytest5'")
        cur.execute("DELETE FROM resumes WHERE pdf_sha256 LIKE 'pytest5-%'")


@pytest.fixture
def world(db):
    """A synthetic resume (fake contact) with a match trace, and two synthetic jobs."""
    from services.resume import store as rs
    from services.resume.parser import parse_resume
    tag = uuid.uuid4().hex[:8]
    doc = parse_resume("Jordan Sampleton\njordan.sampleton@example.com\n555-123-4567\nSKILLS\nPython, SQL\n"
                       "EXPERIENCE\nJan 2024 - Dec 2024\n")
    rid = rs.upsert_resume(f"pytest5-{tag}", 1, 'synthetic', doc)
    uids = [f"pytest5:board:{tag}-{i}" for i in (1, 2)]
    with db() as conn, conn.cursor() as cur:
        for i, uid in enumerate(uids):
            cur.execute("""INSERT INTO jobs (job_uid, source, board, source_job_id, company, company_key, title,
                           description_text, content_hash, normalization_version)
                           VALUES (%s, 'pytest5', 'board', %s, 'Pytest Co', 'pytest co', %s, 'synthetic', 'h', 2)""",
                        (uid, f"{tag}-{i}", f"Synthetic Engineer {i}"))
    rs.insert_trace('match', rid, 1, {}, [{'job_uid': uids[0], 'rank': 1, 'similarity': 0.71},
                                           {'job_uid': uids[1], 'rank': 2, 'similarity': 0.65}], {'total': 1.0})
    yield {'rid': rid, 'uids': uids, 'tag': tag}
    rs.delete_resume(rid)


def _rows(db, rid):
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT job_uid, rating, reason, note, rank, similarity, review_status FROM match_feedback "
                    "WHERE resume_id = %s ORDER BY job_uid", (rid,))
        return cur.fetchall()


def test_feedback_upsert_revote_and_rank_from_trace(db, client, world):
    rid, (j1, j2) = world['rid'], world['uids']
    r = client.post("/api/feedback", json={"resume_id": rid, "job_uid": j2, "rating": -1, "reason": "wrong_role"})
    assert r.status_code == 200 and r.json()['rank'] == 2
    rows = _rows(db, rid)
    assert rows == [(j2, -1, 'wrong_role', None, 2, pytest.approx(0.65), 'pending')]
    fid = r.json()['id']
    client.post(f"/api/feedback/{fid}/review", json={"decision": "accept"})
    # re-vote: same row updated (unique per resume+job), reason cleared, goes back to pending
    r2 = client.post("/api/feedback", json={"resume_id": rid, "job_uid": j2, "rating": 1})
    assert r2.status_code == 200 and r2.json()['id'] == fid
    rows = _rows(db, rid)
    assert len(rows) == 1 and rows[0][1:4] == (1, None, None) and rows[0][6] == 'pending'


def test_feedback_unknown_resume_or_job_is_404(db, client, world):
    assert client.post("/api/feedback", json={"resume_id": str(uuid.uuid4()), "job_uid": world['uids'][0], "rating": 1}).status_code == 404
    assert client.post("/api/feedback", json={"resume_id": world['rid'], "job_uid": "pytest5:nope:1", "rating": 1}).status_code == 404
    assert client.post("/api/feedback/999999999/review", json={"decision": "accept"}).status_code == 404


def test_note_is_redacted_before_storage_and_never_logged(db, client, world, caplog):
    rid, j1 = world['rid'], world['uids'][0]
    note = "Jordan Sampleton here, mail jordan.sampleton@example.com or call 555-123-4567, see https://example.com/me"
    with caplog.at_level(logging.DEBUG):
        r = client.post("/api/feedback", json={"resume_id": rid, "job_uid": j1, "rating": -1, "reason": "other", "note": note})
    assert r.status_code == 200
    stored = _rows(db, rid)[0][3]
    for secret in ("Jordan", "Sampleton", "jordan.sampleton", "555-123", "example.com"):
        assert secret not in stored and secret not in r.text
    assert '[EMAIL]' in stored and '[PHONE]' in stored and '[NAME]' in stored
    assert all('Sampleton' not in rec.getMessage() and 'example.com' not in rec.getMessage() for rec in caplog.records)
    q = client.get("/api/feedback/queue?limit=200").json()['items']
    mine = [i for i in q if i['job_uid'] == j1]
    assert mine and mine[0]['note'] == stored and 'resume_id' not in mine[0] and mine[0]['title'] == 'Synthetic Engineer 0'


def test_review_accept_reject_and_queue(db, client, world):
    rid, (j1, j2) = world['rid'], world['uids']
    a = client.post("/api/feedback", json={"resume_id": rid, "job_uid": j1, "rating": -1, "reason": "wrong_seniority"}).json()['id']
    b = client.post("/api/feedback", json={"resume_id": rid, "job_uid": j2, "rating": 1}).json()['id']
    ids = lambda: {i['id'] for i in client.get("/api/feedback/queue?limit=200").json()['items']}
    assert {a, b} <= ids()
    assert client.post(f"/api/feedback/{a}/review", json={"decision": "accept", "reviewer": "tester"}).json() == {'id': a, 'review_status': 'accepted'}
    assert client.post(f"/api/feedback/{b}/review", json={"decision": "reject"}).json()['review_status'] == 'rejected'
    assert not ({a, b} & ids())
    with db() as conn, conn.cursor() as cur:
        cur.execute("SELECT review_status, reviewer, reviewed_at IS NOT NULL FROM match_feedback WHERE id = %s", (a,))
        assert cur.fetchone() == ('accepted', 'tester', True)


def test_summary_counts_reasons_rank_and_accepted_only(db, client, world):
    rid, (j1, j2) = world['rid'], world['uids']
    before = client.get("/api/feedback/summary?days=1").json()
    a = client.post("/api/feedback", json={"resume_id": rid, "job_uid": j1, "rating": -1, "reason": "company_repeat"}).json()['id']
    client.post("/api/feedback", json={"resume_id": rid, "job_uid": j2, "rating": 1})
    mid = client.get("/api/feedback/summary?days=1").json()
    assert (mid['up'] - before['up'], mid['down'] - before['down'], mid['total'] - before['total']) == (1, 1, 2)
    assert mid['reasons'].get('company_repeat', 0) - before['reasons'].get('company_repeat', 0) == 1
    rank = lambda s, k: next((r for r in s['by_rank'] if r['rank'] == k), {'n': 0, 'down': 0})
    assert rank(mid, 1)['n'] - rank(before, 1)['n'] == 1 and rank(mid, 1)['down'] - rank(before, 1)['down'] == 1
    assert rank(mid, 2)['n'] - rank(before, 2)['n'] == 1 and rank(mid, 2)['down'] - rank(before, 2)['down'] == 0
    assert mid['accepted']['total'] == before['accepted']['total']
    client.post(f"/api/feedback/{a}/review", json={"decision": "accept"})
    after = client.get("/api/feedback/summary?days=1").json()
    assert after['accepted']['down'] - before['accepted']['down'] == 1 and after['accepted']['up'] == before['accepted']['up']
    assert after['review_status'].get('accepted', 0) - before['review_status'].get('accepted', 0) == 1
    assert 0 <= (after['down_rate'] or 0) <= 1


def test_deleting_resume_cascades_to_feedback(db, client, world):
    rid, j1 = world['rid'], world['uids'][0]
    client.post("/api/feedback", json={"resume_id": rid, "job_uid": j1, "rating": -1, "reason": "wrong_role", "note": "too senior"})
    assert len(_rows(db, rid)) == 1
    assert client.delete(f"/api/resume/{rid}").status_code == 200
    assert _rows(db, rid) == []
    assert client.delete(f"/api/resume/{rid}").status_code == 404


# ---- blind holdout for rubric v2 (label-holdout) -------------------------------------------------------

def _big_labels():
    grades = [0] * 10 + [1] * 30 + [2] * 30 + [3] * 30
    out = {}
    for i, g in enumerate(grades):
        out.setdefault(f'q{i % 10}', {})[f'j{i}'] = g
    return out


def test_holdout_sample_is_deterministic_stratified_and_respects_exclusions():
    llm = _big_labels()
    human = {('q0', 'j0'), ('q1', 'j11')}
    a = audit.holdout_sample(llm, human, {'q5'}, n=20, seed=14)
    assert a == audit.holdout_sample(llm, human, {'q5'}, n=20, seed=14)
    assert a != audit.holdout_sample(llm, human, {'q5'}, n=20, seed=15)
    assert len(a) == len(set(a)) == 20
    assert not set(a) & human and all(q != 'q5' for q, _ in a)
    from collections import Counter
    assert Counter(llm[q][u] for q, u in a) == {0: 2, 1: 6, 2: 6, 3: 6}  # proportions 10:30:30:30 of 100
    assert audit._allocate({0: 1, 1: 1, 2: 1}, 2) == {0: 1, 1: 1, 2: 0}
    with pytest.raises(ValueError):
        audit.holdout_sample(llm, set(), {f'q{i}' for i in range(10)}, n=20)


def test_frozen_holdout_file_is_clean():
    pairs = audit.holdout_list('v1')
    assert len(pairs) == 50 == len(set(pairs))
    raw = open(audit.frozen_holdout_path('v1'), encoding='utf-8').read()
    assert all(len(p) == 2 for p in __import__('json').loads(raw)['pairs'])  # ids only, no grades
    assert not set(pairs) & {(q, u) for q, u, _ in __import__('json').load(open(audit.frozen_audit_path('v1')))['pairs']}


def test_next_holdout_item_order_skip_and_no_llm_grade(monkeypatch):
    frozen = [('q1', 'a'), ('q2', 'b'), ('q1', 'c')]
    monkeypatch.setattr(audit, 'holdout_list', lambda es: frozen)
    seen = []

    def load(es, source='llm', labeler=None):
        seen.append((source, labeler))
        return {'q1': {'a': 2}} if labeler == audit.HOLDOUT_LABELER else {'q2': {'b': 1}}
    monkeypatch.setattr(eval_store, 'load_labels', load)
    item = audit.next_holdout_item('v1')
    assert item == {'done': 1, 'total': 3, 'pair': ('q2', 'b')}  # frozen order; 'user' labels do not count
    assert seen == [('human', 'user_holdout')]


def test_holdout_pairs_are_hidden_from_other_queues(monkeypatch):
    monkeypatch.setattr(audit, 'holdout_list', lambda es: [('q1', 'a')])
    monkeypatch.setattr(eval_store, 'load_labels', lambda es, source='llm', labeler=None: _labels() if source == 'llm' else {})
    monkeypatch.setattr(audit, 'product_top10', lambda es, system=audit.QUEUE_SYSTEM: {})
    assert audit.next_priority_item('v1')['total'] == 9
    assert ('q1', 'a') not in [audit.next_item('v1')['pair']]


def test_holdout_label_api_uses_separate_labeler(client, monkeypatch):
    saved = []
    monkeypatch.setattr(eval_store, 'add_labels', lambda es, q, labels, source='llm', labeler='': saved.append((q, labeler)))
    q, u = audit.holdout_list('v1')[0]
    body = {'query_id': q, 'job_uid': u, 'grade': 2}
    assert client.post('/api/evaluation/audit/label', json={**body, 'queue': 'holdout'}).status_code == 200
    assert client.post('/api/evaluation/audit/label', json=body).status_code == 200
    assert saved == [(q, 'user_holdout'), (q, 'user')]
    assert client.post('/api/evaluation/audit/label', json={**body, 'job_uid': 'nope', 'queue': 'holdout'}).status_code == 400
    assert client.get('/api/evaluation/audit/next?queue=bogus').status_code == 400


def test_eval_holdout_refuses_with_fewer_than_50_labels(monkeypatch):
    mod = _load_script('eval_holdout')
    frozen = audit.holdout_list('v1')
    def load(es, source='llm', labeler=None):
        out = {}
        for q, u in frozen[:49]:
            out.setdefault(q, {})[u] = 1
        return out
    monkeypatch.setattr(eval_store, 'load_labels', load)
    with pytest.raises(SystemExit) as e:
        mod.require_complete('v1')
    assert 'REFUSED' in str(e.value) and '49 of 50' in str(e.value)
    monkeypatch.setattr(sys, 'argv', ['eval_holdout.py'])
    with pytest.raises(SystemExit):
        mod.main()


def test_eval_holdout_rule_thresholds():
    mod = _load_script('eval_holdout')
    mk = lambda q, w: {'delta_v2_minus_v1': {'qwk': q, 'within_1': w}}
    assert mod.rule(mk(0.05, -0.02))['adopt_v2'] is True
    assert mod.rule(mk(0.049, 0.0))['adopt_v2'] is False
    assert mod.rule(mk(0.2, -0.04))['adopt_v2'] is False
