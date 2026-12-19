"""Pydantic output schemas for LLM tasks (shapes match the ResumeProfile / SkillGapAnalysis API models)."""
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


def _flat(v) -> str:
    """Small local models return dicts/lists where a string is wanted; flatten to readable text."""
    if isinstance(v, dict):
        return ", ".join(_flat(x) for x in v.values() if x not in (None, ""))
    if isinstance(v, (list, tuple)):
        return "; ".join(_flat(x) for x in v)
    return "" if v is None else str(v)


def _as_list(v):
    if v is None:
        return []
    if not isinstance(v, (list, tuple)):
        v = [v]
    return [_flat(x) for x in v]


class ProfileOut(BaseModel):
    skills: List[str] = Field(default_factory=list)
    experience_years: int = 0
    summary: str = ""
    key_strengths: List[str] = Field(default_factory=list)
    education: str = "Not specified"
    job_titles: List[str] = Field(default_factory=list)

    @field_validator("skills", "key_strengths", "job_titles", mode="before")
    @classmethod
    def _lists(cls, v):
        return _as_list(v)

    @field_validator("experience_years", mode="before")
    @classmethod
    def _years(cls, v):
        try:
            return int(round(float(v)))
        except (TypeError, ValueError):
            return 0

    @field_validator("education", "summary", mode="before")
    @classmethod
    def _text(cls, v):
        return _flat(v)


class JobGapOut(BaseModel):
    job_id: str
    missing_skills: List[str] = Field(default_factory=list)
    matching_skills: List[str] = Field(default_factory=list)
    recommendations: List[str] = Field(default_factory=list)

    @field_validator("job_id", mode="before")
    @classmethod
    def _id(cls, v):
        return str(v)

    @field_validator("missing_skills", "matching_skills", "recommendations", mode="before")
    @classmethod
    def _lists(cls, v):
        return _as_list(v)


def _drop_blank_items(v):
    """Some models (observed: gpt-oss-20b on Groq in JSON mode) put stray empty strings between the objects of a
    list, e.g. {"analyses": [{...}, "", {...}]}. Blank/None items carry no content, so they are removed before validation;
    a non-blank string where an object is required stays schema-invalid."""
    if isinstance(v, list):
        return [x for x in v if not (x is None or (isinstance(x, str) and not x.strip()))]
    return v


class SkillGapOut(BaseModel):
    analyses: List[JobGapOut] = Field(default_factory=list)

    _blank = field_validator("analyses", mode="before")(lambda cls, v: _drop_blank_items(v))


def _opt_text(v):
    t = _flat(v).strip()
    return t or None


class ExperienceOut(BaseModel):
    title: Optional[str] = None
    org: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    bullets: List[str] = Field(default_factory=list)

    @field_validator("title", "org", "start", "end", mode="before")
    @classmethod
    def _t(cls, v):
        return _opt_text(v)

    @field_validator("bullets", mode="before")
    @classmethod
    def _b(cls, v):
        return _as_list(v)


class ProjectOut(BaseModel):
    name: Optional[str] = None
    bullets: List[str] = Field(default_factory=list)
    skills: List[str] = Field(default_factory=list)

    @field_validator("name", mode="before")
    @classmethod
    def _t(cls, v):
        return _opt_text(v)

    @field_validator("bullets", "skills", mode="before")
    @classmethod
    def _b(cls, v):
        return _as_list(v)


class ResumeExtractOut(BaseModel):
    """Structured resume extraction (parser v2). Nothing here is trusted until grounded against the text."""
    skills: List[str] = Field(default_factory=list)
    experience: List[ExperienceOut] = Field(default_factory=list)
    projects: List[ProjectOut] = Field(default_factory=list)
    key_strengths: List[str] = Field(default_factory=list)
    summary: str = ""

    @field_validator("skills", "key_strengths", mode="before")
    @classmethod
    def _lists(cls, v):
        return _as_list(v)

    @field_validator("experience", "projects", mode="before")
    @classmethod
    def _entries(cls, v):
        if v is None:
            return []
        if isinstance(v, dict):
            v = [v]
        return [x for x in v if isinstance(x, dict)] if isinstance(v, (list, tuple)) else []

    @field_validator("summary", mode="before")
    @classmethod
    def _s(cls, v):
        return _flat(v)


# ---- skill gap v2: cited output (machine-verified by services/resume/citations.py) -------------------------------

class _CitedBase(BaseModel):
    model_config = {"extra": "ignore"}


def _quote(v) -> str:
    return _flat(v).strip()


class MatchingSkillOut(_CitedBase):
    skill: str
    resume_quote: str = ""
    job_quote: str = ""

    _q = field_validator("skill", "resume_quote", "job_quote", mode="before")(lambda cls, v: _quote(v))


class MissingSkillOut(_CitedBase):
    skill: str
    job_quote: str = ""

    _q = field_validator("skill", "job_quote", mode="before")(lambda cls, v: _quote(v))


class CitationOut(_CitedBase):
    source: str = ""
    quote: str = ""

    _q = field_validator("source", "quote", mode="before")(lambda cls, v: _quote(v))


class CitedSentenceOut(_CitedBase):
    sentence: str = ""
    citations: List[CitationOut] = Field(default_factory=list)

    _q = field_validator("sentence", mode="before")(lambda cls, v: _quote(v))

    @field_validator("citations", mode="before")
    @classmethod
    def _c(cls, v):
        if v is None:
            return []
        return v if isinstance(v, list) else [v]


class JobGapV2Out(_CitedBase):
    """One job's cited analysis. Strings where objects are required (e.g. matching_skills: ["Python"]) are schema-invalid."""
    job_id: str
    matching_skills: List[MatchingSkillOut] = Field(default_factory=list)
    missing_skills: List[MissingSkillOut] = Field(default_factory=list)
    explanation: List[CitedSentenceOut] = Field(default_factory=list)
    fit_summary: Optional[CitedSentenceOut] = None

    @field_validator("job_id", mode="before")
    @classmethod
    def _id(cls, v):
        return str(v)

    @field_validator("matching_skills", "missing_skills", "explanation", mode="before")
    @classmethod
    def _lists(cls, v):
        return [] if v is None else v


class SkillGapV2Out(BaseModel):
    analyses: List[JobGapV2Out]

    _blank = field_validator("analyses", mode="before")(lambda cls, v: _drop_blank_items(v))
