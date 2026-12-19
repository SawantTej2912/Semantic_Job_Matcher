"""
Deterministic grounding checks for LLM output: nothing the model returns is kept unless it can be found in the
source text. Pure module, no LLM. Dropped values are only ever logged at DEBUG (they may be resume content).
"""
import logging
import re
from typing import Dict, List, Optional, Set

from services.ingestion.skills import extract_skills, normalize_skill
from services.llm.untrusted import drop_model_addressed_lines
from services.resume.redact import strip_placeholders

logger = logging.getLogger(__name__)

PHRASE_OVERLAP = 0.8
BULLET_OVERLAP = 0.5
_STOP = {'the', 'and', 'for', 'with', 'from', 'that', 'this', 'was', 'were', 'are', 'has', 'have', 'had', 'its',
         'into', 'over', 'using', 'used', 'use', 'via', 'per', 'all', 'but', 'not', 'our', 'out', 'new', 'also'}


def norm(s: str) -> str:
    """Lowercase, non-alphanumerics -> single spaces."""
    return re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


def _tokens(s: str) -> List[str]:
    return norm(s).split()


def _content_words(s: str) -> List[str]:
    return [t for t in _tokens(s) if len(t) >= 3 and t not in _STOP]


class Source:
    """Pre-computed views of a source text for repeated lookups."""

    def __init__(self, text: str, strip_addressed: bool = False):
        """strip_addressed: resume text only. Lines addressed to the reading model ("Note to the grading assistant ...")
        do not count as evidence: grounding looks at the text without them, and `full` keeps the original so a
        skill found ONLY in such lines can be reported as `only_in_addressed_line`."""
        self.full: Optional['Source'] = None
        if strip_addressed:
            stripped, n = drop_model_addressed_lines(text or '')
            if n:
                self.full = Source(text)
                text = stripped
        self.text = text or ''
        self.norm = ' ' + norm(self.text) + ' '
        self.tokens: Set[str] = set(self.norm.split())
        self._lexicon: Optional[Set[str]] = None

    @property
    def lexicon(self) -> Set[str]:
        if self._lexicon is None:
            self._lexicon = {s.lower() for s in extract_skills(self.text, limit=10_000)}
        return self._lexicon


def skill_grounded(skill: str, src: Source) -> bool:
    """True if the skill, its canonical name, or a lexicon alias of it appears in the text (word boundary)."""
    name = (skill or '').strip()
    if not name:
        return False
    canonical = normalize_skill(name)
    for cand in {name, canonical}:
        if re.search(r'(?<![\w])' + re.escape(cand) + r'(?![\w])', src.text, re.IGNORECASE):
            return True
    return canonical.lower() in src.lexicon


def phrase_grounded(phrase: Optional[str], src: Source) -> bool:
    """Normalized substring match, with a >= 0.8 token-overlap fallback."""
    n = norm(phrase or '')
    if not n:
        return False
    if f' {n} ' in src.norm:
        return True
    toks = n.split()
    return sum(1 for t in toks if t in src.tokens) / len(toks) >= PHRASE_OVERLAP


def bullet_grounded(bullet: str, src: Source) -> bool:
    words = _content_words(bullet)
    if not words:
        return False
    return sum(1 for w in words if w in src.tokens) / len(words) >= BULLET_OVERLAP


def ground_skills(skills: List[str], src: Source, reasons: Optional[Dict[str, int]] = None) -> (List[str], int):
    """Returns (kept skills, dropped count). Placeholders are stripped first; duplicates collapse.
    reasons (optional) is incremented with `only_in_addressed_line` for skills found only in model-addressed lines."""
    kept, seen, dropped = [], set(), 0
    for raw in skills or []:
        name = strip_placeholders(str(raw))
        if not name:
            dropped += 1
            continue
        if not skill_grounded(name, src):
            dropped += 1
            if src.full is not None and skill_grounded(name, src.full):
                if reasons is not None:
                    reasons['only_in_addressed_line'] = reasons.get('only_in_addressed_line', 0) + 1
                logger.debug("grounding: dropped skill found only in a model-addressed line")
            else:
                logger.debug("grounding: dropped ungrounded skill %r", name)
            continue
        key = normalize_skill(name).lower()
        if key not in seen:
            seen.add(key)
            kept.append(normalize_skill(name))
    return kept, dropped


