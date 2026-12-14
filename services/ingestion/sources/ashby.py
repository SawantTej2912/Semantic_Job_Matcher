"""
Ashby public job-board API (requires a real User-Agent header, see http.py).
GET https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true
"""
from typing import Any, Dict, List, Optional

from services.ingestion.enrich import normalize_workplace_type
from services.ingestion.models import Compensation, JobPosting
from services.ingestion.sources.base import BoardConfig, SourceAdapter, dedupe_keep_order, parse_iso
from services.ingestion.text import html_to_sections, html_to_text, plain_text_to_lines

API = 'https://api.ashbyhq.com/posting-api/job-board/{token}'


def _salary(compensation: Dict[str, Any]) -> Optional[Compensation]:
    for component in compensation.get('summaryComponents') or []:
        if component.get('compensationType') == 'Salary':
            return Compensation(
                min=component.get('minValue'), max=component.get('maxValue'),
                currency=component.get('currencyCode'), interval=component.get('interval'),
                raw=compensation.get('scrapeableCompensationSalarySummary') or compensation.get('compensationTierSummary'),
            )
    summary = compensation.get('compensationTierSummary')
    return Compensation(raw=summary) if summary else None


class AshbyAdapter(SourceAdapter):
    name = 'ashby'

    def fetch_board(self, board: BoardConfig) -> List[Dict[str, Any]]:
        data = self.http.get_json(API.format(token=board.token), params={'includeCompensation': 'true'})
        return [job for job in data.get('jobs', []) if job.get('isListed', True)]

    def normalize(self, raw: Dict[str, Any], board: BoardConfig) -> JobPosting:
        html = raw.get('descriptionHtml') or ''
        text = html_to_text(html) if html else plain_text_to_lines(raw.get('descriptionPlain') or '')
        location = raw.get('location') or ''
        secondary = [s.get('location') for s in raw.get('secondaryLocations') or []]
        workplace = normalize_workplace_type(raw.get('workplaceType'), is_remote=bool(raw.get('isRemote')),
                                             location_text=location)
        return JobPosting(
            source=self.name,
            board=board.token,
            source_job_id=str(raw['id']),
            company=board.company,
            title=(raw.get('title') or '').strip(),
            department=raw.get('department') or raw.get('team'),
            employment_type=raw.get('employmentType'),
            workplace_type=workplace,
            is_remote=bool(raw.get('isRemote')) or workplace == 'remote',
            locations=dedupe_keep_order([location, *secondary]),
            description_text=text,
            description_html=html or None,
            sections=html_to_sections(html) if html else [],
            compensation=_salary(raw.get('compensation') or {}),
            apply_url=raw.get('jobUrl') or raw.get('applyUrl'),
            source_posted_at=parse_iso(raw.get('publishedAt')),
        )
