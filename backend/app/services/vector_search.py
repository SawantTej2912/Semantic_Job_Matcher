"""
Vector search over the job corpus with pgvector (exact cosine search in SQL).

Every query joins on the embedding provider's model_id, so a query vector is only ever
compared with corpus vectors from the same model. `schema` selects the live corpus
('public') or a frozen evaluation snapshot (e.g. 'eval_v1').
"""
import re
from typing import Dict, List, Optional

from services.db.postgres import connection
from services.embeddings.provider import get_provider, to_pgvector
from services.ingestion.skills import normalize_skill

SUMMARY_CHARS = 300
_SCHEMA_RE = re.compile(r'^(public|eval_[a-z0-9_]+)$')


class EmptyIndexError(RuntimeError):
    """No vectors exist for the active embedding model."""


def _schema(schema: str) -> str:
    if not _SCHEMA_RE.match(schema):
        raise ValueError(f"invalid schema name: {schema}")
    return schema


def _summary(text: str) -> str:
    text = re.sub(r'\s+', ' ', text or '').strip()
    return text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS].rsplit(' ', 1)[0] + '…'


_RESULT_COLUMNS = """j.job_uid, j.company, j.title, j.locations, j.apply_url, j.skills, j.seniority,
                     j.description_text, j.source, j.workplace_type, j.source_posted_at, j.dup_group_id"""


def _row_to_job(row, similarity: Optional[float] = None) -> Dict:
    (uid, company, title, locations, url, skills, seniority, description, source, workplace,
     posted_at, dup_group_id) = row[:12]
    job = {
        'id': uid,
        'company': company,
        'position': title,
        'location': ', '.join((locations or [])[:3]) or 'Unspecified',
        'url': url or '',
        'skills': skills or [],
        'seniority': seniority or 'Mid',
        'summary': _summary(description),
        'source': source,
        'workplace_type': workplace,
        'posted_at': posted_at.isoformat() if posted_at else None,
        'dup_group_id': dup_group_id or uid,
    }
    if similarity is not None:
        job['similarity'] = round(float(similarity), 4)
    return job


def search_similar_jobs(
    query_embedding: List[float],
    limit: int = 10,
    min_similarity: float = 0.0,
    filters: Optional[Dict] = None,
    schema: str = 'public',
    exclude_ids: Optional[List[str]] = None,
) -> List[Dict]:
    """Return the most similar searchable jobs, highest cosine similarity first."""
    schema = _schema(schema)
    model_id = get_provider().model_id
    vector = to_pgvector(query_embedding)
    where, params = ['e.model_id = %s'], [vector, model_id]
    filters = filters or {}
    if filters.get('seniority'):
        where.append('j.seniority = %s')
        params.append(filters['seniority'])
    if filters.get('skills'):
        where.append('j.skills && %s::text[]')
        params.append([normalize_skill(s) for s in filters['skills']])
    if filters.get('workplace_type'):
        where.append('j.workplace_type = %s')
        params.append(filters['workplace_type'])
    if exclude_ids:
        where.append('NOT (j.job_uid = ANY(%s))')
        params.append(list(exclude_ids))
    where.append('1 - (e.embedding <=> %s::vector) >= %s')
    params.extend([vector, min_similarity])
    params.extend([vector, limit])

    sql = f"""
        SELECT {_RESULT_COLUMNS}, 1 - (e.embedding <=> %s::vector) AS similarity
        FROM {schema}.searchable_jobs j
        JOIN {schema}.job_embeddings e ON e.job_uid = j.job_uid
        WHERE {' AND '.join(where)}
        ORDER BY e.embedding <=> %s::vector, j.job_uid
        LIMIT %s
    """
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        if not rows:
            cur.execute(f"SELECT 1 FROM {schema}.job_embeddings WHERE model_id = %s LIMIT 1", (model_id,))
            if cur.fetchone() is None:
                raise EmptyIndexError(
                    f"No job embeddings for model '{model_id}' in schema '{schema}'. "
                    "Run: python -m services.embeddings.embed_jobs"
                )
    return [_row_to_job(row, row[-1]) for row in rows]


def nearest_job_uids(query_embedding: List[float], limit: int, schema: str = 'public') -> List[str]:
    """job_uids of the `limit` most similar searchable jobs (exact search, no job columns fetched)."""
    schema = _schema(schema)
    vector = to_pgvector(query_embedding)
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"""
            SELECT j.job_uid FROM {schema}.searchable_jobs j
            JOIN {schema}.job_embeddings e ON e.job_uid = j.job_uid
            WHERE e.model_id = %s
            ORDER BY e.embedding <=> %s::vector, j.job_uid LIMIT %s""", (get_provider().model_id, vector, limit))
        return [r[0] for r in cur.fetchall()]


