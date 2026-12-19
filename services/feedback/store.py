"""
Match feedback (thumbs up/down + reason) stored in Postgres (migration 007).

The free-text note is redacted with the resume's own contact details before it is stored; only the redacted text
is ever kept, returned or shown to a reviewer, and it is never logged. Feedback is aggregated for "what to fix next"
and is never copied into eval data (docs/guides/feedback.md).
"""
import re
from typing import Dict, List, Optional

from psycopg2.extras import RealDictCursor

from services.db.postgres import connection
from services.resume.parser import Contact
from services.resume.redact import redact

REASONS = ('wrong_role', 'wrong_seniority', 'wrong_location', 'missing_key_skills', 'company_repeat',
           'posting_stale', 'other')
NOTE_MAX = 280
DECISIONS = {'accept': 'accepted', 'reject': 'rejected'}


class FeedbackError(ValueError):
    """Invalid input (HTTP 400)."""


class NotFoundError(LookupError):
    """Unknown resume / job / feedback id (HTTP 404)."""


def clean_note(note: Optional[str], contact: Optional[dict]) -> Optional[str]:
    """Validate length, strip control characters and redact PII; returns None for an empty note."""
    if note is None:
        return None
    if len(note) > NOTE_MAX:
        raise FeedbackError(f"note is longer than {NOTE_MAX} characters")
    text = ' '.join(re.sub(r'[\x00-\x1f\x7f]', ' ', note).split())
    if not text:
        return None
    redacted, _ = redact(text, Contact(**(contact or {})))
    return redacted[:NOTE_MAX]


def validate(rating, reason: Optional[str], note: Optional[str]) -> None:
    if isinstance(rating, bool) or rating not in (-1, 1):
        raise FeedbackError("rating must be -1 (thumbs down) or 1 (thumbs up)")
    if reason is not None and reason not in REASONS:
        raise FeedbackError(f"reason must be one of {', '.join(REASONS)}")
    if rating == 1 and (reason is not None or note):
        raise FeedbackError("reason and note are only accepted with a thumbs down")
    if note is not None and len(note) > NOTE_MAX:
        raise FeedbackError(f"note is longer than {NOTE_MAX} characters")


def _rank_and_similarity(cur, resume_id: str, job_uid: str):
    """Rank / similarity of this job in the resume's most recent match trace that contains it (server-side truth)."""
    cur.execute("""
        SELECT m->>'rank', m->>'similarity'
        FROM resume_traces t, jsonb_array_elements(COALESCE(t.matches, '[]'::jsonb)) m
        WHERE t.resume_id = %s AND t.endpoint = 'match' AND m->>'job_uid' = %s
        ORDER BY t.created_at DESC LIMIT 1
    """, (resume_id, job_uid))
    row = cur.fetchone()
    if not row:
        return None, None
    return (int(row[0]) if row[0] is not None else None), (float(row[1]) if row[1] is not None else None)


def upsert_feedback(resume_id: str, job_uid: str, rating: int, reason: Optional[str] = None,
                    note: Optional[str] = None, request_id: Optional[str] = None) -> Dict:
    """Insert or update (re-vote) the single feedback row for (resume, job); a re-vote returns to 'pending'."""
    validate(rating, reason, note)
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT contact FROM resumes WHERE resume_id = %s", (resume_id,))
        row = cur.fetchone()
        if not row:
            raise NotFoundError("resume not found")
        contact = row[0]
        cur.execute("SELECT 1 FROM jobs WHERE job_uid = %s", (job_uid,))
        if not cur.fetchone():
            raise NotFoundError("job not found")
        stored_note = clean_note(note, contact) if rating == -1 else None
        rank, similarity = _rank_and_similarity(cur, resume_id, job_uid)
        cur.execute("""
            INSERT INTO match_feedback (request_id, resume_id, job_uid, rank, similarity, rating, reason, note)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (resume_id, job_uid) DO UPDATE SET
                request_id = EXCLUDED.request_id, rank = COALESCE(EXCLUDED.rank, match_feedback.rank),
                similarity = COALESCE(EXCLUDED.similarity, match_feedback.similarity),
                rating = EXCLUDED.rating, reason = EXCLUDED.reason, note = EXCLUDED.note,
                created_at = NOW(), review_status = 'pending', reviewed_at = NULL, reviewer = NULL
            RETURNING id, rating, reason, note, rank, review_status
        """, (request_id, resume_id, job_uid, rank, similarity, rating, reason if rating == -1 else None, stored_note))
        fid, r, rs, nt, rk, status = cur.fetchone()
    return {'id': fid, 'rating': r, 'reason': rs, 'note': nt, 'rank': rk, 'review_status': status}


