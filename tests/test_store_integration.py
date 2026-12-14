"""
Freshness and upsert behaviour against a real Postgres (skipped when unavailable).
Rows use the source name 'pytest' and are removed afterwards.
"""
import uuid

import pytest

from services.ingestion.models import JobPosting

pytestmark = pytest.mark.integration

SOURCE = 'pytest'


@pytest.fixture(scope='module')
def store():
    try:
        from services.db.migrate import apply_migrations
        from services.db.postgres import get_connection
        get_connection().close()
        apply_migrations()
    except Exception as e:
        pytest.skip(f"Postgres not available: {e}")
    from services.ingestion import store as store_module
    yield store_module
    from services.db.postgres import connection
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM jobs WHERE source = %s", (SOURCE,))
        cur.execute("DELETE FROM raw_postings WHERE source = %s", (SOURCE,))
        cur.execute("DELETE FROM ingestion_runs WHERE source = %s", (SOURCE,))


def _posting(job_id, description='Build data pipelines in Python and SQL for analytics teams. ' * 10):
    return JobPosting(source=SOURCE, board='board', source_job_id=job_id, company='Pytest Co',
                      title=f'Data Engineer {job_id}', description_text=description, seniority='Mid')


def _run(store, postings):
    run_id = str(uuid.uuid4())
    store.ensure_run(run_id, SOURCE, 'board')
    statuses = {p.source_job_id: store.upsert_posting(run_id, p, {'id': p.source_job_id}) for p in postings}
    closed = store.complete_board(run_id, SOURCE, 'board', [p.job_uid for p in postings], len(postings), 0)
    return statuses, closed


def _state(job_id):
    from services.db.postgres import connection
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT is_active, missed_fetches, closed_at IS NOT NULL, first_seen_at FROM jobs WHERE job_uid = %s",
                    (f"{SOURCE}:board:{job_id}",))
        return cur.fetchone()


def test_freshness_lifecycle(store):
    statuses, closed = _run(store, [_posting('1'), _posting('2')])
    assert statuses == {'1': 'new', '2': 'new'} and closed == 0
    first_seen = _state('1')[3]

    statuses, _ = _run(store, [_posting('1'), _posting('2', 'A completely rewritten description about Spark. ' * 10)])
    assert statuses == {'1': 'unchanged', '2': 'updated'}
    assert _state('1')[3] == first_seen, 'first_seen_at must survive re-fetches'

    _, closed = _run(store, [_posting('1')])          # job 2 missing once: still active
    assert closed == 0 and _state('2')[:3] == (True, 1, False)

    _, closed = _run(store, [_posting('1')])          # missing twice: closed
    assert closed == 1 and _state('2')[:3] == (False, 2, True)

    statuses, _ = _run(store, [_posting('1'), _posting('2', 'A completely rewritten description about Spark. ' * 10)])
    assert statuses['2'] == 'unchanged' and _state('2')[:3] == (True, 0, False), 'reappearing job reopens'


def test_failed_fetch_does_not_close(store):
    _run(store, [_posting('10')])
    run_id = str(uuid.uuid4())
    store.ensure_run(run_id, SOURCE, 'board')
    store.fail_board(run_id, 'HTTP 500')
    assert _state('10')[:3] == (True, 0, False)