def cosine_to_jobs(query_embedding: List[float], job_uids: List[str], schema: str = 'public') -> Dict[str, float]:
    """{job_uid: cosine similarity} for the given searchable jobs (one query)."""
    schema = _schema(schema)
    vector = to_pgvector(query_embedding)
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"""
            SELECT j.job_uid, 1 - (e.embedding <=> %s::vector) FROM {schema}.searchable_jobs j
            JOIN {schema}.job_embeddings e ON e.job_uid = j.job_uid
            WHERE e.model_id = %s AND j.job_uid = ANY(%s)""", (vector, get_provider().model_id, list(job_uids)))
        return {u: float(s) for u, s in cur.fetchall()}


def get_jobs_with_scores(scores: Dict[str, float], schema: str = 'public') -> List[Dict]:
    """Result dicts (as search_similar_jobs) for the given job_uids, ordered by `scores` descending."""
    schema = _schema(schema)
    if not scores:
        return []
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_RESULT_COLUMNS} FROM {schema}.searchable_jobs j WHERE j.job_uid = ANY(%s)", (list(scores),))
        rows = {r[0]: r for r in cur.fetchall()}
    order = sorted((u for u in scores if u in rows), key=lambda u: (-scores[u], u))
    return [_row_to_job(rows[u], scores[u]) for u in order]


def get_job_by_id(job_id: str, schema: str = 'public') -> Optional[Dict]:
    schema = _schema(schema)
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT {_RESULT_COLUMNS}, j.department FROM {schema}.jobs j WHERE j.job_uid = %s", (job_id,))
        row = cur.fetchone()
    if not row:
        return None
    job = _row_to_job(row)
    job['description'] = row[7]
    job['department'] = row[12]
    return job


def get_job_embedding(job_id: str, schema: str = 'public') -> Optional[List[float]]:
    schema = _schema(schema)
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT embedding::text FROM {schema}.job_embeddings WHERE job_uid = %s AND model_id = %s",
            (job_id, get_provider().model_id),
        )
        row = cur.fetchone()
    return [float(x) for x in row[0].strip('[]').split(',')] if row else None


def find_similar_to_job(job_id: str, limit: int = 5, schema: str = 'public') -> List[Dict]:
    embedding = get_job_embedding(job_id, schema)
    if embedding is None:
        return []
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT COALESCE(dup_group_id, job_uid) FROM {schema}.jobs WHERE job_uid = %s", (job_id,))
        group = cur.fetchone()[0]
    results = search_similar_jobs(embedding, limit=limit + 1, schema=schema, exclude_ids=[job_id, group])
    return [r for r in results if r['dup_group_id'] != group][:limit]


def corpus_stats(schema: str = 'public') -> Dict:
    schema = _schema(schema)
    model_id = get_provider().model_id
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"""
            SELECT COUNT(*), COUNT(e.job_uid)
            FROM {schema}.searchable_jobs j
            LEFT JOIN {schema}.job_embeddings e ON e.job_uid = j.job_uid AND e.model_id = %s
        """, (model_id,))
        searchable, embedded = cur.fetchone()
        cur.execute(f"SELECT source, COUNT(*) FROM {schema}.searchable_jobs GROUP BY source ORDER BY 2 DESC")
        by_source = dict(cur.fetchall())
        cur.execute(f"SELECT seniority, COUNT(*) FROM {schema}.searchable_jobs GROUP BY seniority ORDER BY 2 DESC")
        by_seniority = dict(cur.fetchall())
        cur.execute(f"""SELECT s, COUNT(*) FROM {schema}.searchable_jobs, unnest(skills) s
                        GROUP BY s ORDER BY 2 DESC LIMIT 20""")
        top_skills = [s for s, _ in cur.fetchall()]
        cur.execute(f"SELECT COUNT(DISTINCT company_key) FROM {schema}.searchable_jobs")
        companies = cur.fetchone()[0]
    return {
        'schema': schema,
        'embedding_model': model_id,
        'total_jobs': searchable,
        'jobs_with_embeddings': embedded,
        'companies': companies,
        'source_distribution': by_source,
        'seniority_distribution': by_seniority,
        'top_skills': top_skills,
    }
