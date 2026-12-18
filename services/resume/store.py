"""Persistence for parsed resumes and per-upload traces."""
import uuid
from typing import Dict, List, Optional

from psycopg2.extras import Json, RealDictCursor

from services.db.postgres import connection
from services.resume.parser import ResumeDocument


def upsert_resume(pdf_sha256: str, page_count: int, extracted_text: str, doc: ResumeDocument) -> str:
    """Insert or refresh the parsed fields for this PDF; returns resume_id."""
    data = doc.model_dump()
    contact = data.pop('contact')
    with connection() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO resumes (pdf_sha256, parser_version, page_count, extracted_text, document, contact)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (pdf_sha256) DO UPDATE SET
                parser_version = EXCLUDED.parser_version, page_count = EXCLUDED.page_count,
                extracted_text = EXCLUDED.extracted_text, document = EXCLUDED.document,
                contact = EXCLUDED.contact, updated_at = NOW()
            RETURNING resume_id
        """, (pdf_sha256, doc.parser_version, page_count, extracted_text, Json(data), Json(contact)))
        return str(cur.fetchone()[0])


def insert_trace(endpoint: str, resume_id: Optional[str], parser_version: Optional[int], stats: Dict,
                 matches: List[Dict], timings_ms: Dict, error: Optional[str] = None,
                 trace_id: Optional[str] = None) -> str:
    trace_id = trace_id or str(uuid.uuid4())
    with connection() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO resume_traces (trace_id, resume_id, endpoint, parser_version, stats, matches, timings_ms, error)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (trace_id, resume_id, endpoint, parser_version, Json(stats), Json(matches), Json(timings_ms), error))
    return trace_id


def list_traces(limit: int = 20) -> List[Dict]:
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT trace_id::text, resume_id::text, endpoint, created_at, parser_version, stats, matches,
                   timings_ms, error
            FROM resume_traces ORDER BY created_at DESC LIMIT %s
        """, (limit,))
        rows = cur.fetchall()
    for r in rows:
        r['created_at'] = r['created_at'].isoformat()
    return rows


def get_resume(resume_id: str) -> Optional[Dict]:
    """Document + contact + latest trace stats (not the extracted text)."""
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT resume_id::text, pdf_sha256, parser_version, page_count, document, contact,
                   created_at, updated_at,
                   (SELECT t.stats FROM resume_traces t WHERE t.resume_id = r.resume_id
                    ORDER BY t.created_at DESC LIMIT 1) AS stats
            FROM resumes r WHERE resume_id = %s
        """, (resume_id,))
        row = cur.fetchone()
    if row:
        row['created_at'] = row['created_at'].isoformat()
        row['updated_at'] = row['updated_at'].isoformat()
    return row


def delete_resume(resume_id: str) -> bool:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM resumes WHERE resume_id = %s", (resume_id,))
        return cur.rowcount > 0