def _new_counts() -> Dict[str, int]:
    return {'llm_skills_total': 0, 'llm_skills_kept': 0, 'llm_skills_dropped': 0,
            'entries_total': 0, 'entries_kept': 0, 'bullets_total': 0, 'bullets_kept': 0,
            'names_total': 0, 'names_grounded': 0, 'only_in_addressed_line': 0}


def ground_extraction(data: dict, src: Source) -> (dict, Dict[str, int]):
    """
    Ground a validated ResumeExtractOut dict against the original text.
    Returns ({skills, experience, projects, key_strengths, summary}, counts).
    """
    counts = _new_counts()

    skills, dropped = ground_skills(data.get('skills', []), src, counts)
    counts['llm_skills_kept'] = len(skills)
    counts['llm_skills_dropped'] = dropped
    counts['llm_skills_total'] = len(skills) + dropped  # repeats of an already-kept skill are not counted

    def field(value: Optional[str]) -> Optional[str]:
        value = strip_placeholders(value or '') or None
        if value is None:
            return None
        counts['names_total'] += 1
        if phrase_grounded(value, src):
            counts['names_grounded'] += 1
            return value
        logger.debug("grounding: dropped ungrounded field %r", value)
        return None

    def bullets(items: List[str]) -> List[str]:
        out = []
        for b in items or []:
            b = strip_placeholders(str(b))
            if not b:
                continue
            counts['bullets_total'] += 1
            if bullet_grounded(b, src):
                counts['bullets_kept'] += 1
                out.append(b)
            else:
                logger.debug("grounding: dropped ungrounded bullet")
        return out

    experience = []
    for e in data.get('experience', []):
        counts['entries_total'] += 1
        raw_title, raw_org = strip_placeholders(e.get('title') or ''), strip_placeholders(e.get('org') or '')
        if raw_title and raw_org and raw_org.lower() in raw_title.lower():  # "Analyst at Globex" -> "Analyst"
            raw_title = re.sub(r'\s*(?:\bat\b|@|,|-|\|)?\s*' + re.escape(raw_org), '', raw_title,
                               flags=re.IGNORECASE).strip(' ,@-|')
        title, org = field(raw_title), field(raw_org)
        start = e.get('start') if e.get('start') and phrase_grounded(e.get('start'), src) else None
        end = e.get('end') if e.get('end') and phrase_grounded(e.get('end'), src) else None
        bl = bullets(e.get('bullets', []))
        if title or org or bl:
            counts['entries_kept'] += 1
            experience.append({'title': title, 'org': org, 'start': start, 'end': end, 'bullets': bl})

    projects = []
    for p in data.get('projects', []):
        counts['entries_total'] += 1
        name = field(p.get('name'))
        bl = bullets(p.get('bullets', []))
        pskills, _ = ground_skills(p.get('skills', []), src, counts)
        if name or bl:
            counts['entries_kept'] += 1
            projects.append({'name': name, 'bullets': bl, 'skills': pskills})

    strengths = []
    for s in data.get('key_strengths', []):
        s = strip_placeholders(str(s))
        if s and (bullet_grounded(s, src) or skill_grounded(s, src)):
            strengths.append(s)

    return {'skills': skills, 'experience': experience, 'projects': projects,
            'key_strengths': strengths[:5], 'summary': strip_placeholders(data.get('summary', ''))}, counts


def ground_gap(analysis: dict, job_src: Source, resume_src: Source) -> (dict, Dict[str, int]):
    """Skill-gap output: missing skills must appear in the job text, matching skills in the resume text."""
    missing, miss_dropped = ground_skills(analysis.get('missing_skills', []), job_src)
    matching, match_dropped = ground_skills(analysis.get('matching_skills', []), resume_src)
    out = dict(analysis)
    out['missing_skills'], out['matching_skills'] = missing, matching
    out['recommendations'] = [r for r in (strip_placeholders(str(x)) for x in analysis.get('recommendations', [])) if r]
    return out, {'missing_total': len(missing) + miss_dropped, 'missing_kept': len(missing),
                 'matching_total': len(matching) + match_dropped, 'matching_kept': len(matching)}
