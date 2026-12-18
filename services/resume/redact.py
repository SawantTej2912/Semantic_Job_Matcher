"""
PII redaction applied to every piece of resume-derived text before it is sent to any LLM provider.

Pure module (no network/db). Replaces emails, phone numbers, URLs/profile handles, the parsed contact name
(full name and each token of >= 3 chars, whole word, case-insensitive) and US-style street-address lines.
"""
import re
from typing import Dict, Tuple

from services.resume.parser import Contact, _EMAIL, _PHONE, _URL

_STREET = (r'(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|way|court|ct|place|pl|'
           r'parkway|pkwy|circle|cir|terrace|ter|highway|hwy)')
# City/state/ZIP needs capital letters, so it is a separate, case-sensitive pattern.
_CITY_STATE_ZIP = re.compile(r'^[^\n]*?\b[A-Z][A-Za-z.]+(?: [A-Z][A-Za-z.]+)*,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?\b[^\n]*$',
                             re.MULTILINE)
# "12 Maple Street", "1600 Pennsylvania Ave NW, Apt 4": number, 1-3 capitalized name words, a street suffix.
_STREET_LINE = re.compile(
    r"^[^\n\d]{0,30}\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z][A-Za-z.']*\s+){1,3}(?i:" + _STREET + r")\b\.?[^\n]*$",
    re.MULTILINE)

MAX_ADDRESS_LINE = 90
PLACEHOLDERS = ('[NAME]', '[EMAIL]', '[PHONE]', '[URL]', '[ADDRESS]')
_PLACEHOLDER_RE = re.compile(r'\[(?:NAME|EMAIL|PHONE|URL|ADDRESS)\]')


def strip_placeholders(value: str) -> str:
    """Remove redaction placeholders (an LLM may echo them) and tidy the whitespace left behind."""
    cleaned = _PLACEHOLDER_RE.sub('', value or '')
    cleaned = re.sub(r'\s{2,}', ' ', cleaned)
    return re.sub(r'^[\s,;|:-]+|[\s,;|:-]+$', '', cleaned)


def _name_tokens(name: str):
    tokens = [t for t in re.split(r'[\s,]+', name or '') if len(t.strip('.')) >= 3]
    return [t.strip('.') for t in tokens]


def redact(text: str, contact: Contact) -> Tuple[str, Dict[str, int]]:
    """Return (redacted_text, counts) with counts keyed email/phone/url/name/address."""
    counts = {'email': 0, 'phone': 0, 'url': 0, 'name': 0, 'address': 0}
    out = text or ''

    out, counts['email'] = _EMAIL.subn('[EMAIL]', out)
    out, counts['url'] = _URL.subn('[URL]', out)
    out, counts['phone'] = _PHONE.subn('[PHONE]', out)

    # Addresses first (whole lines), then names, so a name inside an address line is not double counted.
    def _line(m):  # long lines are prose/bullets, not address lines
        if len(m.group(0)) > MAX_ADDRESS_LINE:
            return m.group(0)
        counts['address'] += 1
        return '[ADDRESS]'

    out = _STREET_LINE.sub(_line, out)
    out = _CITY_STATE_ZIP.sub(_line, out)

    if contact and contact.name:
        phrases = [contact.name.strip()] + _name_tokens(contact.name)
        # Longest first so the full name wins over its tokens.
        for phrase in sorted(set(phrases), key=len, reverse=True):
            pattern = re.compile(r'(?<![\w])' + re.escape(phrase) + r'(?![\w])', re.IGNORECASE)
            out, n = pattern.subn('[NAME]', out)
            counts['name'] += n
    return out, counts
