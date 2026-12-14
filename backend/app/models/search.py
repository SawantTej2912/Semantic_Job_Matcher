"""
Pydantic models for search API.
"""
from pydantic import BaseModel, Field
from typing import List, Optional


class SearchQuery(BaseModel):
    """Request model for semantic search."""
    query: str = Field(..., description="Search query text", min_length=1, max_length=500)
    limit: int = Field(10, description="Maximum number of results", ge=1, le=100)
    min_similarity: float = Field(0.3, description="Minimum cosine similarity threshold", ge=0.0, le=1.0)
    seniority: Optional[str] = Field(None, description="Filter by seniority level (Junior/Mid/Senior/Lead)")
    skills: Optional[List[str]] = Field(None, description="Filter: job mentions at least one of these skills")
    workplace_type: Optional[str] = Field(None, description="Filter by workplace type (remote/hybrid/onsite)")


class JobResult(BaseModel):
    """Job search result with similarity score."""
    id: str
    company: str
    position: str
    location: str
    url: str
    skills: List[str]
    seniority: str
    summary: str
    source: Optional[str] = None
    workplace_type: Optional[str] = None
    posted_at: Optional[str] = None
    similarity: float = Field(..., description="Cosine similarity score")


class SearchResponse(BaseModel):
    """Response model for semantic search."""
    query: str
    results: List[JobResult]
    count: int
    processing_time_ms: float


class SimilarJobsQuery(BaseModel):
    """Request model for finding similar jobs."""
    job_id: str = Field(..., description="Reference job ID")
    limit: int = Field(5, description="Maximum number of results", ge=1, le=50)


class SimilarJobsResponse(BaseModel):
    """Response model for similar jobs."""
    reference_job_id: str
    results: List[JobResult]
    count: int
