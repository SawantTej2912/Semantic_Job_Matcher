"""
Search API routes for semantic job search.
"""
from fastapi import APIRouter, HTTPException, Query
from typing import List
import time
import sys
import os

# Add project root to path for services imports
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../..'))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from app.models.search import (
    SearchQuery,
    SearchResponse,
    JobResult,
    SimilarJobsQuery,
    SimilarJobsResponse
)
from app.services.vector_search import (
    EmptyIndexError,
    corpus_stats,
    search_similar_jobs,
    find_similar_to_job,
    get_job_by_id
)
from services.embeddings.provider import get_provider
from services.retrieval import pipeline
from services.observability import trace as obs_trace


router = APIRouter(prefix="/api/search", tags=["search"])


@router.post("/semantic", response_model=SearchResponse)
async def semantic_search(query: SearchQuery):
    """
    Semantic job search using natural language queries.
    
    Converts the query to an embedding and finds similar jobs.
    
    Example queries:
    - "Python machine learning engineer"
    - "Senior DevOps with Kubernetes experience"
    - "Remote frontend developer React"
    """
    start_time = time.time()
    
    try:
        # Embed the query with the same model that embedded the corpus
        t_embed = time.time()
        query_embedding = get_provider().embed_query(query.query)
        embed_ms = (time.time() - t_embed) * 1000
        
        # Prepare filters
        filters = {}
        if query.seniority:
            filters['seniority'] = query.seniority
        if query.skills:
            filters['skills'] = query.skills
        if query.workplace_type:
            filters['workplace_type'] = query.workplace_type
        
        # Search for similar jobs
        # Same switches as the resume path; a free-text query has no parsed resume, so only the diversity cap applies.
        cfg = pipeline.config_from_env()
        t_search = time.time()
        results = pipeline.retrieve(
            query_embedding, None, pipeline.RetrievalConfig(diversity_cap=cfg.diversity_cap), limit=query.limit,
            min_similarity=query.min_similarity, filters=filters if filters else None
        )
        
        obs_trace.record_stages({"embed": embed_ms, "search": (time.time() - t_search) * 1000})

        # Calculate processing time
        processing_time = (time.time() - start_time) * 1000  # Convert to ms
        
        return SearchResponse(
            query=query.query,
            results=[JobResult(**job) for job in results],
            count=len(results),
            processing_time_ms=round(processing_time, 2)
        )
        
    except EmptyIndexError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        obs_trace.set_error_kind(type(e).__name__)
        raise HTTPException(
            status_code=500,
            detail=f"Search failed: {str(e)}"
        )


@router.post("/similar", response_model=SimilarJobsResponse)
async def find_similar_jobs(query: SimilarJobsQuery):
    """
    Find jobs similar to a specific job.
    
    Useful for "More jobs like this" functionality.
    """
    try:
        # Find similar jobs
        results = find_similar_to_job(
            job_id=query.job_id,
            limit=query.limit
        )
        
        if not results and not get_job_by_id(query.job_id):
            raise HTTPException(
                status_code=404,
                detail=f"Job with ID '{query.job_id}' not found"
            )
        
        return SimilarJobsResponse(
            reference_job_id=query.job_id,
            results=[JobResult(**job) for job in results],
            count=len(results)
        )
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to find similar jobs: {str(e)}"
        )


@router.get("/job/{job_id}")
async def get_job(job_id: str):
    """
    Get a specific job by ID.
    
    Returns full job details including description.
    """
    try:
        job = get_job_by_id(job_id)
        
        if not job:
            raise HTTPException(
                status_code=404,
                detail=f"Job with ID '{job_id}' not found"
            )
        
        return job
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve job: {str(e)}"
        )


@router.get("/stats")
async def get_search_stats():
    """
    Get statistics about the search index (searchable jobs, embedding coverage, distributions).
    """
    try:
        return corpus_stats()
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to get stats: {str(e)}"
        )
