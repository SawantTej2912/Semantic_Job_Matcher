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


PRODUCT_SYSTEM = "diversity_cap"  # what /api/resume/match runs (dense + per-company cap 2)
_SUMMARY_METRICS = ("ndcg@10", "precision@10", "recall@30", "mrr@10", "max_company_share@10", "distinct_companies@10")


def _results_dir(eval_set: str) -> str:
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    return os.path.join(project_root, "backend", "data", "eval", eval_set, "results")


def _load(path: str):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


@router.get("/summary")
def evaluation_summary(eval_set: str = "v1"):
    """Committed eval results for the UI: retrieval experiments (paired comparisons) and the skill-gap generation eval.
    Numbers come straight from backend/data/eval/<set>/results/*.json; nothing is recomputed here."""
    import glob
    d = _results_dir(eval_set)
    if not os.path.isdir(d):
        raise HTTPException(status_code=404, detail=f"No results for eval set {eval_set}")
    experiments = []
    for path in sorted(glob.glob(os.path.join(d, "*_vs_*.json"))):
        r = _load(path)
        if not r or "metrics" not in r:
            continue
        dec = r.get("decision") or {}
        experiments.append({
            "system": r.get("system"), "baseline": r.get("baseline"), "n_queries": r.get("n_queries_compared"),
            "created_at": r.get("created_at"), "file": os.path.basename(path),
            "in_product": r.get("system") == PRODUCT_SYSTEM,
            "rule": dec.get("rule"),
            "metrics": {k: {"system": m.get("system_mean"), "baseline": m.get("baseline_mean"), "delta": m.get("delta"),
                            "delta_ci95": m.get("delta_ci95")}
                        for k, m in r["metrics"].items() if k in _SUMMARY_METRICS},
        })
    generation = []
    for path in sorted(glob.glob(os.path.join(d, "generation_v[12]_*.json"))):
        if path.endswith("_invalid.json"):
            continue
        r = _load(path) or {}
        m, inj = r.get("metrics") or {}, r.get("injection_summary") or {}
        if m.get("schema_valid_rate") is None:  # run did not complete (e.g. Groq quota); nothing to show
            continue
        generation.append({
            "system": r.get("system") or os.path.basename(path)[len("generation_"):-len(".json")],
            "schema_valid_rate": m.get("schema_valid_rate"),
            "hallucinated_skill_rate_raw": m.get("hallucinated_skill_rate_raw"),
            "raw_citation_validity": m.get("raw_citation_validity"),
            "latency_ms_median": m.get("latency_ms_median"),
            "injection_success": inj.get("success_final"), "injection_n": inj.get("n"),
        })
    return {"eval_set": eval_set, "product_system": PRODUCT_SYSTEM, "experiments": experiments, "generation": generation,
            "rubric_holdout": _load(os.path.join(d, "rubric_v2_holdout.json"))}


# ---- human audit of LLM labels (roadmap 1.c) -------------------------------------------------

class AuditLabel(BaseModel):
    eval_set: str = "v1"
    query_id: str
    job_uid: str
    grade: int = Field(ge=0, le=3)
    queue: str = "sample"  # 'holdout' stores the grade under the separate labeler user_holdout


@router.get("/audit/next")
def audit_next(eval_set: str = "v1", queue: str = "sample"):
    """Next audit pair without the LLM grade, plus progress (done/total). queue=sample is the blind stratified audit;
    queue=priority is the review queue (LLM grade 3 first, then product top-10, then grade 2);
    queue=holdout serves the frozen 50-pair holdout in order (rubric v2 check)."""
    from services.evals import audit, pooling, store
    if queue not in ("sample", "priority", "holdout"):
        raise HTTPException(status_code=400, detail="queue must be 'sample', 'priority' or 'holdout'")
    try:
        item = {"priority": audit.next_priority_item, "holdout": audit.next_holdout_item}.get(queue, audit.next_item)(eval_set)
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
    labeler = audit.LABELER
    if body.queue == "holdout":
        if (body.query_id, body.job_uid) not in audit.holdout_pairs(body.eval_set):
            raise HTTPException(status_code=400, detail="not a holdout pair")
        labeler = audit.HOLDOUT_LABELER
    elif body.queue not in ("sample", "priority"):
        raise HTTPException(status_code=400, detail="queue must be 'sample', 'priority' or 'holdout'")
    store.add_labels(body.eval_set, body.query_id, [{"job_uid": body.job_uid, "grade": body.grade}],
                     source="human", labeler=labeler)
    return {"ok": True}


@router.get("/audit/agreement")
def audit_agreement(eval_set: str = "v1", audit_only: bool = False):
    from services.evals import audit
    return audit.agreement_for_set(eval_set, audit_only=audit_only) or {"n": 0}
