"""Phase 2 experiments 2-4: RRF, seniority derivation/adjustment, diversity cap, company metrics, pipeline wiring."""
import pytest

from services.evals import metrics
from services.resume.parser import ExperienceEntry, ResumeDocument, Section, parse_resume
from services.resume import seniority as sen
from services.retrieval import diversity, hybrid, pipeline


# ---------------------------------------------------------------- RRF
def test_rrf_hand_computed():
    s = hybrid.rrf([['a', 'b', 'c'], ['b', 'd']], k=60)
    assert s['a'] == pytest.approx(1 / 61)
    assert s['b'] == pytest.approx(1 / 62 + 1 / 61)
    assert s['d'] == pytest.approx(1 / 62)
    assert hybrid.fuse([['a', 'b', 'c'], ['b', 'd']]) == ['b', 'a', 'd', 'c']


def test_rrf_single_list_keeps_order_and_empty():
    assert hybrid.fuse([['x', 'y', 'z'], []]) == ['x', 'y', 'z']
    assert hybrid.fuse([[], []]) == []


# ---------------------------------------------------------------- seniority
def doc_with(years=None, titles=(), experience_text=None):
    d = ResumeDocument(experience_years=years)
    d.experience = [ExperienceEntry(title=t) for t in titles]
    if experience_text:
        d.sections = [Section(name='experience', heading='Experience', text=experience_text)]
    return d


@pytest.mark.parametrize('years,expected', [(0, 'Junior'), (1.9, 'Junior'), (2, 'Mid'), (4.9, 'Mid'), (5, 'Senior'),
                                            (8.9, 'Senior'), (9, 'Lead'), (15, 'Lead'), (None, None)])
def test_seniority_from_years(years, expected):
    assert sen.derive_seniority(doc_with(years)) == expected


def test_seniority_title_overrides():
    assert sen.derive_seniority(doc_with(3, ['Principal Engineer'])) == 'Lead'
    assert sen.derive_seniority(doc_with(1, ['Engineering Manager'])) == 'Lead'
    assert sen.derive_seniority(doc_with(None, ['Head of Data'])) == 'Lead'
    assert sen.derive_seniority(doc_with(12, ['Software Engineering Intern'])) == 'Junior'   # most recent title is an internship
    assert sen.derive_seniority(doc_with(6, ['Senior Engineer', 'Software Intern'])) == 'Senior'  # old internship ignored
    assert sen.derive_seniority(doc_with(0.5, ['New Grad Software Engineer'])) == 'Junior'


def test_titles_extracted_from_rules_parsed_resume():
    text = """Jane Doe
jane@example.com

Experience
Senior Data Scientist, Product Analytics
InnovateX GmbH, Berlin
Jan 2023 - Present
- Built a model that increased revenue by 18%.

Customer Success Manager – CloudSphere Solutions, Remote
Jun 2018 - Dec 2022
• Managed accounts.

Education
B.S. Mathematics
"""
    doc = parse_resume(text)
    assert sen.extract_titles(doc) == ['Senior Data Scientist, Product Analytics', 'Customer Success Manager']
    assert sen.derive_seniority(doc) == 'Lead'  # "manager" in a title is a Lead signal by the pre-registered rule


def test_seniority_adjustment_table():
    f = sen.seniority_adjustment
    assert f('Senior', 'Senior') == pytest.approx(0.02)
    assert f('Senior', 'Mid') == 0 and f('Senior', 'Lead') == 0
    assert f('Senior', 'Junior') == pytest.approx(-0.02)
    assert f('Junior', 'Lead') == pytest.approx(-0.02) and f('Junior', 'Senior') == pytest.approx(-0.02)
    assert f(None, 'Senior') == 0 and f('Senior', None) == 0 and f('Senior', 'Executive') == 0


# ---------------------------------------------------------------- diversity cap
def test_cap_per_company_moves_excess_down_in_order():
    items = [('a', 1), ('a', 2), ('a', 3), ('b', 4), ('a', 5), ('c', 6)]
    out = diversity.cap_per_company(items, lambda x: x[0], cap=2, top=4)
    assert out[:4] == [('a', 1), ('a', 2), ('b', 4), ('c', 6)]
    assert out[4:] == [('a', 3), ('a', 5)]  # deferred items keep their order after the top


def test_cap_noop_when_already_diverse_and_short_lists():
    items = [(c, i) for i, c in enumerate('abcdefghijkl')]
    assert diversity.cap_per_company(items, lambda x: x[0], cap=2, top=10) == items
    assert diversity.cap_per_company([], lambda x: x[0]) == []
    one = [('a', 1), ('a', 2), ('a', 3)]
    assert diversity.cap_per_company(one, lambda x: x[0], cap=2, top=10) == one  # nothing to promote: all kept


