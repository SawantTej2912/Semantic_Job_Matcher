"""
Resume processing service with optimized PDF extraction and combined prompts.

Optimizations:
- Only extracts first 3 pages (where core skills are)
- Skill gap for several jobs goes in a single prompt
- LLM calls go through services.llm (task routing; resume tasks stay on local Ollama); everything derived from
  the resume is redacted first and untrusted text is delimited (see docs/guides/resume-pipeline.md)
"""
import os
import sys
import fitz  # PyMuPDF
import hashlib
import time
import json
from typing import List, Dict, Optional
import logging

# Add project root to path for services imports
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../..'))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from services.embeddings.provider import get_provider
from services.ingestion.skills import normalize_skill
from services import llm
from services.llm.client import LLMUnavailableError, RateLimitExhaustedError
from services.llm.untrusted import drop_injection_lines, drop_model_addressed_lines
from services.resume import extract as resume_extract
from services.resume import parser as resume_parser
from services.resume import skill_gap
from services.resume.redact import redact
from services.resume import store as resume_store

# Configure logging
logger = logging.getLogger(__name__)

class InvalidResumeError(ValueError):
    """The upload is not a readable PDF with text; routes map this to HTTP 400. The message never echoes file content."""


# Configuration
MAX_PAGES_TO_EXTRACT = 3  # Only extract first 3 pages for speed


def extract_pdf(pdf_bytes: bytes, max_pages: int = MAX_PAGES_TO_EXTRACT) -> Dict[str, any]:
    """
    Extract text from PDF bytes using PyMuPDF memory stream.

    Only the first N pages are read (where core skills typically are).
    Returns {"text", "pages_total", "pages_extracted"}.
    """
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        text = ""
        total_pages = len(doc)
        pages_to_extract = min(max_pages, total_pages)

        logger.info("Extracting text from first %d of %d pages", pages_to_extract, total_pages)

        for page_num in range(pages_to_extract):
            text += doc[page_num].get_text("text")

        doc.close()
        return {"text": text.strip(), "pages_total": total_pages, "pages_extracted": pages_to_extract}

    except Exception as e:
        logger.warning("PDF extraction failed: %s", type(e).__name__)
        raise InvalidResumeError("Could not read the file as a PDF")


def extract_text_from_pdf_bytes(pdf_bytes: bytes, max_pages: int = MAX_PAGES_TO_EXTRACT) -> str:
    """Extract text from the first N pages of a PDF (see extract_pdf)."""
    return extract_pdf(pdf_bytes, max_pages)["text"]


def create_resume_embedding(resume_text: str, profile: Dict = None) -> List[float]:
    """
    Embed the resume with the same local model that embedded the job corpus.

    resume_text must already exclude the contact block (see render_for_embedding).
    profile is only passed when an LLM profile exists (enrichment structure).
    """
    return get_provider().embed_query(build_embedding_text(resume_text, profile))


def build_embedding_text(resume_text: str, profile: Dict = None) -> str:
    """The exact text that is embedded."""
    if not profile:
        return resume_text
    return f"""
Professional Summary: {profile.get('summary', '')}

Skills: {', '.join(profile.get('skills', []))}

Experience: {profile.get('experience_years', 0)} years

Key Strengths: {', '.join(profile.get('key_strengths', []))}

Education: {profile.get('education', '')}

Previous Roles: {', '.join(profile.get('job_titles', []))}

Full Resume:
{resume_text[:2000]}
"""


def _gap_stats(run, stats: Dict, injection_removed: int, use_cloud: bool = False) -> None:
    """Numbers only: counts go to the trace, never text."""
    stats['gap_prompt'] = run.version
    stats['gap_provider'] = run.provider  # the provider that actually answered (as logged in llm_calls)
    stats['cloud_opt_in'] = bool(use_cloud)
    stats['gap_redaction'] = run.redaction
    stats['gap_schema_valid'] = run.schema_valid
    if run.version == 'v2':
        c = run.counts
        stats['gap_citations'] = {k: c.get(k, 0) for k in ('citations_total', 'citations_valid', 'claims_total',
                                                             'claims_kept', 'skills_total')}
        stats['gap_citations']['skills_dropped'] = dict(c.get('skills_dropped', {}))
        stats['gap_injection_lines_removed'] = injection_removed
    else:
        stats['gap_grounding'] = run.counts
    stats['gap_prompt_tokens'] = run.prompt_tokens


