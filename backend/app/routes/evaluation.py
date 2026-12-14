"""
Serve latest offline retrieval evaluation metrics (written by evaluate_retrieval.py).
"""
import json
import os
from fastapi import APIRouter, HTTPException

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
