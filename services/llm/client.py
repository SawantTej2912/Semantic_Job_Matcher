"""
OpenAI-compatible chat-completions client for Groq, Gemini and Ollama, with task routing,
fallback, schema validation, a response cache and a call log.

Public API: complete(task, messages=None, prompt=None, schema=None, max_tokens=..., temperature=...).
"""
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import requests

from services.llm import routing, store

logger = logging.getLogger(__name__)

PROVIDERS = {
    "groq": {
        "base_url": lambda: "https://api.groq.com/openai/v1",
        "model_env": "GROQ_MODEL", "default_model": "openai/gpt-oss-20b",
        "timeout_env": "GROQ_TIMEOUT", "default_timeout": 60.0,
    },
    "gemini": {
        "base_url": lambda: "https://generativelanguage.googleapis.com/v1beta/openai",
        "model_env": "GEMINI_MODEL", "default_model": "gemini-3.1-flash-lite",
        "timeout_env": "GEMINI_TIMEOUT", "default_timeout": 60.0,
    },
    "ollama": {
        "base_url": lambda: os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").rstrip("/"),
        "model_env": "OLLAMA_MODEL", "default_model": "llama3.1:8b",
        "timeout_env": "OLLAMA_TIMEOUT", "default_timeout": 180.0,
    },
}


class LLMUnavailableError(Exception):
    """Every provider in the task's chain failed or was unavailable. `reasons` = [(provider, reason)]."""

    def __init__(self, task: str, reasons: List[Tuple[str, str]]):
        self.task = task
        self.reasons = reasons
        super().__init__(f"No LLM provider could serve task '{task}': "
                         + ", ".join(f"{p}={r}" for p, r in reasons))


class RateLimitExhaustedError(LLMUnavailableError):
    """Every attempted provider answered 429; routes map this to HTTP 429."""


class _ProviderFailure(Exception):
    def __init__(self, kind: str):
        self.kind = kind
        super().__init__(kind)


@dataclass
class LLMResult:
    text: str
    data: Optional[dict]
    provider: str
    model: str
    cached: bool
    latency_ms: int
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None


# ---- configuration helpers -------------------------------------------------

def _keys(provider: str) -> List[str]:
    if provider == "groq":
        k = os.getenv("GROQ_API_KEY", "").strip()
        return [k] if k else []
    if provider == "gemini":
        multi = [k.strip() for k in os.getenv("GEMINI_API_KEYS", "").split(",") if k.strip()]
        if multi:
            return multi
        single = os.getenv("GEMINI_API_KEY", "").strip()
        return [single] if single else []
    return [""]  # ollama needs no key


def _model(provider: str) -> str:
    cfg = PROVIDERS[provider]
    return os.getenv(cfg["model_env"], "").strip() or cfg["default_model"]


def _timeout(provider: str) -> float:
    cfg = PROVIDERS[provider]
    try:
        return float(os.getenv(cfg["timeout_env"], "") or cfg["default_timeout"])
    except ValueError:
        return cfg["default_timeout"]


def is_available(task: str, allow_cloud_resume_data: bool = False) -> bool:
    """True when at least one provider in the (guarded) chain is configured. Does not probe the network."""
    usable, _ = routing.resolve_chain(task, allow_cloud_resume_data)
    return any(_keys(p) for p in usable)


# ---- HTTP (the one function tests replace) ----------------------------------

def _http_post(url: str, headers: dict, payload: dict, timeout: float) -> Tuple[int, Any]:
    """Returns (status_code, parsed_json_or_text). Raises requests exceptions on timeout/connection errors."""
    r = requests.post(url, headers=headers, json=payload, timeout=timeout)
    try:
        body = r.json()
    except ValueError:
        body = r.text
    return r.status_code, body


_INVALID_KEY_MARKERS = ("api_key_invalid", "api key not valid", "api key expired", "invalid api key",
                        "api key is invalid", "expired")