def analyze_skill_gap_combined(resume_profile: Dict, jobs: List[Dict], contact=None, resume_text: str = None,
                               stats: Dict = None, use_cloud: bool = False) -> Dict[str, Dict]:
    """
    OPTIMIZATION: Analyze skill gaps for multiple jobs in a SINGLE prompt (services/resume/skill_gap.py).

    SKILL_GAP_PROMPT=v2: cited output over the redacted resume text, verified by services/resume/citations.py
    (verbatim quotes, grounded skills). v1: skill-name lists grounded against the text. Untrusted text is delimited and
    resume-derived text is redacted. If `stats` is given, numbers (redaction, citation / grounding counts) are added.

    Raises:
        RateLimitExhaustedError: If all keys are exhausted
    """
    resume_skills = resume_profile.get('skills', [])
    if not jobs or not llm.is_available("skill_gap", allow_cloud_resume_data=use_cloud):
        return {}

    try:
        # use_cloud = the user ticked "Use cloud model" for this upload: cloud chain + the prompt that qualified in the eval
        version = skill_gap.cloud_prompt_version() if use_cloud else skill_gap.prompt_version()
        injection_removed = 0
        if version == 'v2':
            source_text = resume_text or f"Skills: {', '.join(resume_skills)}\n{resume_profile.get('summary', '')}"
            cleaned, injection_removed = drop_injection_lines(source_text)
            cleaned, _ = drop_model_addressed_lines(cleaned)
            redacted, redaction = redact(cleaned, contact)
            run = skill_gap.run_v2(redacted, jobs, llm.complete, redaction=redaction, allow_cloud=use_cloud)
        else:
            run = skill_gap.run_v1(resume_profile, resume_text, jobs, contact, llm.complete, allow_cloud=use_cloud)
        logger.info("Skill gap %s via %s/%s in %d ms (ok=%s error=%s)", run.version, run.provider, run.model,
                    run.latency_ms, run.ok, run.error)
        if not run.ok:
            raise RuntimeError(f"skill gap {run.error}")
        if stats is not None:
            _gap_stats(run, stats, injection_removed, use_cloud)
        return run.final

    except RateLimitExhaustedError:
        raise
    except Exception as e:
        logger.error("Combined skill gap analysis failed: %s", type(e).__name__)
        # Fallback to simple comparison
        result = {}
        for job in jobs:
            resume_skills_set = set(normalize_skill(s) for s in resume_skills)
            job_skills_set = set(normalize_skill(s) for s in job.get('skills', []))

            missing = list(job_skills_set - resume_skills_set)[:3]
            matching = list(job_skills_set.intersection(resume_skills_set))

            result[job['id']] = {
                "missing_skills": missing,
                "matching_skills": matching,
                "recommendations": ["Develop skills in: " + ", ".join(missing)] if missing else []
            }

        return result


