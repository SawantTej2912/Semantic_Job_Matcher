"""
Candidate pooling for the eval set: union of the dense baseline top-k and a lexical (Postgres full-text) top-k.

Lexical ranking is computed on the fly over <schema>.searchable_jobs (title weight A, description weight B);
nothing is added to the snapshot schema. Pooling the dense top-k means the baseline's own top results are always
judged; the lexical leg adds candidates the baseline misses so recall is not measured against its own output only.
"""
import re
from typing import Dict, List

from services.db.postgres import connection
from services.evals.store import snapshot_schema
from services.resume.parser import ResumeDocument, parse_resume, render_for_embedding

_STOP = {'and', 'or', 'the', 'of', 'in', 'for', 'to', 'a', 'an', 'with', 'senior', 'junior', 'staff', 'lead', 'principal',
         'associate'}


def lexical_terms(doc: ResumeDocument, extra_titles: List[str]) -> List[str]:
    words: List[str] = []
    for text in list(extra_titles) + [s.name for s in doc.skills]:
        for w in re.findall(r"[A-Za-z][A-Za-z0-9]+", text):
            w = w.lower()
            if w not in _STOP and w not in words:
                words.append(w)
    return words[:40]


def dense_candidates(resume_text: str, k: int, schema: str) -> List[Dict]:
    """The baseline retrieval path (no LLM): parse -> render -> embed_query -> pgvector."""
    from app.services.vector_search import search_similar_jobs
    from services.embeddings.provider import get_provider
    doc = parse_resume(resume_text)
    query = render_for_embedding(doc)
    vec = get_provider().embed_query(query)
    return search_similar_jobs(vec, limit=k, schema=schema)


def lexical_candidates(terms: List[str], k: int, schema: str) -> List[str]:
    """Top-k job_uids by ts_rank_cd for an OR query over `terms`."""
    if not terms:
        return []
    tsq = ' | '.join(t for t in terms if re.fullmatch(r'[a-z0-9]+', t))
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"""
            SELECT job_uid FROM (
                SELECT job_uid,
                       ts_rank_cd(setweight(to_tsvector('english', coalesce(title, '')), 'A')
                                  || setweight(to_tsvector('english', coalesce(description_text, '')), 'B'),
                                  to_tsquery('english', %s)) AS rank
                FROM {schema}.searchable_jobs
            ) r WHERE rank > 0 ORDER BY rank DESC, job_uid LIMIT %s""", (tsq, k))
        return [r[0] for r in cur.fetchall()]


def pool_for_query(query: dict, eval_set: str, k_dense: int = 30, k_lex: int = 30) -> Dict:
    schema = snapshot_schema(eval_set)
    persona = query['persona']
    doc = parse_resume(query['resume_text'])
    dense = [j['id'] for j in dense_candidates(query['resume_text'], k_dense, schema)]
    terms = lexical_terms(doc, [persona.get('target_title', '')])
    lex = lexical_candidates(terms, k_lex, schema)
    pool = list(dict.fromkeys(dense + lex))
    return {'dense': dense, 'lexical': lex, 'pool': pool}


def fetch_jobs(job_uids: List[str], schema: str) -> Dict[str, dict]:
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"""SELECT job_uid, title, company, seniority, locations, workplace_type, description_text
                        FROM {schema}.jobs WHERE job_uid = ANY(%s)""", (list(job_uids),))
        return {u: {'job_uid': u, 'title': t, 'company': c, 'seniority': s, 'locations': l or [],
                    'workplace_type': w, 'description': d or ''} for u, t, c, s, l, w, d in cur.fetchall()}
