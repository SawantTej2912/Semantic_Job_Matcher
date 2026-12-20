"""
Resume matching API routes with hardened error handling.

Script Type: PERMANENT SERVICE (API endpoints)
Purpose: HTTP interface for resume upload and job matching
"""
from uuid import UUID

from fastapi import APIRouter, UploadFile, File, HTTPException
from pydantic import BaseModel, Field
from typing import Any, List, Dict, Optional
import logging
import time

from app.services.resume_service import (
    process_resume,
    analyze_skill_gap,
    analyze_skill_gap_combined,
    InvalidResumeError,
    RateLimitExhaustedError
)
from services.observability import trace as obs_trace
from app.services.vector_search import get_job_by_id
from services.retrieval import pipeline
from services.resume import store as resume_store
from services.resume.parser import PARSER_VERSION


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/resume", tags=["resume"])


class ResumeProfile(BaseModel):
    """Professional profile extracted from resume."""
    skills: List[str]
    experience_years: float
    summary: str
    key_strengths: List[str]
    education: Optional[str] = None
    job_titles: Optional[List[str]] = None


class MatchingDetail(BaseModel):
    skill: str
    resume_quote: str
    job_quote: str


class MissingDetail(BaseModel):
    skill: str
    job_quote: str


class Citation(BaseModel):
    source: str
    quote: str


class CitedSentence(BaseModel):
    sentence: str
    citations: List[Citation] = []


class SkillGapAnalysis(BaseModel):
    """Skill gap analysis between resume and job. The detail fields are filled by the cited prompt (v2) only;
    matching_skills / missing_skills stay plain name lists for every client."""
    missing_skills: List[str]
    matching_skills: List[str]
    recommendations: List[str]
    matching_details: List[MatchingDetail] = []
    missing_details: List[MissingDetail] = []
    explanation: List[CitedSentence] = []
    fit_summary: Optional[CitedSentence] = None


class JobMatch(BaseModel):
    """Job match result with similarity and skill gap."""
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
    similarity: float
    skill_gap: Optional[SkillGapAnalysis] = None


class ParseStats(BaseModel):
    """Compact parsing/embedding stats shown in the UI."""
    sections_detected: List[str] = []
    skill_count: int = 0
    skills_source: str = ""
    profile_source: str = ""
    share_embedded: float = 1.0
    parser_version: Optional[int] = None
    experience_entries: int = 0
    projects: int = 0
    redaction: Dict[str, int] = {}
    grounding: Dict[str, int] = {}
    gap_grounding: Dict[str, int] = {}
    gap_prompt: Optional[str] = None
    gap_citations: Dict[str, Any] = {}
    injection_lines_removed: int = 0
    cloud_opt_in: bool = False
    llm_provider: Optional[str] = None
    gap_provider: Optional[str] = None


class ResumeMatchResponse(BaseModel):
    """Response for resume matching."""
    profile: ResumeProfile
    matches: List[JobMatch]
    total_matches: int
    processing_time_ms: float
    resume_id: Optional[str] = None
    trace_id: Optional[str] = None
    request_id: Optional[str] = None  # HTTP request id (same as X-Request-ID); sent back with match feedback
    parse_stats: Optional[ParseStats] = None


_PARSE_STAT_KEYS = ("sections_detected", "skill_count", "skills_source", "profile_source", "share_embedded")


def _parse_stats(resume_data: Dict) -> Dict:
    stats = resume_data["stats"]
    out = {k: stats[k] for k in _PARSE_STAT_KEYS}
    for k in ("parser_version", "experience_entries", "projects", "redaction", "grounding", "gap_grounding",
              "injection_lines_removed", "gap_prompt", "gap_citations", "cloud_opt_in", "llm_provider",
              "gap_provider"):
        if k in stats:
            out[k] = stats[k]
    return out


def _record_trace(endpoint: str, resume_data: Optional[Dict], matches: List[Dict], timings: Dict,
                  error: Optional[str] = None) -> Optional[str]:
    """Persist a trace; never raises (a trace failure must not break the request)."""
    try:
        resume_data = resume_data or {}
        obs_trace.record_stages(timings)  # per-request trace (request_traces) gets the same stage timings
        obs_trace.set_cloud_opt_in(bool(resume_data.get("stats", {}).get("cloud_opt_in")))
        return resume_store.insert_trace(
            endpoint=endpoint,
            resume_id=resume_data.get("resume_id"),
            parser_version=PARSER_VERSION,
            stats=resume_data.get("stats", {}),
            matches=[{"job_uid": m["id"], "rank": i + 1, "similarity": m["similarity"]}
                     for i, m in enumerate(matches)],
            timings_ms={k: round(v, 1) for k, v in timings.items()},
            error=error,
        )
    except Exception as e:
        logger.error("Could not record resume trace: %s", e)
        return None


@router.get("/traces")
async def list_resume_traces(limit: int = 20):
    """Recent per-upload traces (stats, matches, timings; no resume text)."""
    return resume_store.list_traces(max(1, min(limit, 200)))


