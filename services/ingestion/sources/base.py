"""
Source adapter interface and shared parsing helpers.
"""
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from services.ingestion.http import HttpClient
from services.ingestion.models import JobPosting, RawPosting


class BoardConfig(dict):
    """One entry from config/sources.yaml: {'token': ..., 'company': ..., optional 'region'}."""

    @property
    def token(self) -> str:
        return self['token']

    @property
    def company(self) -> str:
        return self.get('company') or self['token']


class SourceAdapter:
    name: str = ''

    def __init__(self, http: Optional[HttpClient] = None):
        self.http = http or HttpClient()

    def fetch_board(self, board: BoardConfig) -> List[Dict[str, Any]]:
        """Return the board's complete list of raw postings (raises BoardNotFound on 404)."""
        raise NotImplementedError

    def normalize(self, raw: Dict[str, Any], board: BoardConfig) -> JobPosting:
        raise NotImplementedError

    def fetch_and_normalize(self, board: BoardConfig) -> Iterable[RawPosting]:
        for raw in self.fetch_board(board):
            yield RawPosting(posting=self.normalize(raw, board), payload=raw)


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_epoch(value: Any, millis: bool = False) -> Optional[datetime]:
    if value in (None, ''):
        return None
    try:
        seconds = float(value) / (1000.0 if millis else 1.0)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


def dedupe_keep_order(items: Iterable[Optional[str]]) -> List[str]:
    seen, out = set(), []
    for item in items:
        item = (item or '').strip()
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out
