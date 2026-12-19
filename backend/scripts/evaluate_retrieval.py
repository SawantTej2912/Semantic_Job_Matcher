#!/usr/bin/env python3
"""
Offline retrieval evaluation: synthetic ideal resumes vs semantic job search.

NOTE: this is a smoke test, not the Phase 1 benchmark. "synthetic" mode is circular (the
resume is generated from the target posting), and "title" mode only checks that a job's own
title retrieves it. Run against a frozen snapshot (--schema eval_v1), never the live corpus.

Run from repository root with project on PYTHONPATH, e.g.:

  docker compose exec backend python scripts/evaluate_retrieval.py

Or locally:

  cd /path/to/Semantic_Job_Matcher
  PYTHONPATH=$PWD:$PWD/backend python backend/scripts/evaluate_retrieval.py

(Use PYTHONPATH=$PWD:$PWD/backend if your shell expands $PWD.)

Requires: Postgres with a frozen snapshot. Synthetic mode also needs an LLM provider (see docs/guides/llm-providers.md).

Note: synthetic mode uses task eval_generate (default chain groq -> gemini -> ollama); override with
LLM_ROUTE_EVAL_GENERATE. Responses are cached, so re-runs are cheap.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

import numpy as np

# --- path setup (matches backend Docker: PYTHONPATH=/app:/app/backend) ---
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.abspath(os.path.join(_SCRIPT_DIR, "..", ".."))
_BACKEND_ROOT = os.path.join(_PROJECT_ROOT, "backend")
for p in (_PROJECT_ROOT, _BACKEND_ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.services.vector_search import search_similar_jobs  # noqa: E402
from services.db.postgres import connection  # noqa: E402
from services.embeddings.provider import get_provider  # noqa: E402


OUTPUT_REL = os.path.join("backend", "data", "evaluation_latest.json")


def _output_path() -> str:
    return os.path.join(_PROJECT_ROOT, OUTPUT_REL)


def load_searchable_jobs(schema: str) -> List[Dict[str, Any]]:
    """Searchable (canonical) jobs that have a vector for the active embedding model."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"""SELECT j.job_uid, j.title, j.company, j.locations, j.description_text, j.skills
                FROM {schema}.searchable_jobs j
                JOIN {schema}.job_embeddings e ON e.job_uid = j.job_uid AND e.model_id = %s
                ORDER BY j.job_uid""",
            (get_provider().model_id,),
        )
        return [
            {"id": r[0], "position": r[1], "company": r[2], "location": ", ".join(r[3] or []),
             "description": r[4], "skills": r[5] or [], "summary": ""}
            for r in cur.fetchall()
        ]


def sample_ground_truth_jobs(
    jobs: List[Dict[str, Any]], k: int, seed: int | None
) -> List[Dict[str, Any]]:
    if len(jobs) < k:
        raise ValueError(
            f"Need at least {k} embedded jobs; found {len(jobs)}."
        )
    rng = random.Random(seed)
    return rng.sample(jobs, k)


def generate_synthetic_ideal_resume(job: Dict[str, Any]) -> str:
    """
    Ground-truth proxy: an LLM (task eval_generate) generates a resume tailored to this posting.
    """
    # Imported lazily so title mode runs without the LLM layer configured.
    from services import llm

    if not llm.is_available("eval_generate"):
        raise RuntimeError(
            "No LLM provider configured for eval_generate. Set GROQ_API_KEY, GEMINI_API_KEYS, or run Ollama."
        )

    position = (job.get("position") or "").strip()
    company = (job.get("company") or "").strip()
    location = (job.get("location") or "").strip()
    desc = (job.get("description") or "")[:12000]
    skills = job.get("skills") or []
    skills_str = ", ".join(skills) if isinstance(skills, list) else str(skills)
    summary = (job.get("summary") or "").strip()

    prompt = f"""You are writing a realistic candidate resume (plain text only, no markdown fences) for someone who is an ideal fit for this job.

Job title: {position}
Company: {company}
Location: {location}
Extracted skills (hints): {skills_str}
Brief summary: {summary}

Full job description:
{desc}