def _is_invalid_key(status: int, body: Any) -> bool:
    """401/403/400 whose error says the API key is invalid or expired (Gemini answers 400 API_KEY_INVALID).
    Any other 400 is a bad request and must fail fast: rotating keys would not help."""
    if status not in (400, 401, 403):
        return False
    try:
        text = (body if isinstance(body, str) else json.dumps(body)).lower()
    except (TypeError, ValueError):
        return False
    return any(m in text for m in _INVALID_KEY_MARKERS)


# ---- one provider -----------------------------------------------------------

_gemini_start = 0  # index of the last key that worked


def _call_once(provider: str, model: str, messages: list, want_json: bool,
               max_tokens: int, temperature: float) -> dict:
    """One request (with key rotation on 429). Returns {text, prompt_tokens, completion_tokens}."""
    global _gemini_start
    keys = _keys(provider)
    if not keys:
        raise _ProviderFailure("no_key")
    base = PROVIDERS[provider]["base_url"]()
    payload = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature}
    if want_json:
        payload["response_format"] = {"type": "json_object"}
    if provider == "groq" and "gpt-oss" in model:
        payload["reasoning_effort"] = "low"  # reasoning tokens count against max_tokens

    start = _gemini_start if provider == "gemini" else 0
    saw_rate_limit = False
    saw_invalid_key = False
    for i in range(len(keys)):
        idx = (start + i) % len(keys)
        headers = {"Content-Type": "application/json"}
        if keys[idx]:
            headers["Authorization"] = f"Bearer {keys[idx]}"
        try:
            status, body = _http_post(f"{base}/chat/completions", headers, payload, _timeout(provider))
        except requests.Timeout:
            raise _ProviderFailure("timeout")
        except requests.RequestException:
            raise _ProviderFailure("connection")

        if status == 429:
            saw_rate_limit = True
            logger.warning("%s key #%d rate limited", provider, idx + 1)
            continue  # rotate to the next key, if any
        if _is_invalid_key(status, body):
            saw_invalid_key = True
            logger.warning("%s key #%d rejected as invalid or expired (HTTP %d)", provider, idx + 1, status)
            continue  # a bad key is a key failure: rotate, then fall through the provider chain
        if status >= 500:
            raise _ProviderFailure(f"http_{status}")
        if status in (401, 403):
            raise _ProviderFailure("auth")
        if status >= 400:
            raise _ProviderFailure(f"http_{status}")
        try:
            text = body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise _ProviderFailure("bad_response")
        if not text.strip():
            raise _ProviderFailure("empty_response")
        usage = body.get("usage") or {}
        if provider == "gemini":
            _gemini_start = idx
        return {"text": text, "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens")}
    raise _ProviderFailure("rate_limit" if saw_rate_limit else "invalid_key")


def _parse_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t).strip()
    data = json.loads(t)
    if not isinstance(data, dict):
        raise ValueError("JSON root is not an object")
    return data


def _validate(text: str, schema) -> dict:
    data = _parse_json(text)
    if schema is not None:
        data = schema.model_validate(data).model_dump()
    return data


# ---- public API -------------------------------------------------------------