def review(feedback_id: int, decision: str, reviewer: str = 'user') -> Dict:
    if decision not in DECISIONS:
        raise FeedbackError("decision must be 'accept' or 'reject'")
    with connection() as conn, conn.cursor() as cur:
        cur.execute("""UPDATE match_feedback SET review_status = %s, reviewed_at = NOW(), reviewer = %s
                       WHERE id = %s RETURNING id, review_status""", (DECISIONS[decision], reviewer, feedback_id))
        row = cur.fetchone()
    if not row:
        raise NotFoundError("feedback not found")
    return {'id': row[0], 'review_status': row[1]}


def queue(limit: int = 50) -> List[Dict]:
    """Pending feedback for the reviewer: job title/company, rating, reason and the redacted note (no resume data)."""
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT f.id, f.created_at, f.job_uid, j.title, j.company, f.rank, f.similarity, f.rating, f.reason, f.note
            FROM match_feedback f LEFT JOIN jobs j USING (job_uid)
            WHERE f.review_status = 'pending' ORDER BY f.created_at ASC LIMIT %s
        """, (limit,))
        rows = cur.fetchall()
    for r in rows:
        r['created_at'] = r['created_at'].isoformat()
    return rows


def _aggregate(cur, extra_where: str, params: list) -> Dict:
    cur.execute(f"""
        SELECT count(*) FILTER (WHERE rating = 1), count(*) FILTER (WHERE rating = -1)
        FROM match_feedback WHERE created_at >= NOW() - make_interval(days => %s) {extra_where}""", params)
    up, down = cur.fetchone()
    cur.execute(f"""
        SELECT COALESCE(reason, 'unspecified'), count(*) FROM match_feedback
        WHERE rating = -1 AND created_at >= NOW() - make_interval(days => %s) {extra_where} GROUP BY 1 ORDER BY 2 DESC""",
                params)
    reasons = {k: n for k, n in cur.fetchall()}
    cur.execute(f"""
        SELECT rank, count(*), count(*) FILTER (WHERE rating = -1) FROM match_feedback
        WHERE rank IS NOT NULL AND created_at >= NOW() - make_interval(days => %s) {extra_where}
        GROUP BY rank ORDER BY rank""", params)
    by_rank = [{'rank': r, 'n': n, 'down': d, 'down_rate': round(d / n, 3) if n else None}
               for r, n, d in cur.fetchall()]
    total = up + down
    return {'total': total, 'up': up, 'down': down, 'down_rate': round(down / total, 3) if total else None,
            'reasons': reasons, 'by_rank': by_rank}


def summary(days: int = 30) -> Dict:
    """Counts by rating and reason, thumbs-down rate by rank, and the same for accepted-only feedback."""
    with connection() as conn, conn.cursor() as cur:
        out = {'days': days, **_aggregate(cur, '', [days])}
        out['accepted'] = _aggregate(cur, "AND review_status = 'accepted'", [days])
        cur.execute("""SELECT review_status, count(*) FROM match_feedback
                       WHERE created_at >= NOW() - make_interval(days => %s) GROUP BY 1""", [days])
        out['review_status'] = {k: n for k, n in cur.fetchall()}
    return out
