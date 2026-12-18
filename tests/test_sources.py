from conftest import FakeHttp, load_fixture

from services.ingestion.pipeline import fetch_board
from services.ingestion.sources import ADAPTERS, BoardConfig


def _adapter(name, responses):
    return ADAPTERS[name](FakeHttp(responses))


def test_greenhouse_normalizes_escaped_html_and_metadata():
    data = load_fixture('greenhouse_airbnb.json')
    adapter = _adapter('greenhouse', {'boards-api.greenhouse.io': data})
    board = BoardConfig(token='airbnb', company='Airbnb')
    postings = [r.posting for r in adapter.fetch_and_normalize(board)]

    first = postings[0]
    raw = data['jobs'][0]
    assert first.job_uid == f"greenhouse:airbnb:{raw['id']}"
    assert first.company == 'Airbnb'
    assert '<' not in first.description_text and '&lt;' not in first.description_text
    assert first.description_html.lstrip().startswith('<')
    assert first.source_posted_at is not None and first.source_posted_at.tzinfo is not None
    assert first.workplace_type in ('remote', 'hybrid', 'onsite', 'unknown')
    assert first.sections, 'headings should split the description into sections'


def test_greenhouse_non_english_postings_are_filtered():
    data = load_fixture('greenhouse_airbnb.json')
    adapter = _adapter('greenhouse', {'boards-api.greenhouse.io': data})
    kept, fetched, filtered = fetch_board(adapter, BoardConfig(token='airbnb', company='Airbnb'))
    assert fetched == len(data['jobs'])
    assert filtered >= 1
    assert all(r.posting.language in (None, 'en') for r in kept)
    assert all(r.posting.seniority in ('Junior', 'Mid', 'Senior', 'Lead') for r in kept)


def test_lever_uses_lists_as_sections_and_paginates():
    data = load_fixture('lever_palantir.json')

    def page(params):
        skip, limit = params['skip'], params['limit']
        return data[skip:skip + limit]

    adapter = _adapter('lever', {'api.lever.co': page})
    postings = [r.posting for r in adapter.fetch_and_normalize(BoardConfig(token='palantir', company='Palantir'))]
    assert len(postings) == len(data)
    p = postings[0]
    assert p.company == 'Palantir'
    assert p.source_posted_at is not None
    list_headings = {item['text'] for item in data[0]['lists']}
    assert list_headings & {s.heading for s in p.sections}
    for heading in list_headings:
        assert heading in p.description_text


def test_ashby_parses_salary_and_locations():
    data = load_fixture('ashby_openai.json')
    adapter = _adapter('ashby', {'api.ashbyhq.com': data})
    postings = [r.posting for r in adapter.fetch_and_normalize(BoardConfig(token='openai', company='OpenAI'))]
    with_salary = postings[0]
    assert with_salary.compensation is not None
    assert with_salary.compensation.min and with_salary.compensation.max
    assert with_salary.compensation.currency == 'USD'
    assert with_salary.locations[0] == data['jobs'][0]['location']
    assert with_salary.workplace_type in ('remote', 'hybrid', 'onsite', 'unknown')


def test_ashby_skips_unlisted_jobs():
    data = load_fixture('ashby_openai.json')
    data = {'jobs': [dict(data['jobs'][0], isListed=False), data['jobs'][1]]}
    adapter = _adapter('ashby', {'api.ashbyhq.com': data})
    assert len(adapter.fetch_board(BoardConfig(token='openai'))) == 1


def test_remoteok_skips_legal_notice():
    data = load_fixture('remoteok.json')
    adapter = _adapter('remoteok', {'remoteok.com': data})
    postings = [r.posting for r in adapter.fetch_and_normalize(BoardConfig(token='remoteok'))]
    assert len(postings) == len(data) - 1
    assert all(p.is_remote and p.workplace_type == 'remote' for p in postings)
    assert all(p.job_uid.startswith('remoteok:remoteok:') for p in postings)
