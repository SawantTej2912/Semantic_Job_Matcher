"""Ops summary: request and LLM-call aggregates (numbers only) for the dashboard."""
from fastapi import APIRouter, HTTPException, Query

from services.observability import ops

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/summary")
def ops_summary(days: int = Query(7, ge=1, le=365)):
    """Per endpoint and mode: requests, error rate, p50/p90 total and per stage (flagged against
    config/latency_budget.json); per task/provider: calls, errors, latency, tokens, cache hits, pii_guard skips, cost."""
    try:
        return ops.summary(days)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ops summary failed: {type(e).__name__}")
