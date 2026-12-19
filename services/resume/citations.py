"""
Deterministic verification of cited skill-gap output (schema v2). No LLM, no network.

A quote is valid when, after normalizing case, whitespace and quote/dash characters, it occurs in the source text the
model was given (the redacted, delimited resume text, or that job's text) and is at most MAX_QUOTE_WORDS words.
Invalid citations are dropped; a claim left without the citations it needs is dropped; skills must also pass the
existing grounding rules (matching: in resume AND job text; missing: in job text and NOT in resume text).
Redaction placeholders never reach the output. Dropped content is never logged.
"""
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

from services.ingestion.skills import normalize_skill
from services.resume.grounding import Source, skill_grounded
from services.resume.redact import strip_placeholders

MAX_QUOTE_WORDS = 25
MAX_EXPLANATION = 3
MAX_MATCHING = 8
MAX_MISSING = 3
_PLACEHOLDER = re.compile(r'\[(?:NAME|EMAIL|PHONE|URL|ADDRESS)\]')
_TRANSLATE = str.maketrans({'‘': "'", '’': "'", '‚': "'", '‛': "'", '“': '"', '”': '"',
                            '„': '"', '–': '-', '—': '-', '−': '-', '•': '*', ' ': ' '})


def normalize(text: str) -> str:
    """Case-fold, unify quote/dash characters, collapse whitespace."""
    t = unicodedata.normalize('NFKC', text or '').translate(_TRANSLATE).casefold()
    return re.sub(r'\s+', ' ', t).strip()


def _trim_quote(q: str) -> str:
    return re.sub(r'^[\s"\'`]*(?:\.{3}|…)?\s*|\s*(?:\.{3}|…)?[\s"\'`]*$', '', q or '')


class QuoteSource:
    """A source text with its normalized form, for repeated quote lookups."""

    def __init__(self, text: str):
        self.text = text or ''
        self.norm = normalize(self.text)
        self.grounding = Source(self.text)


def quote_valid(quote: str, src: QuoteSource) -> bool:
    q = _trim_quote(quote)
    if not q or _PLACEHOLDER.search(q):
        return False
    if len(q.split()) > MAX_QUOTE_WORDS:
        return False
    n = normalize(q)
    # left boundary only: a quote cut mid-word at its end is still a verbatim span
    return len(n) >= 4 and re.search(r'(?<!\w)' + re.escape(n), src.norm) is not None


def skill_failure(kind: str, skill: str, resume: QuoteSource, job: QuoteSource) -> Optional[str]:
    """None if the skill passes the grounding rule for its kind, else the reason. kind: 'matching' | 'missing'."""
    name = strip_placeholders(skill or '')
    if not name:
        return 'empty'
    in_resume = skill_grounded(name, resume.grounding)
    in_job = skill_grounded(name, job.grounding)
    if kind == 'matching':
        return 'not_in_resume' if not in_resume else ('not_in_job' if not in_job else None)
    return 'not_in_job' if not in_job else ('in_resume' if in_resume else None)


def _new_counts() -> Dict:
    return {'citations_total': 0, 'citations_valid': 0, 'claims_total': 0, 'claims_kept': 0,
            'skills_total': 0, 'skills_dropped': {}}


def _drop(counts: Dict, reason: str) -> None:
    counts['skills_dropped'][reason] = counts['skills_dropped'].get(reason, 0) + 1


def _cite(counts: Dict, quote: str, src: QuoteSource) -> bool:
    counts['citations_total'] += 1
    ok = quote_valid(quote, src)
    counts['citations_valid'] += ok
    return ok


def _first_sentence(text: str) -> str:
    return re.split(r'(?<=[.!?])\s+', text.strip(), maxsplit=1)[0]


