"""LLM layer tests: fake HTTP layer, in-memory cache/log (no network, no Postgres), plus one integration test."""
import json
import uuid

import pytest
import requests
from pydantic import BaseModel

from services.llm import client, routing, store
from services.llm.client import LLMUnavailableError, RateLimitExhaustedError


_REAL = (store.cache_get, store.cache_put, store.log_call)


class Out(BaseModel):
    ok: bool
    word: str


def reply(content, usage=(5, 7)):
    body = {"choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}}
    return 200, body


GOOD = json.dumps({"ok": True, "word": "pear"})


class Net:
    """Scripted responses per call; each item is (status, body) or an exception instance. Records (url, key, model)."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, url, headers, payload, timeout):
        self.calls.append((url, headers.get("Authorization", ""), payload["model"], payload))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def hosts(self):
        return [c[0].split("/")[2] for c in self.calls]


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k in ("LLM_ROUTE_EVAL_GENERATE", "LLM_ROUTE_RESUME_PROFILE", "LLM_ROUTE_SKILL_GAP", "LLM_ROUTE_EVAL_JUDGE",
              "LLM_ALLOW_CLOUD_RESUME_DATA", "GEMINI_API_KEY", "GROQ_MODEL", "GEMINI_MODEL", "OLLAMA_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "g-key")
    monkeypatch.setenv("GEMINI_API_KEYS", "gem-1,gem-2")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test/v1")
    monkeypatch.setattr(client, "_gemini_start", 0)

    cache, log = {}, []
    monkeypatch.setattr(store, "cache_get", lambda k: cache.get(k))
    monkeypatch.setattr(store, "cache_put", lambda k, v: cache.setdefault(k, v))
    monkeypatch.setattr(store, "log_call", lambda *a, **kw: log.append((a, kw)))
    return {"cache": cache, "log": log}


def use(monkeypatch, script):
    net = Net(script)
    monkeypatch.setattr(client, "_http_post", net)
    return net


def test_fallback_on_429_5xx_timeout(monkeypatch):
    net = use(monkeypatch, [(500, "boom"), requests.Timeout(), reply("hello")])
    monkeypatch.setenv("GEMINI_API_KEYS", "only-one")
    res = client.complete("eval_generate", prompt="hi")
    assert net.hosts == ["api.groq.com", "generativelanguage.googleapis.com", "ollama.test"]
    assert (res.provider, res.text, res.cached) == ("ollama", "hello", False)
    assert (res.prompt_tokens, res.completion_tokens) == (5, 7)


def test_fallback_on_429_and_connection_error(monkeypatch):
    net = use(monkeypatch, [(429, ""), (429, ""), (429, ""), reply("x")])
    res = client.complete("eval_generate", prompt="hi")
    # groq 429, gemini key1 429, gemini key2 429, then ollama
    assert net.hosts[-1] == "ollama.test" and res.provider == "ollama"
    use(monkeypatch, [requests.ConnectionError(), reply("y")])
    assert client.complete("eval_generate", prompt="other").provider == "gemini"


def test_gemini_key_rotation_on_429(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini")
    net = use(monkeypatch, [(429, ""), reply("ok")])
    res = client.complete("eval_generate", prompt="hi")
    assert res.provider == "gemini"
    assert [c[1] for c in net.calls] == ["Bearer gem-1", "Bearer gem-2"]
    assert client._gemini_start == 1


def test_invalid_json_retries_once_then_succeeds(monkeypatch):
    net = use(monkeypatch, [reply("not json"), reply(GOOD)])
    res = client.complete("eval_judge", prompt="hi", schema=Out)
    assert net.hosts == ["generativelanguage.googleapis.com"] * 2
    assert res.data == {"ok": True, "word": "pear"}
    assert net.calls[0][3]["response_format"] == {"type": "json_object"}


def test_invalid_json_twice_falls_back(monkeypatch):
    net = use(monkeypatch, [reply("nope"), reply("still nope"), reply(GOOD)])
    res = client.complete("eval_judge", prompt="hi", schema=Out)
    assert net.hosts == ["generativelanguage.googleapis.com"] * 2 + ["api.groq.com"]
    assert res.provider == "groq"


def test_schema_validation_failure_falls_back(monkeypatch):
    bad = json.dumps({"ok": "maybe", "extra": 1})
    net = use(monkeypatch, [reply(bad), reply(bad), reply(GOOD)])
    res = client.complete("eval_judge", prompt="hi", schema=Out)
    assert res.provider == "groq" and res.data["word"] == "pear"


def test_fenced_json_is_accepted(monkeypatch):
    use(monkeypatch, [reply("```json\n" + GOOD + "\n```")])
    assert client.complete("eval_judge", prompt="hi", schema=Out).data["ok"] is True


def test_pii_guard_skips_cloud_for_resume_tasks(monkeypatch, env):
    monkeypatch.setenv("LLM_ROUTE_RESUME_PROFILE", "groq,gemini,ollama")
    net = use(monkeypatch, [reply(json.dumps({"skills": ["Python"]}))])
    res = client.complete("resume_profile", prompt="resume", schema=None)
    assert net.hosts == ["ollama.test"] and res.provider == "ollama"
    skipped = [a[1] for a, kw in env["log"] if a[3] == "skipped"]
    assert skipped == ["groq", "gemini"] and all(kw["error_kind"] == "pii_guard" for a, kw in env["log"] if a[3] == "skipped")


def test_pii_guard_flag_allows_cloud(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_RESUME_PROFILE", "groq,ollama")
    monkeypatch.setenv("LLM_ALLOW_CLOUD_RESUME_DATA", "true")
    net = use(monkeypatch, [reply(GOOD)])
    assert client.complete("resume_profile", prompt="resume").provider == "groq"
    assert net.hosts == ["api.groq.com"]


def test_env_route_override(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "ollama")
    net = use(monkeypatch, [reply("t")])
    assert client.complete("eval_generate", prompt="hi").provider == "ollama"
    assert net.hosts == ["ollama.test"]
    assert routing.resolve_chain("eval_judge")[0] == ["gemini", "groq"]


def test_model_env_override(monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "tiny")
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "ollama")
    net = use(monkeypatch, [reply("t")])
    assert client.complete("eval_generate", prompt="hi").model == "tiny"
    assert net.calls[0][2] == "tiny"


def test_cache_hit_makes_no_http_call(monkeypatch):
    net = use(monkeypatch, [reply(GOOD)])
    first = client.complete("eval_judge", prompt="same", schema=Out)
    assert first.cached is False
    net2 = use(monkeypatch, [])
    second = client.complete("eval_judge", prompt="same", schema=Out)
    assert second.cached is True and second.data == first.data and net2.calls == []
    # different params -> different key
    use(monkeypatch, [reply(GOOD)])
    assert client.complete("eval_judge", prompt="same", schema=Out, temperature=0.9).cached is False


def test_failures_are_not_cached(monkeypatch, env):
    use(monkeypatch, [reply("bad"), reply("bad"), reply("bad"), reply("bad")])
    with pytest.raises(LLMUnavailableError):
        client.complete("eval_judge", prompt="x", schema=Out)
    assert env["cache"] == {}


def test_chain_exhausted_raises_with_reasons(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEYS", "k")
    use(monkeypatch, [(500, ""), (500, ""), requests.Timeout()])
    with pytest.raises(LLMUnavailableError) as ei:
        client.complete("eval_generate", prompt="hi")
    assert [r for _, r in ei.value.reasons] == ["http_500", "http_500", "timeout"]
    assert not isinstance(ei.value, RateLimitExhaustedError)


def test_all_429_raises_rate_limit_error(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_JUDGE", "groq")
    use(monkeypatch, [(429, "")])
    with pytest.raises(RateLimitExhaustedError):
        client.complete("eval_judge", prompt="x")


def test_missing_keys_skip_provider(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY")
    monkeypatch.delenv("GEMINI_API_KEYS")
    net = use(monkeypatch, [reply("t")])
    assert client.complete("eval_generate", prompt="hi").provider == "ollama"
    assert net.hosts == ["ollama.test"]
    assert client.is_available("eval_judge") is False
    assert client.is_available("resume_profile") is True


@pytest.mark.integration
def test_cache_and_log_roundtrip_in_postgres(monkeypatch):
    monkeypatch.setattr(store, "cache_get", _REAL[0])
    monkeypatch.setattr(store, "cache_put", _REAL[1])
    monkeypatch.setattr(store, "log_call", _REAL[2])
    try:
        from services.db.migrate import apply_migrations
        from services.db.postgres import connection, get_connection
        get_connection().close()
        apply_migrations()
    except Exception as e:
        pytest.skip(f"Postgres not available: {e}")
    key = "test-" + uuid.uuid4().hex
    task = "test_" + uuid.uuid4().hex[:8]
    try:
        assert store.cache_get(key) is None
        store.cache_put(key, {"text": "t", "data": {"a": 1}})
        assert store.cache_get(key)["data"] == {"a": 1}
        store.log_call(task, "ollama", "m", "ok", latency_ms=5, prompt_tokens=1, completion_tokens=2)
        with connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT provider, status, cache_hit FROM llm_calls WHERE task=%s", (task,))
            assert cur.fetchall() == [("ollama", "ok", False)]
    finally:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM llm_cache WHERE key=%s", (key,))
            cur.execute("DELETE FROM llm_calls WHERE task=%s", (task,))


def test_profile_schema_tolerates_messy_local_model_output():
    from services.llm.schemas import ProfileOut
    p = ProfileOut.model_validate({
        "skills": ["Python", {"name": "SQL"}], "experience_years": "2.5",
        "summary": ["One.", "Two."], "key_strengths": "Leadership",
        "education": {"degree": "B.S.", "field": "CS"}, "job_titles": [{"title": "Engineer"}]})
    assert p.skills == ["Python", "SQL"] and p.experience_years == 2
    assert p.education == "B.S., CS" and p.key_strengths == ["Leadership"] and p.job_titles == ["Engineer"]


def test_resume_tasks_are_never_cached(monkeypatch, env):
    monkeypatch.setenv("LLM_ROUTE_RESUME_PROFILE", "ollama")
    use(monkeypatch, [reply(GOOD), reply(GOOD)])
    assert client.complete("resume_profile", prompt="r").cached is False
    assert client.complete("resume_profile", prompt="r").cached is False
    assert env["cache"] == {}


def test_eval_tasks_blocked_outside_eval_mode(monkeypatch):
    from services.llm import routing
    monkeypatch.delenv('LLM_EVAL_MODE', raising=False)
    for task in [t for t in routing.TASKS if t.startswith('eval_')]:
        with pytest.raises(PermissionError):
            routing.resolve_chain(task)
    assert routing.resolve_chain('skill_gap')[0] == ['ollama']