def process_resume(pdf_bytes: bytes, use_cloud: bool = False) -> Dict[str, any]:
    """
    Resume pipeline: extract -> rules parse -> redact -> delimited LLM extraction -> grounding -> merge -> embed,
    plus persistence (see docs/guides/resume-pipeline.md).

    Profile: built from the merged document; falls back to rules-only when the LLM is unavailable. The contact block is never embedded.

    use_cloud: per-upload opt-in (default off). resume_profile has no cloud chain, so extraction stays local either way.

    Returns text, profile, embedding, doc, resume_id (None if persistence failed), stats and timings_ms.
    """
    timings = {}
    t0 = time.time()
    extracted = extract_pdf(pdf_bytes, max_pages=MAX_PAGES_TO_EXTRACT)
    resume_text = extracted["text"]
    timings["extract"] = (time.time() - t0) * 1000

    if not resume_text or len(resume_text) < 50:
        raise InvalidResumeError("Could not extract meaningful text from the PDF (scanned or empty?)")

    t = time.time()
    doc = resume_parser.parse_resume(resume_text)
    embed_text_in = resume_parser.render_for_embedding(doc)
    timings["parse"] = (time.time() - t) * 1000

    t = time.time()
    llm_stats = {}
    if llm.is_available("resume_profile", allow_cloud_resume_data=use_cloud):
        doc, llm_stats = resume_extract.enrich(doc, resume_text, allow_cloud=use_cloud)
    else:
        doc = resume_extract.sanitize_doc(doc, resume_text, llm_stats)  # rules-only profile gets the same defence
    profile_source = llm_stats.get("profile_source", "rules")
    profile = resume_parser.to_profile(doc)
    skills_source = "llm+lexicon" if any(sk.source == "llm" for sk in doc.skills) else "lexicon"
    timings["profile"] = (time.time() - t) * 1000

    t = time.time()
    # Baseline embeds the deterministic, contact-free text so matching doesn't depend on LLM output.
    # Embedding the LLM profile is a Phase 2 experiment: RESUME_EMBED_LLM_PROFILE=true.
    use_profile = profile_source == "llm" and os.getenv("RESUME_EMBED_LLM_PROFILE", "false").lower() == "true"
    final_text = build_embedding_text(embed_text_in, profile if use_profile else None)
    provider = get_provider()
    tokens = provider.count_tokens(final_text, as_query=True)
    tokens_embedded = min(tokens, provider.max_tokens)
    embedding = provider.embed_query(final_text)
    timings["embed"] = (time.time() - t) * 1000

    stats = {
        "pages_total": extracted["pages_total"],
        "pages_extracted": extracted["pages_extracted"],
        "chars": len(resume_text),
        "words": len(resume_text.split()),
        "tokens": tokens,
        "tokens_embedded": tokens_embedded,
        "share_embedded": round(tokens_embedded / tokens, 3) if tokens else 1.0,
        "sections_detected": [s.name for s in doc.sections],
        "skill_count": len(profile.get("skills", [])),
        "skills_source": skills_source,
        "profile_source": profile_source,
        "embedding_model": provider.model_name,
        "parser_version": doc.parser_version,
        "experience_entries": len(doc.experience),
        "projects": len(doc.projects),
        "cloud_opt_in": bool(use_cloud),
    }
    for key in ("redaction", "grounding", "injection_lines_removed", "model_addressed_lines_removed",
                "rules_skills_dropped_addressed", "llm_provider", "llm_latency_ms", "llm_error"):
        if key in llm_stats:
            stats[key] = llm_stats[key]

    resume_id = None
    try:
        sha = hashlib.sha256(pdf_bytes).hexdigest()
        resume_id = resume_store.upsert_resume(sha, extracted["pages_total"], resume_text, doc)
    except Exception as e:
        logger.error("Could not persist resume: %s", e)

    logger.info("Processed resume resume_id=%s sections=%s skills=%d (%s) tokens=%d/%d profile=%s",
                resume_id, stats["sections_detected"], stats["skill_count"], skills_source,
                tokens_embedded, tokens, profile_source)

    return {
        "text": resume_text,
        "profile": profile,
        "embedding": embedding,
        "embedding_dimension": len(embedding),
        "doc": doc,
        "resume_id": resume_id,
        "stats": stats,
        "timings_ms": timings,
    }


def analyze_skill_gap(resume_profile: Dict, job: Dict, contact=None, resume_text: str = None,
                      stats: Dict = None, use_cloud: bool = False) -> Dict[str, any]:
    """
    Backward compatibility wrapper for analyze_skill_gap_combined.
    Analyzes skill gap for a single job.
    
    Args:
        resume_profile: Professional profile from resume
        job: Job dictionary with skills and description
        
    Returns:
        Dictionary with skill gap analysis
    """
    # Call combined function with single job
    result = analyze_skill_gap_combined(resume_profile, [job], contact=contact, resume_text=resume_text, stats=stats,
                                        use_cloud=use_cloud)
    
    # Return the analysis for this job
    job_id = job.get('id', '')
    if job_id in result:
        return result[job_id]
    
    # Fallback to simple comparison
    resume_skills_set = set(normalize_skill(s) for s in resume_profile.get('skills', []))
    job_skills_set = set(normalize_skill(s) for s in job.get('skills', []))
    
    missing = list(job_skills_set - resume_skills_set)[:3]
    matching = list(job_skills_set.intersection(resume_skills_set))
    
    return {
        "missing_skills": missing,
        "matching_skills": matching,
        "recommendations": ["Develop skills in: " + ", ".join(missing)] if missing else []
    }