Write a first-person resume with: Professional Summary, Work Experience (with bullets aligned to the role), Technical Skills, and Education.
Use concrete technologies from the posting. Do not invent employers beyond plausible generic names if needed.
Output only the resume text."""

    result = llm.complete("eval_generate", prompt=prompt, max_tokens=2000, temperature=0.35)
    return result.text.strip()


def rank_of_source(
    ranked_ids: List[str], source_id: str
) -> int | None:
    try:
        return ranked_ids.index(source_id) + 1  # 1-based rank
    except ValueError:
        return None


def metrics_for_rank(rank: int | None) -> Tuple[float, float, float]:
    """
    Single-relevant IR metrics:
    - Hit Rate@1: 1 if rank == 1 else 0
    - Precision@3: |rel ∩ top3| / 3  -> 1/3 if rank <= 3 else 0
    - Recall@5: |rel ∩ top5| / 1    -> 1 if rank <= 5 else 0
    """
    if rank is None:
        return 0.0, 0.0, 0.0
    hit1 = 1.0 if rank == 1 else 0.0
    p3 = (1.0 / 3.0) if rank <= 3 else 0.0
    r5 = 1.0 if rank <= 5 else 0.0
    return hit1, p3, r5


def run_evaluation(
    sample_size: int = 10,
    seed: int | None = None,
    search_limit: int = 200,
    sleep_between_jobs: float = 0.0,
    schema: str = "eval_v1",
    query_mode: str = "title",
) -> Dict[str, Any]:
    all_jobs = load_searchable_jobs(schema)
    corpus_n = len(all_jobs)
    provider = get_provider()
    sampled = sample_ground_truth_jobs(all_jobs, sample_size, seed)

    per_query: List[Dict[str, Any]] = []
    hit1_list: List[float] = []
    p3_list: List[float] = []
    r5_list: List[float] = []

    for i, job in enumerate(sampled):
        source_id = job["id"]
        if query_mode == "synthetic":
            query_text = generate_synthetic_ideal_resume(job)
        else:
            query_text = job["position"]
        query_embedding = provider.embed_query(query_text)
        results = search_similar_jobs(
            query_embedding=query_embedding,
            limit=search_limit,
            min_similarity=-1.0,
            filters=None,
            schema=schema,
        )
        ranked_ids = [r["id"] for r in results]
        rank = rank_of_source(ranked_ids, source_id)
        h1, p3, r5 = metrics_for_rank(rank)

        hit1_list.append(h1)
        p3_list.append(p3)
        r5_list.append(r5)

        per_query.append(
            {
                "source_job_id": source_id,
                "position": job.get("position"),
                "company": job.get("company"),
                "rank": rank,
                "hit_rate_at_1": h1,
                "precision_at_3": p3,
                "recall_at_5": r5,
                "top_5_ids": ranked_ids[:5],
            }
        )

        if sleep_between_jobs > 0 and i < len(sampled) - 1:
            time.sleep(sleep_between_jobs)

    out: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "num_queries": sample_size,
        "corpus_size": corpus_n,
        "schema": schema,
        "query_mode": query_mode,
        "embedding_model": provider.model_id,
        "random_seed": seed,
        "metrics": {
            "hit_rate_at_1": float(np.mean(hit1_list)) if hit1_list else 0.0,
            "precision_at_3": float(np.mean(p3_list)) if p3_list else 0.0,
            "recall_at_5": float(np.mean(r5_list)) if r5_list else 0.0,
        },
        "per_query": per_query,
    }
    return out


def print_summary_table(payload: Dict[str, Any]) -> None:
    m = payload["metrics"]
    lines = [
        "",
        f"Retrieval evaluation ({payload['query_mode']} query → semantic search)",
        "=" * 60,
        f"{'Metric':<22} {'Mean':>12}",
        "-" * 36,
        f"{'Hit Rate@1':<22} {m['hit_rate_at_1']:12.4f}",
        f"{'Precision@3':<22} {m['precision_at_3']:12.4f}",
        f"{'Recall@5':<22} {m['recall_at_5']:12.4f}",
        "-" * 36,
        f"Queries: {payload['num_queries']}  |  Corpus: {payload['corpus_size']} jobs  |  "
        f"Schema: {payload['schema']}  |  Mode: {payload['query_mode']}",
        f"Written: {payload['generated_at']}",
        "",
    ]
    print("\n".join(lines))


def main() -> None:
    os.environ.setdefault('LLM_EVAL_MODE', 'true')  # enables eval_* LLM tasks (synthetic data only)
    parser = argparse.ArgumentParser(description="Evaluate semantic retrieval with synthetic resumes.")
    parser.add_argument(
        "--sample-size",
        type=int,
        default=10,
        help="Number of random source jobs (each needs 1 generate + 1 embed; mind free-tier daily caps)",
    )
    parser.add_argument(
        "--sleep-between-jobs",
        type=float,
        default=0.0,
        help="Extra seconds to sleep between queries (reduces burst rate limits)",
    )
    parser.add_argument("--seed", type=int, default=None, help="RNG seed for job sampling")
    parser.add_argument("--schema", default="eval_v1", help="Frozen snapshot schema to evaluate against")
    parser.add_argument(
        "--query-mode",
        choices=["title", "synthetic"],
        default="title",
        help="title: job title as query (no LLM); synthetic: LLM-generated resume (circular)",
    )
    parser.add_argument(
        "--search-limit",
        type=int,
        default=100,
        help="Max jobs to rank per query (rank beyond this counts as a miss)",
    )
    args = parser.parse_args()

    os.makedirs(os.path.dirname(_output_path()), exist_ok=True)
    payload = run_evaluation(
        sample_size=args.sample_size,
        seed=args.seed,
        search_limit=args.search_limit,
        sleep_between_jobs=args.sleep_between_jobs,
        schema=args.schema,
        query_mode=args.query_mode,
    )

    out_path = _output_path()
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    print_summary_table(payload)
    print(f"Saved: {out_path}")


if __name__ == "__main__":
    main()
