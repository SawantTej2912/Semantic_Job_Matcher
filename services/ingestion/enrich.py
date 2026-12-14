"""
Deterministic enrichment (no LLM calls on the ingest path): seniority from title rules,
skills from the curated lexicon, workplace type normalization.
"""
import re
from typing import Optional

from services.ingestion.skills import extract_skills

SENIORITY_LEVELS = ('Junior', 'Mid', 'Senior', 'Lead')

_LEAD = re.compile(r'\b(staff|principal|lead|head|director|vp|vice president|chief|distinguished|fellow|cto|cfo|coo|ceo)\b'
                   r'|\b(engineering|people|general) manager\b|\bmanager,? (engineering|software)\b', re.I)
_SENIOR = re.compile(r'\b(senior|sr\.?|iii|iv)\b', re.I)
_JUNIOR = re.compile(r'\b(junior|jr\.?|entry[- ]level|new grad(uate)?|graduate|intern(ship)?|apprentice|associate|early career|i)\b', re.I)
_MID = re.compile(r'\b(ii|mid[- ]level)\b', re.I)


def infer_seniority(title: str) -> str:
    """Map a job title to Junior / Mid / Senior / Lead. Defaults to Mid."""
    t = title or ''
    if _LEAD.search(t):
        return 'Lead'
    if _SENIOR.search(t):
        return 'Senior'
    if _MID.search(t):
        return 'Mid'
    if _JUNIOR.search(t):
        return 'Junior'
    return 'Mid'


def normalize_workplace_type(value: Optional[str], is_remote: bool = False, location_text: str = '') -> str:
    v = (value or '').strip().lower().replace('-', '').replace('_', '').replace(' ', '')
    if v in ('remote', 'fullyremote'):
        return 'remote'
    if v == 'hybrid':
        return 'hybrid'
    if v in ('onsite', 'inoffice', 'office'):
        return 'onsite'
    if is_remote or re.search(r'\bremote\b', location_text or '', re.I):
        return 'remote'
    return 'unknown'


def enrich(posting) -> None:
    """Fill seniority and skills on a JobPosting in place."""
    posting.seniority = infer_seniority(posting.title)
    posting.skills = extract_skills(f"{posting.title}\n{posting.description_text}")
