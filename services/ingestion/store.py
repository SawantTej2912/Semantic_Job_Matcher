"""
Database writes for ingestion: posting upserts, run bookkeeping, freshness, dedup groups.

Both the Kafka consumer and the --direct pipeline call this module, so the two paths
behave identically.
"""
import hashlib
import json
from datetime import datetime
from typing import Iterable, List, Optional

from psycopg2.extras import Json

from services.db.postgres import connection
from services.ingestion.dedup import DedupCandidate, company_key, group_duplicates
from services.ingestion.models import JobPosting

# A posting missing from this many consecutive successful board fetches is closed.
CLOSE_AFTER_MISSED_FETCHES = 2


def _payload_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def ensure_run(run_id: str, source: str, board: str, started_at: Optional[datetime] = None) -> None:
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO ingestion_runs (run_id, source, board, started_at)
               VALUES (%s, %s, %s, COALESCE(%s, NOW())) ON CONFLICT (run_id) DO NOTHING""",
            (run_id, source, board, started_at),
        )


def upsert_posting(run_id: str, posting: JobPosting, payload: dict) -> str:
    """Insert or refresh one posting. Returns 'new', 'updated' or 'unchanged'."""
    uid = posting.job_uid
    content_hash = posting.content_hash
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO raw_postings (job_uid, source, board, payload, payload_hash, fetched_at)
               VALUES (%s, %s, %s, %s, %s, NOW())
               ON CONFLICT (job_uid) DO UPDATE SET payload = EXCLUDED.payload,
                   payload_hash = EXCLUDED.payload_hash, fetched_at = EXCLUDED.fetched_at""",
            (uid, posting.source, posting.board, Json(payload), _payload_hash(payload)),
        )
        cur.execute("SELECT content_hash FROM jobs WHERE job_uid = %s", (uid,))
        row = cur.fetchone()
        status = 'new' if row is None else ('unchanged' if row[0] == content_hash else 'updated')
        cur.execute(
            """INSERT INTO jobs (
                   job_uid, source, board, source_job_id, company, company_key, title, department,
                   employment_type, workplace_type, is_remote, locations, description_text,
                   description_html, sections, compensation, apply_url, language, skills, seniority,
                   content_hash, normalization_version, source_posted_at, source_updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                       %s, %s, %s, %s)
               ON CONFLICT (job_uid) DO UPDATE SET
                   company = EXCLUDED.company, company_key = EXCLUDED.company_key,
                   title = EXCLUDED.title, department = EXCLUDED.department,
                   employment_type = EXCLUDED.employment_type, workplace_type = EXCLUDED.workplace_type,
                   is_remote = EXCLUDED.is_remote, locations = EXCLUDED.locations,
                   description_text = EXCLUDED.description_text, description_html = EXCLUDED.description_html,
                   sections = EXCLUDED.sections, compensation = EXCLUDED.compensation,
                   apply_url = EXCLUDED.apply_url, language = EXCLUDED.language,
                   skills = EXCLUDED.skills, seniority = EXCLUDED.seniority,
                   content_hash = EXCLUDED.content_hash,
                   normalization_version = EXCLUDED.normalization_version,
                   source_posted_at = EXCLUDED.source_posted_at,
                   source_updated_at = EXCLUDED.source_updated_at,
                   last_seen_at = NOW(), missed_fetches = 0, is_active = TRUE, closed_at = NULL""",
            (
                uid, posting.source, posting.board, posting.source_job_id, posting.company,
                company_key(posting.company), posting.title, posting.department, posting.employment_type,
                posting.workplace_type, posting.is_remote, posting.locations, posting.description_text,
                posting.description_html, Json([s.model_dump() for s in posting.sections]),
                Json(posting.compensation.model_dump()) if posting.compensation else None,
                posting.apply_url, posting.language, posting.skills, posting.seniority, content_hash,
                posting.normalization_version, posting.source_posted_at, posting.source_updated_at,
            ),
        )
        cur.execute(f"UPDATE ingestion_runs SET {status} = {status} + 1 WHERE run_id = %s", (run_id,))
    return status


def complete_board(run_id: str, source: str, board: str, seen_uids: Iterable[str],
                   fetched: int, filtered: int) -> int:
    """Close postings that disappeared from a complete board fetch; returns number closed."""
    seen = list(seen_uids)
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE jobs SET missed_fetches = missed_fetches + 1
               WHERE source = %s AND board = %s AND is_active AND NOT (job_uid = ANY(%s))""",
            (source, board, seen),
        )
        cur.execute(
            """UPDATE jobs SET is_active = FALSE, closed_at = NOW()
               WHERE source = %s AND board = %s AND is_active AND missed_fetches >= %s""",
            (source, board, CLOSE_AFTER_MISSED_FETCHES),
        )
        closed = cur.rowcount
        cur.execute(
            """UPDATE ingestion_runs SET status = 'succeeded', finished_at = NOW(),
                   fetched = %s, filtered = %s, closed = %s WHERE run_id = %s""",
            (fetched, filtered, closed, run_id),
        )
        cur.execute("SELECT DISTINCT company_key FROM jobs WHERE source = %s AND board = %s", (source, board))
        companies = [row[0] for row in cur.fetchall()]
    for key in companies:
        refresh_dup_groups(key)
    return closed


def fail_board(run_id: str, error: str) -> None:
    """A failed fetch never closes postings."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE ingestion_runs SET status = 'failed', finished_at = NOW(), error = %s WHERE run_id = %s",
            (error[:2000], run_id),
        )


def refresh_dup_groups(key: str) -> None:
    """Recompute near-duplicate groups for one company across all sources."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT job_uid, source, title, description_text, locations, first_seen_at, source_posted_at,
                      seniority
               FROM jobs WHERE company_key = %s AND is_active ORDER BY job_uid""",
            (key,),
        )
        candidates = [DedupCandidate(*row) for row in cur.fetchall()]
        groups = group_duplicates(candidates)
        if groups:
            cur.execute(
                """UPDATE jobs AS j SET dup_group_id = g.group_id
                   FROM unnest(%s::text[], %s::text[]) AS g(job_uid, group_id)
                   WHERE j.job_uid = g.job_uid AND j.dup_group_id IS DISTINCT FROM g.group_id""",
                (list(groups.keys()), list(groups.values())),
            )


def board_run_history(source: str, board: str, limit: int = 5) -> List[tuple]:
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT run_id, status, fetched, new, updated, unchanged, closed, started_at
               FROM ingestion_runs WHERE source = %s AND board = %s ORDER BY started_at DESC LIMIT %s""",
            (source, board, limit),
        )
        return cur.fetchall()
