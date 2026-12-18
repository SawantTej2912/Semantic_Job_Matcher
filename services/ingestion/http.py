"""
Shared HTTP client for public job-board APIs: identifying User-Agent, timeouts,
retry with backoff on 429/5xx, and a polite per-host request interval.
"""
import time
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import requests

# Ashby returns 403 to clients without a real User-Agent.
USER_AGENT = 'SemanticJobMatcher/0.1 (personal research project; +https://github.com/SawantTej2912/Semantic_Job_Matcher)'
TIMEOUT_SECONDS = 60
MAX_RETRIES = 4
MIN_INTERVAL_PER_HOST = 1.0  # seconds between requests to the same host


class BoardNotFound(Exception):
    """The board token does not exist on this source (404)."""


class HttpClient:
    def __init__(self, min_interval: float = MIN_INTERVAL_PER_HOST):
        self.session = requests.Session()
        self.session.headers.update({'User-Agent': USER_AGENT, 'Accept': 'application/json'})
        self.min_interval = min_interval
        self._last_request: Dict[str, float] = {}

    def _throttle(self, host: str) -> None:
        elapsed = time.monotonic() - self._last_request.get(host, 0.0)
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_request[host] = time.monotonic()

    def get_json(self, url: str, params: Optional[Dict[str, Any]] = None) -> Any:
        host = urlparse(url).netloc
        for attempt in range(MAX_RETRIES + 1):
            self._throttle(host)
            try:
                resp = self.session.get(url, params=params, timeout=TIMEOUT_SECONDS)
            except requests.RequestException:
                if attempt == MAX_RETRIES:
                    raise
                time.sleep(2 ** attempt)
                continue
            if resp.status_code == 404:
                raise BoardNotFound(url)
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == MAX_RETRIES:
                    resp.raise_for_status()
                retry_after = resp.headers.get('Retry-After')
                time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else 2 ** (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(f"unreachable: retries exhausted for {url}")
