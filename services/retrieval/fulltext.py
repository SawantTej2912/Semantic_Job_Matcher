"""
Postgres full-text leg for hybrid retrieval (Phase 2, experiment 2).

Uses the stored `fts` column (migration 005 for `public`; `ensure` below for frozen snapshot schemas). Ranking is
ts_rank_cd over an OR query, the same ranking the eval pooling uses (title weight A, description weight B).

  python -m services.retrieval.fulltext ensure eval_v1     # once per snapshot; adds a derived column + GIN index
"""
import re
import sys
from typing import List

from services.db.postgres import connection

_SCHEMA_RE = re.compile(r'^(public|eval_[a-z0-9_]+)$')
FTS_EXPR = ("setweight(to_tsvector('english', coalesce(title, '')), 'A') "
            "|| setweight(to_tsvector('english', coalesce(description_text, '')), 'B')")


def to_tsquery_text(terms: List[str]) -> str:
    return ' | '.join(t for t in terms if re.fullmatch(r'[a-z0-9]+', t))


def lexical_search(terms: List[str], k: int, schema: str = 'public') -> List[str]:
    """Top-k job_uids of searchable jobs by ts_rank_cd for an OR query over `terms` (best first)."""
    if not _SCHEMA_RE.match(schema):
        raise ValueError(f"invalid schema name: {schema}")
    tsq = to_tsquery_text(terms)
    if not tsq:
        return []
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"""
            SELECT job_uid FROM {schema}.searchable_jobs, to_tsquery('english', %s) q
            WHERE fts @@ q ORDER BY ts_rank_cd(fts, q) DESC, job_uid LIMIT %s""", (tsq, k))
        return [r[0] for r in cur.fetchall()]


def ensure(schema: str) -> None:
    """Add the generated `fts` column and its GIN index to <schema>.jobs (idempotent). Derived data only: no posting row changes."""
    if not _SCHEMA_RE.match(schema):
        raise ValueError(f"invalid schema name: {schema}")
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"ALTER TABLE {schema}.jobs ADD COLUMN IF NOT EXISTS fts tsvector GENERATED ALWAYS AS ({FTS_EXPR}) STORED")
        cur.execute(f"CREATE INDEX IF NOT EXISTS idx_jobs_fts ON {schema}.jobs USING GIN (fts)")
        if schema != 'public':
            # the snapshot view was created with SELECT * before the column existed
            cur.execute(f"CREATE OR REPLACE VIEW {schema}.searchable_jobs AS "
                        f"SELECT * FROM {schema}.jobs WHERE dup_group_id IS NULL OR dup_group_id = job_uid")
        cur.execute(f"ANALYZE {schema}.jobs")


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'ensure':
        ensure(sys.argv[2])
        print(f"fts column + GIN index ensured on {sys.argv[2]}.jobs")
    else:
        sys.exit(__doc__)