def _sentence(item: Dict, resume: QuoteSource, job: QuoteSource, counts: Dict, one: bool = False) -> Optional[Dict]:
    counts['claims_total'] += 1
    text = strip_placeholders(item.get('sentence') or '')
    cites = []
    for c in item.get('citations') or []:
        src_name = (c.get('source') or '').strip().lower()
        src = {'resume': resume, 'job': job}.get(src_name)
        counts['citations_total'] += 1
        if src is not None and quote_valid(c.get('quote', ''), src):
            counts['citations_valid'] += 1
            cites.append({'source': src_name, 'quote': _trim_quote(c['quote'])})
    if not text or not cites:
        return None
    counts['claims_kept'] += 1
    return {'sentence': _first_sentence(text) if one else text, 'citations': cites}


def verify_gap_job(analysis: Dict, resume: QuoteSource, job: QuoteSource) -> Tuple[Dict, Dict]:
    """
    analysis: one validated JobGapV2Out dict. Returns (final, counts); final carries the legacy fields
    (matching_skills / missing_skills as name lists, recommendations) plus matching_details, missing_details,
    explanation and fit_summary.
    """
    counts = _new_counts()
    matching, seen = [], set()
    for m in analysis.get('matching_skills') or []:
        counts['skills_total'] += 1
        counts['claims_total'] += 1
        counts['citations_total'] += 2
        ok_r, ok_j = quote_valid(m.get('resume_quote', ''), resume), quote_valid(m.get('job_quote', ''), job)
        counts['citations_valid'] += ok_r + ok_j
        name = normalize_skill(strip_placeholders(m.get('skill') or ''))
        reason = skill_failure('matching', name, resume, job)
        if reason is None and not (ok_r and ok_j):
            reason = 'no_valid_quote'
        if reason is None and name.lower() in seen:
            reason = 'duplicate'
        if reason is None and len(matching) >= MAX_MATCHING:
            reason = 'over_limit'
        if reason:
            _drop(counts, reason)
            continue
        seen.add(name.lower())
        counts['claims_kept'] += 1
        matching.append({'skill': name, 'resume_quote': _trim_quote(m['resume_quote']),
                         'job_quote': _trim_quote(m['job_quote'])})

    missing = []
    for m in analysis.get('missing_skills') or []:
        counts['skills_total'] += 1
        counts['claims_total'] += 1
        ok_j = _cite(counts, m.get('job_quote', ''), job)
        name = normalize_skill(strip_placeholders(m.get('skill') or ''))
        reason = skill_failure('missing', name, resume, job)
        if reason is None and not ok_j:
            reason = 'no_valid_quote'
        if reason is None and name.lower() in seen:
            reason = 'duplicate'
        if reason is None and len(missing) >= MAX_MISSING:
            reason = 'over_limit'
        if reason:
            _drop(counts, reason)
            continue
        seen.add(name.lower())
        counts['claims_kept'] += 1
        missing.append({'skill': name, 'job_quote': _trim_quote(m['job_quote'])})

    explanation = []
    for item in analysis.get('explanation') or []:
        kept = _sentence(item, resume, job, counts)
        if kept and len(explanation) < MAX_EXPLANATION:
            explanation.append(kept)
        elif kept:  # valid but over the 3-sentence limit
            counts['claims_kept'] -= 1
    fit = analysis.get('fit_summary')
    fit_kept = _sentence(fit, resume, job, counts, one=True) if fit else None

    final = {'matching_skills': [m['skill'] for m in matching], 'missing_skills': [m['skill'] for m in missing],
             'recommendations': [], 'matching_details': matching, 'missing_details': missing,
             'explanation': explanation, 'fit_summary': fit_kept}
    return final, counts


def merge_counts(counts: List[Dict]) -> Dict:
    total = _new_counts()
    for c in counts:
        for k in ('citations_total', 'citations_valid', 'claims_total', 'claims_kept', 'skills_total'):
            total[k] += c[k]
        for r, n in c['skills_dropped'].items():
            total['skills_dropped'][r] = total['skills_dropped'].get(r, 0) + n
    return total
