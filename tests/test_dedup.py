from conftest import FakeHttp, load_fixture

from services.ingestion.enrich import infer_seniority
from services.ingestion.dedup import DedupCandidate, company_key, group_duplicates
from services.ingestion.sources import ADAPTERS, BoardConfig

BODY = ('You will design and build distributed systems that process billions of events per day. '
        'We value ownership, clear writing and curiosity. Requirements include strong Python, '
        'experience with Kafka and PostgreSQL, and a track record of shipping production services. ') * 4


def _c(uid, title, text, locations=(), source='greenhouse', seniority='Mid'):
    return DedupCandidate(job_uid=uid, source=source, title=title, description_text=text,
                          locations=list(locations), seniority=seniority)


def test_company_key():
    assert company_key('Scale AI, Inc.') == company_key('scale ai') == 'scaleai'


def test_same_role_in_two_cities_is_grouped():
    a = _c('gh:x:1', 'Backend Engineer', f'Based in London. {BODY}', ['London'])
    b = _c('gh:x:2', 'Backend Engineer (New York)', f'Based in New York. {BODY}', ['New York'])
    groups = group_duplicates([a, b])
    assert groups['gh:x:1'] == groups['gh:x:2'] == 'gh:x:1'


def test_different_roles_sharing_boilerplate_are_not_grouped():
    a = _c('gh:x:1', 'Backend Engineer', BODY)
    b = _c('gh:x:2', 'Account Executive', BODY)
    assert group_duplicates([a, b]) == {'gh:x:1': 'gh:x:1', 'gh:x:2': 'gh:x:2'}


def test_same_text_at_different_seniority_is_not_grouped():
    a = _c('gh:x:1', 'Deployment Strategist - US Government', BODY, seniority='Mid')
    b = _c('gh:x:2', 'Deployment Strategist, New Grad - US Government', BODY, seniority='Junior')
    assert len(set(group_duplicates([a, b]).values())) == 2


def test_distinct_descriptions_are_not_grouped():
    a = _c('gh:x:1', 'Backend Engineer', BODY)
    b = _c('gh:x:2', 'Backend Engineer', 'Build iOS apps in Swift for millions of riders. ' * 20)
    assert len(set(group_duplicates([a, b]).values())) == 2


def test_ats_posting_is_canonical_over_aggregator_copy():
    ro = _c('remoteok:remoteok:9', 'Backend Engineer', BODY, source='remoteok')
    gh = _c('greenhouse:x:5', 'Backend Engineer', BODY)
    groups = group_duplicates([ro, gh])
    assert groups['remoteok:remoteok:9'] == 'greenhouse:x:5'


def test_real_lever_city_duplicates_are_grouped():
    data = load_fixture('lever_palantir.json')
    adapter = ADAPTERS['lever'](FakeHttp({'api.lever.co': lambda p: data[p['skip']:p['skip'] + p['limit']]}))
    postings = [r.posting for r in adapter.fetch_and_normalize(BoardConfig(token='palantir', company='Palantir'))]
    groups = group_duplicates([
        _c(p.job_uid, p.title, p.description_text, p.locations, 'lever', infer_seniority(p.title)) for p in postings
    ])
    # The fixture's first two postings are the same role in Singapore and London.
    assert groups[postings[0].job_uid] == groups[postings[1].job_uid]
    assert len(set(groups.values())) == len(postings) - 1
