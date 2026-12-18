"""
Candidate seniority from the PARSED resume only (never from an eval persona label), plus the match adjustment used
by the `seniority_adjust` retrieval experiment (Phase 2, experiment 3).

  derive_seniority(doc): lead/principal/staff/head/director/manager word in any parsed title -> Lead;
      else a most recent title with intern / new grad words -> Junior;
      else experience_years: < 2 Junior, < 5 Mid, < 9 Senior, otherwise Lead; None when nothing is known.
  seniority_adjustment(candidate, job): +0.02 same level, 0 adjacent, -0.02 two or more levels apart, 0 if either is unknown.

Pure module (no database, torch or network).
"""
import re
from typing import List, Optional

from services.resume.parser import ResumeDocument

LEVELS = ['Junior', 'Mid', 'Senior', 'Lead']
BONUS = 0.02

_LEAD_WORDS = re.compile(r'\b(lead|principal|staff|head|director|manager)\b', re.IGNORECASE)
_JUNIOR_WORDS = re.compile(r'\b(intern|internship|new\s+grad(?:uate)?)\b', re.IGNORECASE)

_BULLET = re.compile(r'^\s*[•\-\*·▪–]\s')
_DATE_HINT = re.compile(r'\b(?:19|20)\d\d\b|\bpresent\b|\bcurrent\b', re.IGNORECASE)
_TITLE_NOUNS = re.compile(
    r'\b(engineer|developer|scientist|analyst|manager|designer|architect|lead|director|intern|consultant|specialist|'
    r'recruiter|executive|representative|administrator|associate|officer|head|researcher|programmer|strategist|'
    r'coordinator|accountant|writer|marketer|advocate|technician|owner|partner|vp|president|sre|devops)\b', re.IGNORECASE)
_SPLIT = re.compile(r'\s+[–—\-|@]\s+|\s+at\s+', re.IGNORECASE)


def extract_titles(doc: ResumeDocument) -> List[str]:
    """Job titles, most recent first (resume order): LLM-extracted ones when present, else title-like lines of the experience section."""
    titles = [e.title.strip() for e in doc.experience if e.title and e.title.strip()]
    if titles:
        return titles
    for s in doc.sections:
        if s.name != 'experience':
            continue
        for line in s.text.splitlines():
            line = line.strip()
            if not line or _BULLET.match(line) or len(line.split()) > 14:
                continue
            head = _SPLIT.split(line, maxsplit=1)[0].strip(' ,;:')
            if not head or len(head.split()) > 8:
                continue
            if _DATE_HINT.search(head) or not _TITLE_NOUNS.search(head):
                continue
            titles.append(head)
    return titles


def derive_seniority(doc: ResumeDocument) -> Optional[str]:
    titles = extract_titles(doc)
    if any(_LEAD_WORDS.search(t) for t in titles):
        return 'Lead'
    if titles and _JUNIOR_WORDS.search(titles[0]):
        return 'Junior'
    years = doc.experience_years
    if years is None:
        return None
    return 'Junior' if years < 2 else 'Mid' if years < 5 else 'Senior' if years < 9 else 'Lead'


def seniority_adjustment(candidate: Optional[str], job: Optional[str], bonus: float = BONUS) -> float:
    if candidate not in LEVELS or job not in LEVELS:
        return 0.0
    gap = abs(LEVELS.index(candidate) - LEVELS.index(job))
    return bonus if gap == 0 else 0.0 if gap == 1 else -bonus
