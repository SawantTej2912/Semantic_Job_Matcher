"""Match feedback (thumbs up/down + reason) and its human review. Notes are redacted before storage, never logged."""
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from services.feedback import store

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/feedback", tags=["feedback"])


class FeedbackIn(BaseModel):
    resume_id: str
    job_uid: str
    rating: int
    reason: Optional[str] = None
    note: Optional[str] = None
    request_id: Optional[str] = None


class ReviewIn(BaseModel):
    decision: str
    reviewer: Optional[str] = None


def _uuid(value: Optional[str], name: str) -> Optional[str]:
    if value is None:
        return None
    try:
        return str(UUID(value))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{name} is not a valid UUID")


def _guard(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except store.FeedbackError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except store.NotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:  # never echo the exception text: it could contain the note
        logger.error("feedback request failed: %s", type(e).__name__)
        raise HTTPException(status_code=500, detail=f"Feedback failed: {type(e).__name__}")


@router.post("")
def submit_feedback(body: FeedbackIn):
    resume_id = _uuid(body.resume_id, "resume_id")
    request_id = _uuid(body.request_id, "request_id")
    return _guard(store.upsert_feedback, resume_id, body.job_uid, body.rating, body.reason, body.note, request_id)


@router.get("/summary")
def feedback_summary(days: int = Query(30, ge=1, le=365)):
    return _guard(store.summary, days)


@router.get("/queue")
def feedback_queue(limit: int = Query(50, ge=1, le=200)):
    return {"items": _guard(store.queue, limit)}


@router.post("/{feedback_id}/review")
def review_feedback(feedback_id: int, body: ReviewIn):
    return _guard(store.review, feedback_id, body.decision, (body.reviewer or "user")[:40])