def test_cap_fills_top_from_beyond_when_available_and_keeps_every_item():
    items = [('a', i) for i in range(12)] + [('b', 100), ('c', 101)]
    out = diversity.cap_per_company(items, lambda x: x[0], cap=2, top=4)
    assert out[:4] == [('a', 0), ('a', 1), ('b', 100), ('c', 101)]
    assert sorted(out) == sorted(items)


# ---------------------------------------------------------------- metrics
def test_company_metrics():
    ranking = ['j1', 'j2', 'j3', 'j4']
    comp = {'j1': 'x', 'j2': 'x', 'j3': 'y', 'j4': 'x'}
    assert metrics.max_company_share_at_k(ranking, comp, 4) == pytest.approx(0.75)
    assert metrics.max_company_share_at_k(ranking, comp, 10) == pytest.approx(0.3)  # denominator is k
    assert metrics.distinct_companies_at_k(ranking, comp, 10) == 2
    assert metrics.max_company_share_at_k([], comp) is None
    pq = metrics.per_query_metrics({'q': ranking}, {'q': {'j1': 3}}, comp)
    assert pq['max_company_share@10']['q'] == pytest.approx(0.3) and pq['distinct_companies@10']['q'] == 2
    assert 'max_company_share@10' not in metrics.per_query_metrics({'q': ranking}, {'q': {'j1': 3}})


# ---------------------------------------------------------------- pipeline wiring (database calls faked)
def _job(uid, company, seniority, sim):
    return {'id': uid, 'company': company, 'seniority': seniority, 'similarity': sim}


@pytest.fixture
def fake_search(monkeypatch):
    from app.services import vector_search as vs
    dense = [_job('a1', 'A', 'Junior', 0.80), _job('a2', 'A', 'Senior', 0.79), _job('a3', 'A', 'Senior', 0.78),
             _job('b1', 'B', 'Senior', 0.77), _job('c1', 'C', 'Mid', 0.76)]
    monkeypatch.setattr(vs, 'search_similar_jobs', lambda vec, limit=10, schema='public', **kw: dense[:limit])
    monkeypatch.setattr(vs, 'cosine_to_jobs', lambda vec, uids, schema='public': {u: 0.5 for u in uids})
    monkeypatch.setattr(vs, 'get_jobs_with_scores',
                        lambda scores, schema='public': [_job(u, 'L', 'Mid', s) for u, s in scores.items()])
    return dense


def test_pipeline_dense_equals_search_order(fake_search):
    out = pipeline.retrieve([0.0], None, pipeline.RetrievalConfig(), limit=3)
    assert [j['id'] for j in out] == ['a1', 'a2', 'a3']


def test_pipeline_seniority_adjust_reorders(fake_search):
    doc = doc_with(6)  # Senior
    out = pipeline.retrieve([0.0], doc, pipeline.RetrievalConfig(seniority_adjust=True), limit=5)
    # a1 Junior: two levels from Senior -> 0.78; a2/a3/b1 Senior +0.02 -> 0.81/0.80/0.79; c1 Mid adjacent -> 0.76
    assert [j['id'] for j in out] == ['a2', 'a3', 'b1', 'a1', 'c1']


def test_pipeline_diversity_cap(fake_search):
    out = pipeline.retrieve([0.0], None, pipeline.RetrievalConfig(diversity_cap=1), limit=5)
    assert [j['id'] for j in out] == ['a1', 'b1', 'c1', 'a2', 'a3']


def test_pipeline_hybrid_adds_lexical_only_jobs(fake_search, monkeypatch):
    monkeypatch.setattr(pipeline.fulltext, 'lexical_search', lambda terms, k, schema='public': ['x9', 'a3'])
    doc = parse_resume("Jane\n\nSkills\nPython, Docker\n")
    out = pipeline.retrieve([0.0], doc, pipeline.RetrievalConfig(mode='hybrid_rrf'), limit=10)
    ids = [j['id'] for j in out]
    assert 'x9' in ids and ids[0] in ('a3', 'a1')  # a3 is in both lists; fused first or next to the lexical top
    assert ids.index('a3') < ids.index('a2')


def test_config_from_env():
    assert pipeline.config_from_env({}) == pipeline.RetrievalConfig(diversity_cap=2)  # accepted defaults
    assert pipeline.config_from_env({'RESUME_DIVERSITY_CAP': '0'}) == pipeline.RetrievalConfig()
    cfg = pipeline.config_from_env({'RESUME_RETRIEVAL': 'hybrid_rrf', 'RESUME_SENIORITY_ADJUST': 'TRUE', 'RESUME_DIVERSITY_CAP': '2'})
    assert cfg == pipeline.RetrievalConfig('hybrid_rrf', True, 2)
    with pytest.raises(ValueError):
        pipeline.config_from_env({'RESUME_RETRIEVAL': 'bm25'})
