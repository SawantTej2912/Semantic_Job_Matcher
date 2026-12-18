"""
Greenhouse public job-board API.
GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
"""
from typing import Any, Dict, List

from services.ingestion.enrich import normalize_workplace_type
from services.ingestion.models import JobPosting
from services.ingestion.sources.base import BoardConfig, SourceAdapter, dedupe_keep_order, parse_iso
from services.ingestion.text import html_to_sections, html_to_text, unescape_html

API = 'https://boards-api.greenhouse.io/v1/boards/{token}/jobs'


class GreenhouseAdapter(SourceAdapter):
    name = 'greenhouse'

    def fetch_board(self, board: BoardConfig) -> List[Dict[str, Any]]:
        data = self.http.get_json(API.format(token=board.token), params={'content': 'true'})
        return data.get('jobs', [])

    def normalize(self, raw: Dict[str, Any], board: BoardConfig) -> JobPosting:
        content_html = unescape_html(raw.get('content') or '')
        location = (raw.get('location') or {}).get('name') or ''
        offices = [o.get('name') for o in raw.get('offices') or []]
        departments = [d.get('name') for d in raw.get('departments') or []]
        workplace_meta = next(
            (m.get('value') for m in raw.get('metadata') or []
             if (m.get('name') or '').strip().lower() == 'workplace type' and isinstance(m.get('value'), str)),
            None,
        )
        workplace = normalize_workplace_type(workplace_meta, location_text=location)
        return JobPosting(
            source=self.name,
            board=board.token,
            source_job_id=str(raw['id']),
            company=raw.get('company_name') or board.company,
            title=(raw.get('title') or '').strip(),
            department=departments[0] if departments else None,
            workplace_type=workplace,
            is_remote=workplace == 'remote',
            locations=dedupe_keep_order([location, *offices]),
            description_text=html_to_text(content_html),
            description_html=content_html,
            sections=html_to_sections(content_html),
            apply_url=raw.get('absolute_url'),
            language=raw.get('language'),
            source_posted_at=parse_iso(raw.get('first_published')),
            source_updated_at=parse_iso(raw.get('updated_at')),
        )
