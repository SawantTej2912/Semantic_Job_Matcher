import re

import pytest

from services.evals import judge, metrics
from services.retrieval import resume_query as rq


def ws_offsets(text):  # one "token" per whitespace-separated word
    return [m.span() for m in re.finditer(r'\S+', text)]


def test_split_windows_short_text_is_one_window():
    text = ' '.join(f'w{i}' for i in range(10))
    assert rq.split_windows(text, ws_offsets, window=10, overlap=2) == [text]


def test_split_windows_limit_and_overlap():
    words = [f'w{i}' for i in range(25)]
    windows = rq.split_windows(' '.join(words), ws_offsets, window=10, overlap=3)
    toks = [w.split() for w in windows]
    assert all(len(t) <= 10 for t in toks)
    assert toks[0] == words[0:10]
    assert toks[1] == words[7:17]          # step = 10 - 3
    assert toks[1][:3] == toks[0][-3:]     # overlap
    assert toks[-1][-1] == 'w24'           # the tail is covered
    assert len(toks) == 4 and toks[-1] == words[21:25]


def test_split_windows_exact_multiple_has_no_empty_tail():
    words = [f'w{i}' for i in range(17)]  # 10 + step 7 -> second window ends exactly at 17
    toks = [w.split() for w in rq.split_windows(' '.join(words), ws_offsets, window=10, overlap=3)]
    assert [len(t) for t in toks] == [10, 10]
    assert toks[-1][-1] == 'w16'


def test_split_windows_rejects_bad_overlap():
    with pytest.raises(ValueError):
        rq.split_windows('a b c', ws_offsets, window=3, overlap=3)


def test_aggregators_hand_computed():
    sims, w = [0.6, 0.8, 0.5], [1.0, 0.5, 0.2]
    assert rq.aggregate('sections_max', sims, w) == pytest.approx(0.8)
    assert rq.aggregate('sections_top2', sims, w) == pytest.approx((0.8 + 0.6) / 2)
    assert rq.aggregate('sections_top2', [0.7], [1.0]) == pytest.approx(0.7)
    assert rq.aggregate('sections_weighted', sims, w) == pytest.approx((0.6 * 1.0 + 0.8 * 0.5 + 0.5 * 0.2) / 1.7)
    with pytest.raises(ValueError):
        rq.aggregate('nope', sims, w)


def test_rank_scores_over_sections_and_default_weights():
    per_section = [{'a': 0.9, 'b': 0.5}, {'a': 0.1, 'b': 0.7}]
    weights = [1.0, 0.8]
    mx = rq.rank_scores('sections_max', per_section, weights)
    assert mx == {'a': 0.9, 'b': 0.7}
    wt = rq.rank_scores('sections_weighted', per_section, weights)
    assert wt['a'] == pytest.approx((0.9 + 0.08) / 1.8)
    assert wt['b'] == pytest.approx((0.5 + 0.56) / 1.8)
    assert rq.SECTION_WEIGHTS['experience'] == 1.0 and rq.SECTION_WEIGHTS['education'] == 0.3


def test_section_chunks_weights_and_contact_excluded():
    from services.resume.parser import parse_resume

    class Tok:
        def __call__(self, text, add_special_tokens=False, return_offsets_mapping=False):
            sp = ws_offsets(text)
            return {'input_ids': list(range(len(sp))), 'offset_mapping': sp}

    class Model:
        tokenizer = Tok()

    class Prov:
        _model = Model()
        max_tokens = 30
        query_instruction = ''

    long_exp = ' '.join(f'built{i}' for i in range(100))
    doc = parse_resume(f"Jane Doe\njane@example.com\n\nExperience\n{long_exp}\n\nSkills\nPython, SQL\n\nEducation\nBS CS")
    chunks = rq.section_chunks(doc, Prov(), window=20, overlap=5)
    names = [c[0] for c in chunks]
    assert names.count('experience') > 1 and names.count('skills') == 1 and names.count('education') == 1
    assert dict((n, w) for n, w, _ in chunks)['experience'] == 1.0
    assert all('jane@example.com' not in t and 'Jane Doe' not in t for _, _, t in chunks)
    assert chunks[[c[0] for c in chunks].index('skills')][2].startswith('Skills')


def test_unjudged_top_selection():
    rankings = {'q1': ['a', 'b', 'c', 'd'], 'q2': ['x', 'y'], 'q3': ['m', 'n']}
    labelled = {'q1': {'a', 'c', 'd'}, 'q2': {'x', 'y'}}
    # k=3 ignores 'd'; q2 fully judged is omitted; q3 has no labels at all
    assert judge.unjudged_top(rankings, labelled, k=3) == {'q1': ['b'], 'q3': ['m', 'n']}


def test_precision_at_10_and_compare():
    labels = {'a': 3, 'b': 2, 'c': 1}
    assert metrics.precision_at_k(['a', 'c', 'b', 'z'], labels, 10) == pytest.approx(2 / 10)
    assert metrics.precision_at_k([], labels, 10) is None
    base = {'ndcg@10': {'q1': 0.5, 'q2': 0.4, 'q3': None}}
    sysm = {'ndcg@10': {'q1': 0.6, 'q2': 0.6, 'q3': 0.9}}
    c = metrics.compare_systems(sysm, base, ['q1', 'q2', 'q3'], ['ndcg@10'], 200, 13)['ndcg@10']
    assert c['n'] == 2 and c['delta'] == pytest.approx(0.15)
    assert c['system_mean'] == pytest.approx(0.6) and c['baseline_mean'] == pytest.approx(0.45)
