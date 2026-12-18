"""
Resume parser: deterministic rules (v1 fields) plus optional LLM structure (v2, see extract.py): sections, contact block, lexicon skills, education, experience years.

Pure module: no database, torch or network imports. The contact/header block is split out so it is
never embedded; everything else keeps its original order and headings.
"""
import re
from datetime import date
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from services.ingestion.skills import extract_skills

PARSER_VERSION = 2

SECTION_ALIASES: Dict[str, List[str]] = {
    'summary': ['summary', 'professional summary', 'profile', 'objective', 'about me'],
    'education': ['education'],
    'experience': ['experience', 'work experience', 'professional experience', 'employment',
                   'employment history', 'internships', 'work history'],
    'projects': ['projects', 'academic projects', 'personal projects', 'selected projects'],
    'skills': ['skills', 'technical skills', 'core competencies', 'technologies', 'tools'],
    'publications': ['publications', 'research', 'research experience'],
    'certifications': ['certifications', 'licenses'],
    'other': ['awards', 'honors', 'achievements', 'leadership', 'activities', 'volunteering',
              'extracurricular'],
}
_ALIAS_TO_SECTION = {alias: name for name, aliases in SECTION_ALIASES.items() for alias in aliases}
MAX_HEADING_WORDS = 4


class Contact(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    links: List[str] = Field(default_factory=list)


class Section(BaseModel):
    name: str
    heading: str
    text: str


class SkillMention(BaseModel):
    name: str
    source: str = 'lexicon'


class EducationEntry(BaseModel):
    degree: str
    field: Optional[str] = None
    school: Optional[str] = None
    raw: str


class ExperienceEntry(BaseModel):
    title: Optional[str] = None
    org: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    bullets: List[str] = Field(default_factory=list)


class ProjectEntry(BaseModel):
    name: Optional[str] = None
    bullets: List[str] = Field(default_factory=list)
    skills: List[str] = Field(default_factory=list)


class ResumeDocument(BaseModel):
    parser_version: int = PARSER_VERSION
    sections: List[Section] = Field(default_factory=list)
    skills: List[SkillMention] = Field(default_factory=list)
    education: List[EducationEntry] = Field(default_factory=list)
    experience_years: Optional[float] = None
    contact: Contact = Field(default_factory=Contact)
    # v2 (grounded LLM output; empty when the LLM was unavailable)
    experience: List[ExperienceEntry] = Field(default_factory=list)
    projects: List[ProjectEntry] = Field(default_factory=list)
    key_strengths: List[str] = Field(default_factory=list)
    summary: Optional[str] = None  # LLM summary, only set when the resume has no summary section


# ---------------------------------------------------------------- sections

def _heading_name(line: str) -> Optional[str]:
    candidate = line.strip().rstrip(':').strip().lower()
    if not candidate or len(candidate.split()) > MAX_HEADING_WORDS:
        return None
    return _ALIAS_TO_SECTION.get(candidate)


def split_sections(text: str) -> Tuple[str, List[Section]]:
    """Return (header_block, sections). Header is the text before the first heading."""
    header: List[str] = []
    sections: List[Section] = []
    current: Optional[Tuple[str, str, List[str]]] = None
    for line in (text or '').splitlines():
        name = _heading_name(line)
        if name:
            if current:
                sections.append(Section(name=current[0], heading=current[1], text='\n'.join(current[2]).strip()))
            current = (name, line.strip().rstrip(':').strip(), [])
        elif current:
            current[2].append(line)
        else:
            header.append(line)
    if current:
        sections.append(Section(name=current[0], heading=current[1], text='\n'.join(current[2]).strip()))
    return '\n'.join(header).strip(), sections


# ---------------------------------------------------------------- contact

_EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
_PHONE = re.compile(r'(?<![\w/])(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]?\d{4}(?!\d)'
                    r'|(?<![\w/])\d{3}[\s.-]\d{4}(?!\d)')
_URL = re.compile(r'(?:https?://|www\.)[^\s|,;<>()]+|(?:linkedin\.com|github\.com)/[^\s|,;<>()]+', re.IGNORECASE)
_LABEL_WORDS = {'linkedin', 'github', 'portfolio', 'website', 'email', 'phone', 'gitlab', 'twitter'}


def parse_contact(header: str, full_text: str = '') -> Contact:
    contact = Contact()
    for source in (header, full_text):
        if not source:
            continue
        if not contact.email:
            m = _EMAIL.search(source)
            contact.email = m.group(0) if m else None
        if not contact.phone:
            m = _PHONE.search(source)
            contact.phone = m.group(0).strip() if m else None
    seen = set()
    for m in _URL.finditer(header or ''):
        link = m.group(0).rstrip('.')
        if link.lower() not in seen:
            seen.add(link.lower())
            contact.links.append(link)
    for line in (header or '').splitlines():
        line = line.strip()
        words = line.split()
        if not line or '@' in line or re.search(r'\d', line) or len(words) > 5:
            continue
        if all(w.strip('|,:').lower() in _LABEL_WORDS or not w.strip('|,:') for w in words):
            continue
        contact.name = line
        break
    return contact


# ---------------------------------------------------------------- education

_DEGREE = re.compile(
    r'(?<![\w.])(?:M\.?S\.?|M\.?Sc\.?|B\.?E\.?|B\.?Tech\.?|B\.?S\.?|B\.?Sc\.?|Ph\.?D\.?|MBA)(?![A-Za-z])'
    r'|\b(?:Master|Masters|Master\'s|Bachelor|Bachelors|Bachelor\'s)\b', re.IGNORECASE)
_DEGREE_ABBREV = re.compile(r'(?<![\w.])(?:M\.?S\.?|M\.?Sc\.?|B\.?E\.?|B\.?Tech\.?|B\.?S\.?|B\.?Sc\.?|Ph\.?D\.?|MBA)(?![A-Za-z])')
_SCHOOL = re.compile(r'\b(?:University|Institute|College|School|Polytechnic)\b', re.IGNORECASE)
_FIELD = re.compile(r'\bin\s+([A-Z][A-Za-z&/ ]+?)(?=\s*(?:[,|(–—-]|\bat\b|$))')


def _degree_token(line: str) -> Optional[str]:
    # Abbreviations are case-sensitive ("be", "ms" in prose are not degrees); words are not.
    m = _DEGREE_ABBREV.search(line) or re.search(r"\b(?:Master|Masters|Master's|Bachelor|Bachelors|Bachelor's)\b", line, re.IGNORECASE)
    return m.group(0) if m else None


def parse_education(section_text: str) -> List[EducationEntry]:
    lines = [l.strip() for l in section_text.splitlines() if l.strip()]
    entries = []
    for i, line in enumerate(lines):
        token = _degree_token(line)
        if not token:
            continue
        field = None
        fm = _FIELD.search(line)
        if fm:
            field = fm.group(1).strip()
        school = None
        for candidate in [line] + lines[max(0, i - 1):i] + lines[i + 1:i + 2]:
            for part in re.split(r'\s*[|,–—]\s*|\s+-\s+', candidate):
                if _SCHOOL.search(part):
                    school = part.strip()
                    break
            if school:
                break
        entries.append(EducationEntry(degree=token, field=field, school=school, raw=line))
    return entries


# ---------------------------------------------------------------- experience years

_MONTHS = {m: i + 1 for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
_DATE = (r'(?:(?P<{p}mon>[A-Za-z]{{3,9}})\.?,?\s+(?P<{p}y1>(?:19|20)\d\d)'
         r'|(?P<{p}m2>\d{{1,2}})/(?P<{p}y2>(?:19|20)\d\d)'
         r'|(?P<{p}y3>(?:19|20)\d\d)'
         r'|(?P<{p}now>Present|Current|Now|Ongoing))')
_RANGE = re.compile(_DATE.format(p='a_') + r'\s*(?:-|–|—|to)\s*' + _DATE.format(p='b_'), re.IGNORECASE)


def _month_index(m: re.Match, p: str, is_end: bool, today: date) -> Optional[int]:
    if m.group(p + 'now'):
        return today.year * 12 + today.month - 1
    if m.group(p + 'mon'):
        mon = _MONTHS.get(m.group(p + 'mon')[:3].lower())
        if not mon:
            return None
        return int(m.group(p + 'y1')) * 12 + mon - 1
    if m.group(p + 'm2'):
        mon = int(m.group(p + 'm2'))
        if not 1 <= mon <= 12:
            return None
        return int(m.group(p + 'y2')) * 12 + mon - 1
    return int(m.group(p + 'y3')) * 12 + (11 if is_end else 0)


def parse_experience_years(text: str, today: Optional[date] = None) -> Optional[float]:
    today = today or date.today()
    intervals = []
    for m in _RANGE.finditer(text or ''):
        start = _month_index(m, 'a_', False, today)
        end = _month_index(m, 'b_', True, today)
        if start is None or end is None or end < start:
            continue
        intervals.append((start, end + 1))  # inclusive of the end month
    if not intervals:
        return None
    intervals.sort()
    merged = [list(intervals[0])]
    for s, e in intervals[1:]:
        if s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return round(sum(e - s for s, e in merged) / 12, 1)


# ---------------------------------------------------------------- document

def parse_resume(text: str, today: Optional[date] = None) -> ResumeDocument:
    header, sections = split_sections(text)
    if not sections:
        # No recognizable headings: keep the first lines as the header and the rest as one section.
        lines = (text or '').strip().splitlines()
        header = '\n'.join(lines[:4]).strip()
        body = '\n'.join(lines[4:]).strip()
        sections = [Section(name='other', heading='', text=body)] if body else []
    body_text = '\n'.join(s.text for s in sections)
    skills, seen = [], set()
    for name in extract_skills(body_text, limit=60):
        if name not in seen:
            seen.add(name)
            skills.append(SkillMention(name=name))
    education = []
    for s in sections:
        if s.name == 'education':
            education.extend(parse_education(s.text))
    experience_text = '\n'.join(s.text for s in sections if s.name == 'experience')
    return ResumeDocument(
        sections=sections,
        skills=skills,
        education=education,
        experience_years=parse_experience_years(experience_text, today),
        contact=parse_contact(header, text),
    )


def render_for_embedding(doc: ResumeDocument) -> str:
    """Section texts in original order, headings included; the contact/header block is excluded."""
    parts = []
    for s in doc.sections:
        parts.append(f"{s.heading}\n{s.text}".strip() if s.heading else s.text)
    return '\n\n'.join(p for p in parts if p)


def to_profile(doc: ResumeDocument) -> dict:
    """Profile dict (ResumeProfile keys); v2 fields are empty unless the LLM extraction ran."""
    summary = ''
    for s in doc.sections:
        if s.name == 'summary':
            summary = s.text[:500]
            break
    if not summary and doc.summary:
        summary = doc.summary
    titles, seen = [], set()
    for e in doc.experience:
        if e.title and e.title.lower() not in seen:
            seen.add(e.title.lower())
            titles.append(e.title)
    return {
        'skills': [s.name for s in doc.skills],
        'experience_years': doc.experience_years or 0,
        'summary': summary,
        'key_strengths': list(doc.key_strengths),
        'education': doc.education[0].raw if doc.education else 'Not specified',
        'job_titles': titles[:5],
    }
