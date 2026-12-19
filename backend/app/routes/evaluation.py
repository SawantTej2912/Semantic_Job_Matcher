"""
Serve latest offline retrieval evaluation metrics (written by evaluate_retrieval.py).
"""
import json
import os
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])


def _evaluation_json_path() -> str:
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    return os.path.join(project_root, "backend", "data", "evaluation_latest.json")


@router.get("/latest")
async def get_latest_evaluation():
    """
    Return JSON produced by backend/scripts/evaluate_retrieval.py.
    """
    path = _evaluation_json_path()
    if not os.path.isfile(path):
        raise HTTPException(
            status_code=404,
            detail="No evaluation file yet. Run: python backend/scripts/evaluate_retrieval.py (from repo root, with PYTHONPATH set).",
        )
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=500, detail=f"Invalid evaluation JSON: {e}") from e


# ---- human audit of LLM labels (roadmap 1.c) -------------------------------------------------

class AuditLabel(BaseModel):
    eval_set: str = "v1"
    query_id: str
    job_uid: str
    grade: int = Field(ge=0, le=3)


@router.get("/audit/next")
def audit_next(eval_set: str = "v1", queue: str = "sample"):
    """Next audit pair without the LLM grade, plus progress (done/total). queue=sample is the blind stratified audit;
    queue=priority is the review queue (LLM grade 3 first, then product top-10, then grade 2)."""
    from services.evals import audit, pooling, store
    if queue not in ("sample", "priority"):
        raise HTTPException(status_code=400, detail="queue must be 'sample' or 'priority'")
    try:
        item = audit.next_priority_item(eval_set) if queue == "priority" else audit.next_item(eval_set)
        schema = store.snapshot_schema(eval_set)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    out = {"done": item["done"], "total": item["total"], "pair": None}
    if item["pair"]:
        qid, uid = item["pair"]
        query = next(q for q in store.load_queries(eval_set) if q["query_id"] == qid)
        job = pooling.fetch_jobs([uid], schema)[uid]
        persona = query["persona"]
        out["pair"] = {
            "query_id": qid, "job_uid": uid,
            "persona": {k: persona[k] for k in ("target_title", "seniority", "years_experience", "skills",
                                                "location", "workplace_preference", "family")},
            "resume_text": query["resume_text"],
            "job": {**job, "description": " ".join(job["description"].split())[:2500]},
        }
    return out


@router.post("/audit/label")
def audit_label(body: AuditLabel):
    from services.evals import audit, store
    store.add_labels(body.eval_set, body.query_id, [{"job_uid": body.job_uid, "grade": body.grade}],
                     source="human", labeler=audit.LABELER)
    return {"ok": True}


@router.get("/audit/agreement")
def audit_agreement(eval_set: str = "v1", audit_only: bool = False):
    from services.evals import audit
    return audit.agreement_for_set(eval_set, audit_only=audit_only) or {"n": 0}