@router.get("/{resume_id}")
async def get_resume(resume_id: UUID):
    """Parsed document, contact and latest stats for a stored resume (not the extracted text)."""
    row = resume_store.get_resume(str(resume_id))
    if not row:
        raise HTTPException(status_code=404, detail="Resume not found")
    return row


@router.delete("/{resume_id}")
async def delete_resume(resume_id: UUID):
    """Delete a stored resume; its traces are removed by cascade."""
    if not resume_store.delete_resume(str(resume_id)):
        raise HTTPException(status_code=404, detail="Resume not found")
    return {"deleted": str(resume_id)}


# The resume routes are plain `def`: parsing, embedding and LLM calls block for up to minutes, and an `async def`
# route would run them on the event loop and stall every other request (health checks, search, the UI) meanwhile.
@router.post("/match", response_model=ResumeMatchResponse)
def match_resume_to_jobs(
    file: UploadFile = File(..., description="Resume PDF file"),
    limit: int = 5,
    min_similarity: float = 0.3,
    include_skill_gap: bool = True,
    use_cloud: bool = False
):
    """
    Upload a resume PDF and get matched jobs with skill gap analysis.
    
    This endpoint includes hardened rate limit protection:
    - Exponential backoff retry (60s, 120s, 240s)
    - 2-second throttling between operations
    - Clear error messages (HTTP 429) when rate limits exhausted
    
    This endpoint:
    1. Extracts text from the PDF
    2. Parses it (rules) and enriches the profile with the local LLM (see docs/guides/resume-pipeline.md)
    3. Generates a 768-dim embedding (with retry + backoff)
    4. Finds similar jobs using cosine similarity
    5. Analyzes skill gaps for top matches (with throttling)
    
    Args:
        file: Resume PDF file
        limit: Maximum number of job matches to return (default: 5)
        min_similarity: Minimum similarity threshold 0-1 (default: 0.3)
        include_skill_gap: Whether to include skill gap analysis (default: True)
        use_cloud: Per-upload opt-in (default False): send the REDACTED resume text to the cloud model for this
            upload only. Redaction, injection filter, grounding and citation checks apply either way.
    
    Returns:
        Professional profile, matched jobs, and skill gap analysis
        
    Raises:
        400: Invalid file or empty file
        429: AI Analysis is busy (rate limits exhausted) - wait 60 seconds
        500: Other processing errors
    """
    start_time = time.time()
    resume_data = None
    timings: Dict[str, float] = {}
    job_matches: List[Dict] = []
    
    try:
        # Validate file type
        if not file.filename.lower().endswith('.pdf'):
            raise HTTPException(
                status_code=400,
                detail="Only PDF files are supported"
            )
        
        # Read PDF content
        pdf_bytes = file.file.read()  # sync route: FastAPI runs it in a worker thread
        
        if len(pdf_bytes) == 0:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty"
            )
        
        # Process resume (with exponential backoff retry)
        try:
            resume_data = process_resume(pdf_bytes, use_cloud=use_cloud)
        except RateLimitExhaustedError as e:
            # Return clear 429 error
            raise HTTPException(
                status_code=429,
                detail=str(e)
            )
        except InvalidResumeError as e:
            raise HTTPException(status_code=400, detail=str(e))
        
        timings.update(resume_data['timings_ms'])

        # Get profile and embedding
        profile = resume_data['profile']
        embedding = resume_data['embedding']
        
        # Search for matching jobs
        t = time.time()
        retrieval_cfg = pipeline.config_from_env()
        resume_data['stats']['retrieval'] = retrieval_cfg.describe()  # recorded in the trace
        job_matches = pipeline.retrieve(embedding, resume_data['doc'], retrieval_cfg, limit=limit,
                                        min_similarity=min_similarity)
        timings['search'] = (time.time() - t) * 1000
        
        # Skill gap analysis for the top 3 matches in a single batched LLM call
        gap_by_job = {}
        t = time.time()
        if include_skill_gap and job_matches:
            top_jobs = [get_job_by_id(job['id']) for job in job_matches[:3]]
            try:
                gap_by_job = analyze_skill_gap_combined(
                    profile, [j for j in top_jobs if j], contact=resume_data['doc'].contact,
                    resume_text=resume_data['text'], stats=resume_data['stats'],
                    use_cloud=use_cloud)
            except RateLimitExhaustedError as e:
                raise HTTPException(status_code=429, detail=str(e))
            except Exception as e:
                logger.warning(f"Skill gap analysis failed: {e}")
        timings['skill_gap'] = (time.time() - t) * 1000

        matches_with_gap = []
        for job in job_matches:
            job_match = JobMatch(**job)
            if job['id'] in gap_by_job:
                job_match.skill_gap = SkillGapAnalysis(**gap_by_job[job['id']])
            matches_with_gap.append(job_match)
        
        # Calculate processing time
        processing_time = (time.time() - start_time) * 1000
        timings['total'] = processing_time
        trace_id = _record_trace('match', resume_data, job_matches, timings)
        
        return ResumeMatchResponse(
            profile=ResumeProfile(**profile),
            matches=matches_with_gap,
            total_matches=len(matches_with_gap),
            processing_time_ms=round(processing_time, 2),
            resume_id=resume_data.get('resume_id'),
            trace_id=trace_id,
            request_id=obs_trace.current_request_id(),
            parse_stats=ParseStats(**_parse_stats(resume_data)),
        )
        
    except HTTPException as e:
        if e.status_code != 400:
            timings['total'] = (time.time() - start_time) * 1000
            _record_trace('match', resume_data, job_matches, timings, error=f"{e.status_code}: {e.detail}")
        raise
    except Exception as e:
        logger.exception("Resume match failed")
        obs_trace.set_error_kind(type(e).__name__)
        timings['total'] = (time.time() - start_time) * 1000
        _record_trace('match', resume_data, job_matches, timings, error=str(e))
        raise HTTPException(
            status_code=500,
            detail=f"Resume processing failed: {str(e)}"
        )


