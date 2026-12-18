"""Phase 2 experiment 5: cross-encoder rerank pair construction (token budgets), ordering with a fake scorer, pipeline config."""
import pytest

from services.retrieval import pipeline, rerank


class FakeTok:
    """Whitespace tokenizer with the HF call signature used by rerank.py."""
    def __call__(self, text, add_special_tokens=False, truncation=False):
        return {'input_ids': text.split()}

    def decode(self, ids, skip_special_tokens=True):
        return ' '.join(ids)


TOK = FakeTok()
words = lambda n, p='w': ' '.join(f"{p}{i}" for i in range(n))


def n_tokens(s):
    return len(s.split())


def test_truncate_tokens_keeps_head_and_short_text():
    assert rerank.truncate_tokens(TOK, words(10), 220) == words(10)
    out = rerank.truncate_tokens(TOK, words(1000), 5)
    assert out == 'w0 w1 w2 w3 w4'
    assert rerank.truncate_tokens(TOK, '', 5) == '' and rerank.truncate_tokens(TOK, 'a b', 0) == ''


def test_query_budget():
    q = rerank.build_query(TOK, words(2000))
    assert n_tokens(q) == rerank.QUERY_TOKENS
    assert q.startswith('w0 w1')


def test_document_budget_and_header():
    d = rerank.build_document(TOK, 'Senior Backend Engineer', 'Acme', 'Senior', words(2000, 'b'))
    header, body = d.split('\n', 1)
    assert header == 'Senior Backend Engineer | Acme | Senior'
    assert n_tokens(d.replace('|', '').replace('\n', ' ')) <= rerank.DOC_TOKENS + 3  # the '|' separators count as words in the fake tokenizer
    assert body.startswith('b0 b1')
    long_header = rerank.build_document(TOK, words(100, 't'), 'Co', None, words(2000, 'b'))
    assert n_tokens(long_header.split('\n', 1)[0]) == rerank.HEADER_TOKENS


def test_pair_fits_model_limit():
    q = rerank.build_query(TOK, words(5000))
    d = rerank.build_document(TOK, words(60, 't'), 'Company', 'Lead', words(5000, 'b'))
    assert n_tokens(q) + n_tokens(d) + rerank.SPECIAL_TOKENS <= rerank.MAX_TOKENS


def test_empty_description_still_has_header():
    assert rerank.build_document(TOK, 'Engineer', 'Acme', 'Mid', '') == 'Engineer | Acme | Mid'


def test_rerank_ids_sorts_desc_stable_ties():
    assert rerank.rerank_ids(['a', 'b', 'c', 'd'], [0.1, 0.9, 0.9, 0.5]) == ['b', 'c', 'd', 'a']


def jobs(n):
    return [{'id': f"j{i}", 'company': f"c{i}"} for i in range(n)]


def test_rerank_orders_head_and_keeps_tail():
    js = jobs(6)
    score = {'j0': 0.1, 'j1': 0.4, 'j2': 0.9, 'j3': 0.3}
    out = rerank.rerank(js, 'q', lambda j: j['id'], lambda pairs: [score[d] for _, d in pairs], top_n=4)
    assert [j['id'] for j in out] == ['j2', 'j1', 'j3', 'j0', 'j4', 'j5']


def test_rerank_no_query_or_jobs_is_identity():
    js = jobs(3)
    called = []
    assert rerank.rerank(js, '', lambda j: '', lambda p: called.append(p) or [], 3) == js
    assert rerank.rerank([], 'q', lambda j: '', lambda p: [], 3) == [] and not called


def test_rerank_jobs_with_fake_provider(monkeypatch):
    class P:
        tokenizer = TOK
        def score(self, pairs):
            return [float(d.split('|')[0].strip().replace('T', '')) for _, d in pairs]  # title number is the score
    monkeypatch.setattr(rerank, 'fetch_job_texts', lambda uids, schema='public': {
        u: {'title': f"T{i}", 'company': 'C', 'seniority': 'Mid', 'text': 'body'} for i, u in enumerate(uids)})
    out = rerank.rerank_jobs(jobs(5), 'resume text', top_n=3, provider=P())
    assert [j['id'] for j in out] == ['j2', 'j1', 'j0', 'j3', 'j4']


def test_pipeline_config_rerank_env():
    assert pipeline.config_from_env({}).rerank == 'off'  # rejected in experiment 5: opt-in only
    cfg = pipeline.config_from_env({'RESUME_RERANK': 'ce', 'RESUME_RERANK_TOPK': '20'})
    assert (cfg.rerank, cfg.rerank_topk) == ('ce', 20) and cfg.describe()['rerank'] == 'ce'
    with pytest.raises(ValueError):
        pipeline.config_from_env({'RESUME_RERANK': 'bogus'})
