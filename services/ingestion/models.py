"""
Canonical job posting model shared by every source adapter.
"""
import hashlib
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

# Bump when normalization logic changes; raw_postings allows re-normalizing without re-fetching.
NORMALIZATION_VERSION = 2  # v2: tightened skill lexicon (documentation/networking aliases)

WORKPLACE_TYPES = ('remote', 'hybrid', 'onsite', 'unknown')


class Section(BaseModel):
    heading: str
    text: str


class Compensation(BaseModel):
    min: Optional[float] = None
    max: Optional[float] = None
    currency: Optional[str] = None
    interval: Optional[str] = None
    raw: Optional[str] = None


class JobPosting(BaseModel):
    source: str
    board: str
    source_job_id: str
    company: str
    title: str
    department: Optional[str] = None
    employment_type: Optional[str] = None
    workplace_type: str = 'unknown'
    is_remote: bool = False
    locations: List[str] = Field(default_factory=list)
    description_text: str
    description_html: Optional[str] = None
    sections: List[Section] = Field(default_factory=list)
    compensation: Optional[Compensation] = None
    apply_url: Optional[str] = None
    language: Optional[str] = None
    skills: List[str] = Field(default_factory=list)
    seniority: Optional[str] = None
    source_posted_at: Optional[datetime] = None
    source_updated_at: Optional[datetime] = None
    normalization_version: int = NORMALIZATION_VERSION

    @property
    def job_uid(self) -> str:
        return make_job_uid(self.source, self.board, self.source_job_id)

    @property
    def content_hash(self) -> str:
        """Hash of the fields that matter for retrieval; a change triggers re-embedding."""
        basis = '\n'.join([self.title.strip().lower(), normalize_for_hash(self.description_text)])
        return hashlib.sha256(basis.encode('utf-8')).hexdigest()


def make_job_uid(source: str, board: str, source_job_id: str) -> str:
    return f"{source}:{board}:{source_job_id}"


def normalize_for_hash(text: str) -> str:
    return re.sub(r'\s+', ' ', text or '').strip().lower()


class RawPosting(BaseModel):
    """A source payload paired with its normalized form."""
    posting: JobPosting
    payload: Dict[str, Any]
