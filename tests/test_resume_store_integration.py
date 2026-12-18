"""Resume + trace persistence against a real Postgres (skipped when unavailable)."""
import hashlib
import uuid

import pytest

from services.resume.parser import parse_resume

pytestmark = pytest.mark.integration


@pytest.fixture(scope='module')
def store():
    try:
        from services.db.migrate import apply_migrations
        from services.db.postgres import get_connection
        get_connection().close()
        apply_migrations()
    except Exception as e:
        pytest.skip(f"Postgres not available: {e}")
    from services.resume import store as store_module
    yield store_module


def test_upsert_trace_and_cascade_delete(store):
    from services.db.postgres import connection
    sha = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    doc = parse_resume("Jordan Sample\njordan@example.com\nSKILLS\nPython, SQL\nEXPERIENCE\nJan 2024 - Dec 2024\n")
    rid = store.upsert_resume(sha, 1, 'synthetic text', doc)
    try:
        assert store.upsert_resume(sha, 1, 'synthetic text v2', doc) == rid  # same PDF -> same row
        tid = store.insert_trace('match', rid, 1, {'skill_count': 2}, [{'job_uid': 'x', 'rank': 1, 'similarity': 0.5}],
                                 {'total': 1.0})
        row = store.get_resume(rid)
        assert 'contact' not in row['document'] and row['contact']['email'] == 'jordan@example.com'
        assert row['stats'] == {'skill_count': 2}
        assert tid in [t['trace_id'] for t in store.list_traces(50)]
        assert store.delete_resume(rid) is True
        with connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM resume_traces WHERE trace_id = %s", (tid,))
            assert cur.fetchone()[0] == 0
        assert store.delete_resume(rid) is False
    finally:
        store.delete_resume(rid)
