"""
RemoteOK public API (~100 most recent remote jobs). Its terms ask for attribution:
keep the RemoteOK URL as apply_url and show the source in the UI.
GET https://remoteok.com/api
"""
from typing import Any, Dict, List

from services.ingestion.models import Compensation, JobPosting
from services.ingestion.sources.base import BoardConfig, SourceAdapter, dedupe_keep_order, parse_epoch, parse_iso
from services.ingestion.text import html_to_sections, html_to_text

API = 'https://remoteok.com/api'


class RemoteOKAdapter(SourceAdapter):
    name = 'remoteok'

    def fetch_board(self, board: BoardConfig) -> List[Dict[str, Any]]:
        data = self.http.get_json(API)
        # Element 0 is a legal notice, not a job.
        return [item for item in data if isinstance(item, dict) and item.get('id') and item.get('position')]

    def normalize(self, raw: Dict[str, Any], board: BoardConfig) -> JobPosting:
        html = raw.get('description') or ''
        salary_min, salary_max = raw.get('salary_min') or None, raw.get('salary_max') or None
        return JobPosting(
            source=self.name,
            board=board.token,
            source_job_id=str(raw['id']),
            company=(raw.get('company') or '').strip() or 'Unknown',
            title=(raw.get('position') or '').strip(),
            workplace_type='remote',
            is_remote=True,
            locations=dedupe_keep_order([raw.get('location') or 'Remote']),
            description_text=html_to_text(html),
            description_html=html,
            sections=html_to_sections(html),
            compensation=Compensation(min=salary_min, max=salary_max, currency='USD', interval='1 YEAR')
            if (salary_min or salary_max) else None,
            apply_url=raw.get('url') or raw.get('apply_url'),
            source_posted_at=parse_iso(raw.get('date')) or parse_epoch(raw.get('epoch')),
        )
