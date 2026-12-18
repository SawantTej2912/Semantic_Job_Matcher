"""
Lever public postings API.
GET https://api.lever.co/v0/postings/{site}?mode=json  (EU boards: api.eu.lever.co)
"""
from typing import Any, Dict, List

from services.ingestion.enrich import normalize_workplace_type
from services.ingestion.models import Compensation, JobPosting
from services.ingestion.sources.base import BoardConfig, SourceAdapter, dedupe_keep_order, parse_epoch
from services.ingestion.text import html_to_sections, html_to_text

API = {'global': 'https://api.lever.co/v0/postings/{token}', 'eu': 'https://api.eu.lever.co/v0/postings/{token}'}
PAGE_SIZE = 100


class LeverAdapter(SourceAdapter):
    name = 'lever'

    def fetch_board(self, board: BoardConfig) -> List[Dict[str, Any]]:
        url = API[board.get('region', 'global')].format(token=board.token)
        postings: List[Dict[str, Any]] = []
        skip = 0
        while True:
            page = self.http.get_json(url, params={'mode': 'json', 'skip': skip, 'limit': PAGE_SIZE})
            postings.extend(page)
            if len(page) < PAGE_SIZE:
                return postings
            skip += PAGE_SIZE

    def normalize(self, raw: Dict[str, Any], board: BoardConfig) -> JobPosting:
        categories = raw.get('categories') or {}
        location = categories.get('location') or ''
        # Lever splits content into description, titled lists ("What We Require") and closing text.
        html_parts = [raw.get('description') or '']
        sections = html_to_sections(raw.get('description') or '')
        text_parts = [html_to_text(raw.get('description') or '') or (raw.get('descriptionPlain') or '').strip()]
        for item in raw.get('lists') or []:
            heading = (item.get('text') or '').strip()
            body = html_to_text(f"<ul>{item.get('content') or ''}</ul>")
            html_parts.append(f"<h3>{heading}</h3><ul>{item.get('content') or ''}</ul>")
            if body:
                sections.append({'heading': heading or 'Details', 'text': body})
                text_parts.append(f"{heading}\n{body}" if heading else body)
        additional = raw.get('additional') or ''
        if additional:
            html_parts.append(additional)
            sections.extend(html_to_sections(additional))
            text_parts.append(html_to_text(additional))

        salary = raw.get('salaryRange') or None
        compensation = None
        if salary:
            compensation = Compensation(
                min=salary.get('min'), max=salary.get('max'),
                currency=salary.get('currency'), interval=salary.get('interval'),
            )
        workplace = normalize_workplace_type(raw.get('workplaceType'), location_text=location)
        return JobPosting(
            source=self.name,
            board=board.token,
            source_job_id=str(raw['id']),
            company=board.company,
            title=(raw.get('text') or '').strip(),
            department=categories.get('team') or categories.get('department'),
            employment_type=categories.get('commitment'),
            workplace_type=workplace,
            is_remote=workplace == 'remote',
            locations=dedupe_keep_order([location, *(categories.get('allLocations') or [])]),
            description_text='\n\n'.join(p for p in text_parts if p).strip(),
            description_html=''.join(html_parts),
            sections=sections,
            compensation=compensation,
            apply_url=raw.get('hostedUrl') or raw.get('applyUrl'),
            source_posted_at=parse_epoch(raw.get('createdAt'), millis=True),
        )
