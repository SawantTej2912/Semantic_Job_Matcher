"""Pydantic output schemas for LLM tasks (shapes match the ResumeProfile / SkillGapAnalysis API models)."""
from typing import List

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


class SkillGapOut(BaseModel):
    analyses: List[JobGapOut] = Field(default_factory=list)
