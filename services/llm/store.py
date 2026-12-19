"""Postgres-backed response cache and call log. Every function swallows failures: the DB must never break an LLM call."""
import json
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)
os.environ.setdefault("PGCONNECT_TIMEOUT", "3")


def cache_enabled() -> bool:
    return os.getenv("LLM_CACHE", "on").strip().lower() not in ("off", "0", "false", "no")


def cache_get(key: str) -> Optional[dict]:
    if not cache_enabled():
        return None
    try:
        from services.db.postgres import connection
        with connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT response FROM llm_cache WHERE key = %s", (key,))
            row = cur.fetchone()
            return row[0] if row else None
    except Exception as e:
        logger.debug("llm cache read failed: %s", e)
        return None


def cache_put(key: str, response: dict) -> None:
    if not cache_enabled():
        return
    try:
        from services.db.postgres import connection
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO llm_cache (key, response) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
                (key, json.dumps(response)),
            )
    except Exception as e:
        logger.debug("llm cache write failed: %s", e)


def log_call(task, provider, model, status, error_kind=None, latency_ms=None,
             prompt_tokens=None, completion_tokens=None, cache_hit=False) -> None:
    """No prompt or response text is ever written here. The row carries the current request id (if any)."""
    request_id = None
    try:
        from services.observability import trace
        request_id = trace.current_request_id()
        trace.note_llm_call(provider, model, status, cache_hit, prompt_tokens, completion_tokens)
    except Exception as e:
        logger.debug("llm trace accounting failed: %s", e)
    try:
        from services.db.postgres import connection
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO llm_calls (task, provider, model, status, error_kind, latency_ms,
                                          prompt_tokens, completion_tokens, cache_hit, request_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (task, provider, model, status, error_kind, latency_ms,
                 prompt_tokens, completion_tokens, cache_hit, request_id),
            )
    except Exception as e:
        logger.debug("llm call log failed: %s", e)