@router.post("/analyze")
def analyze_resume(
    file: UploadFile = File(..., description="Resume PDF file"),
    use_cloud: bool = False
):
    """
    Analyze a resume and extract professional profile without job matching.
    
    Useful for profile extraction only.
    """
    start_time = time.time()
    resume_data = None
    try:
        # Validate file type
        if not file.filename.lower().endswith('.pdf'):
            raise HTTPException(
                status_code=400,
                detail="Only PDF files are supported"
            )
        
        # Read PDF content
        pdf_bytes = file.file.read()  # sync route: FastAPI runs it in a worker thread
        
        # Process resume
        try:
            resume_data = process_resume(pdf_bytes, use_cloud=use_cloud)
        except RateLimitExhaustedError as e:
            raise HTTPException(
                status_code=429,
                detail=str(e)
            )
        except InvalidResumeError as e:
            raise HTTPException(status_code=400, detail=str(e))
        
        timings = dict(resume_data['timings_ms'])
        timings['total'] = (time.time() - start_time) * 1000
        trace_id = _record_trace('analyze', resume_data, [], timings)
        
        return {
            "profile": resume_data['profile'],
            "text_length": len(resume_data['text']),
            "embedding_dimension": resume_data['embedding_dimension'],
            "resume_id": resume_data.get('resume_id'),
            "trace_id": trace_id,
            "parse_stats": _parse_stats(resume_data),
        }
        
    except HTTPException as e:
        if e.status_code != 400:
            _record_trace('analyze', resume_data, [], {'total': (time.time() - start_time) * 1000},
                          error=f"{e.status_code}: {e.detail}")
        raise
    except Exception as e:
        logger.exception("Resume analysis failed")
        obs_trace.set_error_kind(type(e).__name__)
        _record_trace('analyze', resume_data, [], {'total': (time.time() - start_time) * 1000}, error=str(e))
        raise HTTPException(
            status_code=500,
            detail=f"Resume analysis failed: {str(e)}"
        )


@router.post("/skill-gap/{job_id}")
def get_skill_gap(
    job_id: str,
    file: UploadFile = File(..., description="Resume PDF file"),
    use_cloud: bool = False
):
    """
    Analyze skill gap between a resume and a specific job.
    
    Args:
        job_id: ID of the job to compare against
        file: Resume PDF file
    """
    try:
        # Validate file
        if not file.filename.lower().endswith('.pdf'):
            raise HTTPException(
                status_code=400,
                detail="Only PDF files are supported"
            )
        
        # Process resume
        pdf_bytes = file.file.read()  # sync route: FastAPI runs it in a worker thread
        try:
            resume_data = process_resume(pdf_bytes, use_cloud=use_cloud)
        except RateLimitExhaustedError as e:
            raise HTTPException(
                status_code=429,
                detail=str(e)
            )
        except InvalidResumeError as e:
            raise HTTPException(status_code=400, detail=str(e))
        
        profile = resume_data['profile']
        
        # Get job
        job = get_job_by_id(job_id)
        if not job:
            raise HTTPException(
                status_code=404,
                detail=f"Job with ID '{job_id}' not found"
            )
        
        # Analyze skill gap
        try:
            gap_analysis = analyze_skill_gap(profile, job, contact=resume_data['doc'].contact,
                                             resume_text=resume_data['text'], stats=resume_data['stats'],
                                             use_cloud=use_cloud)
        except RateLimitExhaustedError as e:
            raise HTTPException(
                status_code=429,
                detail=str(e)
            )
        
        return {
            "job": {
                "id": job['id'],
                "position": job['position'],
                "company": job['company'],
                "required_skills": job['skills']
            },
            "candidate": {
                "skills": profile['skills'],
                "experience_years": profile['experience_years']
            },
            "skill_gap": gap_analysis
        }
        
    except HTTPException:
        raise
    except Exception as e:
        obs_trace.set_error_kind(type(e).__name__)
        raise HTTPException(
            status_code=500,
            detail=f"Skill gap analysis failed: {str(e)}"
        )