def _cache_key(provider, model, messages, max_tokens, temperature, want_json, schema) -> str:
    blob = json.dumps({"p": provider, "m": model, "msgs": messages, "mt": max_tokens, "t": temperature,
                       "json": want_json, "schema": schema.__name__ if schema else None},
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def complete(task: str, messages: Optional[List[Dict[str, str]]] = None, prompt: Optional[str] = None,
             schema=None, max_tokens: int = 1500, temperature: float = 0.3,
             allow_cloud_resume_data: bool = False) -> LLMResult:
    """allow_cloud_resume_data: explicit per-call opt-in that lets a resume task use its cloud chain (see routing);
    the env flag LLM_ALLOW_CLOUD_RESUME_DATA is not touched. Callers pass it only for an upload whose user ticked the box."""
    cfg = routing.task_config(task)
    if messages is None:
        if prompt is None:
            raise ValueError("complete() needs messages or prompt")
        messages = [{"role": "user", "content": prompt}]
    want_json = bool(cfg["json"] or schema is not None)

    usable, skipped = routing.resolve_chain(task, allow_cloud_resume_data)
    reasons: List[Tuple[str, str]] = list(skipped)
    for provider, reason in skipped:
        store.log_call(task, provider, None, "skipped", error_kind=reason)

    # Resume-derived responses are never cached (the cache would otherwise outlive the resume's delete endpoint).
    use_cache = not cfg["contains_resume_data"]

    # Cache first: a hit from any provider in the chain avoids the network entirely.
    configured = []
    for provider in usable:
        if not _keys(provider):
            reasons.append((provider, "no_key"))
            store.log_call(task, provider, None, "skipped", error_kind="no_key")
        else:
            configured.append(provider)
    t0 = time.time()
    for provider in configured if use_cache else []:
        model = _model(provider)
        hit = store.cache_get(_cache_key(provider, model, messages, max_tokens, temperature, want_json, schema))
        if hit:
            latency = int((time.time() - t0) * 1000)
            store.log_call(task, provider, model, "ok", latency_ms=latency, cache_hit=True,
                           prompt_tokens=hit.get("prompt_tokens"), completion_tokens=hit.get("completion_tokens"))
            return LLMResult(text=hit["text"], data=hit.get("data"), provider=provider, model=model, cached=True,
                             latency_ms=latency, prompt_tokens=hit.get("prompt_tokens"),
                             completion_tokens=hit.get("completion_tokens"))

    for provider in configured:
        model = _model(provider)
        attempts = 2 if want_json else 1  # one retry on invalid JSON
        for attempt in range(attempts):
            t = time.time()
            try:
                raw = _call_once(provider, model, messages, want_json, max_tokens, temperature)
                latency = int((time.time() - t) * 1000)
                data = None
                if want_json:
                    try:
                        data = _validate(raw["text"], schema)
                    except Exception as e:  # JSONDecodeError, ValueError, pydantic ValidationError
                        store.log_call(task, provider, model, "error", error_kind="invalid_json",
                                       latency_ms=latency, prompt_tokens=raw["prompt_tokens"],
                                       completion_tokens=raw["completion_tokens"])
                        # Never log the exception text: pydantic errors echo the offending input (may be PII).
                        where = [".".join(map(str, d["loc"])) for d in e.errors()] if hasattr(e, "errors") else ""
                        logger.warning("%s returned invalid JSON for %s (attempt %d): %s %s",
                                       provider, task, attempt + 1, type(e).__name__, where)
                        if attempt + 1 < attempts:
                            continue
                        raise _ProviderFailure("invalid_json")
                store.log_call(task, provider, model, "ok", latency_ms=latency,
                               prompt_tokens=raw["prompt_tokens"], completion_tokens=raw["completion_tokens"])
                if use_cache:
                    store.cache_put(_cache_key(provider, model, messages, max_tokens, temperature, want_json, schema),
                                    {"text": raw["text"], "data": data, "prompt_tokens": raw["prompt_tokens"],
                                     "completion_tokens": raw["completion_tokens"]})
                return LLMResult(text=raw["text"], data=data, provider=provider, model=model, cached=False,
                                 latency_ms=latency, prompt_tokens=raw["prompt_tokens"],
                                 completion_tokens=raw["completion_tokens"])
            except _ProviderFailure as f:
                if f.kind != "invalid_json":  # invalid_json already logged above
                    store.log_call(task, provider, model, "error", error_kind=f.kind,
                                   latency_ms=int((time.time() - t) * 1000))
                reasons.append((provider, f.kind))
                logger.warning("LLM provider %s failed for %s: %s", provider, task, f.kind)
                break

    attempted = [r for p, r in reasons if r not in ("pii_guard", "no_key", "unknown_provider")]
    if attempted and all(r == "rate_limit" for r in attempted):
        raise RateLimitExhaustedError(task, reasons)
    raise LLMUnavailableError(task, reasons)
