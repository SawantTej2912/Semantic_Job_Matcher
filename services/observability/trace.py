"""
Per-request trace: a request id in a contextvar (set by the API middleware), propagated into llm_calls rows, plus
an in-memory accumulator that is written to `request_traces` when the request ends.

Stores numbers and names only (stage timings, token counts, status codes, exception type names). Writing never
raises: a trace failure must not break a request.
"""
import contextvars
import logging
import uuid
from dataclasses import dataclass, field
from typing import Dict, Optional

from services.observability import pricing

logger = logging.getLogger(__name__)


@dataclass
class RequestTrace:
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    endpoint: str = ""
    stages: Dict[str, int] = field(default_factory=dict)
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    cost_known: bool = True   # False once a call with tokens had no price: the total is then unknown (NULL)
    cloud_opt_in: bool = False
    error_kind: Optional[str] = None


_current: contextvars.ContextVar = contextvars.ContextVar("request_trace", default=None)


def start(endpoint: str = "") -> RequestTrace:
    t = RequestTrace(endpoint=endpoint)
    _current.set(t)
    return t


def current() -> Optional[RequestTrace]:
    return _current.get()


def current_request_id() -> Optional[str]:
    t = _current.get()
    return t.request_id if t else None


def clear() -> None:
    _current.set(None)


def record_stages(timings_ms: Dict[str, float]) -> None:
    """Merge stage timings (ms). 'total' is excluded: the middleware measures it. No-op outside a request."""
    t = _current.get()
    if t is None:
        return
    for k, v in (timings_ms or {}).items():
        if k != "total" and v is not None:
            t.stages[k] = int(round(v))


def set_cloud_opt_in(value: bool) -> None:
    t = _current.get()
    if t is not None:
        t.cloud_opt_in = bool(value)


def set_error_kind(kind: str) -> None:
    t = _current.get()
    if t is not None and not t.error_kind:
        t.error_kind = kind


def note_llm_call(provider: str, model: Optional[str], status: str, cache_hit: bool,
                  prompt_tokens: Optional[int], completion_tokens: Optional[int]) -> None:
    """Called from services.llm.store.log_call. Skipped providers are not calls; cache hits cost nothing."""
    t = _current.get()
    if t is None or status == "skipped":
        return
    t.llm_calls += 1
    if cache_hit:
        return
    t.prompt_tokens += prompt_tokens or 0
    t.completion_tokens += completion_tokens or 0
    if prompt_tokens or completion_tokens:
        cost = pricing.estimate_cost(provider, model, prompt_tokens, completion_tokens)
        if cost is None:
            t.cost_known = False
        else:
            t.cost_usd += cost


def write(t: RequestTrace, http_status: int, total_ms: float) -> bool:
    """Insert the trace row. Never raises; returns True when written."""
    try:
        from psycopg2.extras import Json
        from services.db.postgres import connection
        ok = http_status < 400
        kind = None if ok else (t.error_kind or ("rate_limit" if http_status == 429
                                                   else "client_error" if http_status < 500 else "server_error"))
        cost = round(t.cost_usd, 6) if t.cost_known else None
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO request_traces (request_id, endpoint, status, http_status, total_ms, stages, llm_calls,
                                               prompt_tokens, completion_tokens, est_cost_usd, cloud_opt_in, error_kind)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (t.request_id, t.endpoint, "ok" if ok else "error", http_status, int(round(total_ms)), Json(t.stages),
                 t.llm_calls, t.prompt_tokens, t.completion_tokens, cost, t.cloud_opt_in, kind))
        return True
    except Exception as e:
        logger.warning("could not write request trace: %s", type(e).__name__)
        return False
