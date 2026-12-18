"""
HTML -> plain text conversion and heading-based section extraction (stdlib only).
"""
import html
import re
from html.parser import HTMLParser
from typing import List, Tuple

BLOCK_TAGS = {
    'p', 'div', 'br', 'li', 'ul', 'ol', 'tr', 'table', 'section', 'article',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'pre', 'hr',
}
HEADING_TAGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
EMPHASIS_TAGS = {'strong', 'b'}
SKIP_TAGS = {'script', 'style'}

# A short line ending in ':' or an all-emphasis paragraph is treated as a heading.
MAX_HEADING_CHARS = 80


class _Extractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: List[Tuple[str, bool]] = []   # (text, is_heading)
        self._buf: List[str] = []
        self._emph_buf: List[str] = []
        self._in_heading = 0
        self._in_emphasis = 0
        self._skip = 0
        self._list_item = False

    def _flush(self):
        text = re.sub(r'\s+', ' ', ''.join(self._buf)).strip()
        emph = re.sub(r'\s+', ' ', ''.join(self._emph_buf)).strip()
        if text:
            is_heading = bool(self._in_heading) or (
                emph == text and len(text) <= MAX_HEADING_CHARS and not self._list_item
            )
            prefix = '- ' if self._list_item and not is_heading else ''
            self.lines.append((prefix + text, is_heading))
        self._buf, self._emph_buf = [], []
        self._list_item = False

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip += 1
        elif tag in BLOCK_TAGS:
            self._flush()
            if tag == 'li':
                self._list_item = True
        if tag in HEADING_TAGS:
            self._in_heading += 1
        elif tag in EMPHASIS_TAGS:
            self._in_emphasis += 1

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        if tag in HEADING_TAGS:
            self._flush()
            self._in_heading = max(0, self._in_heading - 1)
        elif tag in EMPHASIS_TAGS:
            self._in_emphasis = max(0, self._in_emphasis - 1)
        elif tag in BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        if self._skip:
            return
        self._buf.append(data)
        if self._in_emphasis or self._in_heading:
            self._emph_buf.append(data)
        elif data.strip():
            self._emph_buf.append('\0')  # non-emphasized text: line is not an emphasis-only heading

    def close(self):
        super().close()
        self._flush()


def _parse(raw_html: str) -> List[Tuple[str, bool]]:
    parser = _Extractor()
    parser.feed(raw_html or '')
    parser.close()
    lines = []
    for text, is_heading in parser.lines:
        if not is_heading and text.endswith(':') and len(text) <= MAX_HEADING_CHARS and not text.startswith('- '):
            is_heading = True
        lines.append((text, is_heading))
    return lines


def unescape_html(raw: str) -> str:
    """Greenhouse returns HTML that is itself HTML-escaped (&lt;p&gt;...)."""
    raw = raw or ''
    if '&lt;' in raw and '<' not in raw:
        raw = html.unescape(raw)
    return raw


def html_to_text(raw_html: str) -> str:
    return '\n'.join(text for text, _ in _parse(raw_html)).strip()


def html_to_sections(raw_html: str) -> List[dict]:
    """Split into [{'heading', 'text'}]; text before the first heading goes under 'Overview'."""
    sections: List[dict] = []
    heading, body = 'Overview', []
    for text, is_heading in _parse(raw_html):
        if is_heading:
            if body:
                sections.append({'heading': heading, 'text': '\n'.join(body)})
            heading, body = text.rstrip(':').strip(), []
        else:
            body.append(text)
    if body:
        sections.append({'heading': heading, 'text': '\n'.join(body)})
    return sections


def plain_text_to_lines(text: str) -> str:
    return re.sub(r'\n{3,}', '\n\n', (text or '').replace('\r', '')).strip()


# Small stopword lists for a dependency-free English check.
_EN = set('the and to of a in for with you we our is are be will on as or your this that an at by from'.split())
_OTHER = set('de la le et les des en un une pour avec und der die das mit für von el los las del para con por que il di per'.split())


def looks_english(text: str, min_tokens: int = 30) -> bool:
    tokens = re.findall(r"[a-zA-Zàâçéèêëîïôûùüÿñæœäöß]+", (text or '').lower())[:600]
    if len(tokens) < min_tokens:
        return True  # too short to judge; keep
    en = sum(t in _EN for t in tokens)
    other = sum(t in _OTHER for t in tokens)
    return en >= other
