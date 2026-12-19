"""Phase 4: failure paths (no network, no real LLM), key rotation on invalid keys, health, corrupt uploads."""
import logging

import pytest
import requests

from services.llm import client, routing, store
from services.llm.client import LLMUnavailableError, RateLimitExhaustedError
from tests.test_llm import GOOD, Out, Net, reply, use  # noqa: F401
from tests.test_llm import env  # noqa: F401  (autouse fixture: keys, in-memory cache/log)

fitz = pytest.importorskip("fitz")
pytest.importorskip("fastapi")
pytest.importorskip("httpx")


# ---- invalid / expired key rotates (observed in Phase 3.5: a 400 used to fail fast) -------------------------------

KEY_BAD = (400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                           "status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}})
KEY_BAD_LIST = (400, [{"error": {"code": 400, "message": "API key expired. Please renew the API key."}}])


def test_invalid_key_400_rotates_to_next_key(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini")
    net = use(monkeypatch, [KEY_BAD, reply("ok")])
    res = client.complete("eval_generate", prompt="hi")
    assert res.provider == "gemini" and res.text == "ok"
    assert [c[1] for c in net.calls] == ["Bearer gem-1", "Bearer gem-2"]
    assert client._gemini_start == 1  # the good key is tried first next time


def test_expired_key_in_list_body_rotates(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini")
    net = use(monkeypatch, [KEY_BAD_LIST, reply("ok")])
    assert client.complete("eval_generate", prompt="hi").text == "ok" and len(net.calls) == 2


def test_401_and_403_with_invalid_key_message_rotate(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini")
    net = use(monkeypatch, [(403, {"error": {"message": "API key not valid"}}), reply("ok")])
    assert client.complete("eval_generate", prompt="hi").provider == "gemini" and len(net.calls) == 2


def test_all_keys_invalid_falls_through_the_chain(monkeypatch):
    # gemini: both keys invalid -> chain continues to ollama
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini,ollama")
    net = use(monkeypatch, [KEY_BAD, KEY_BAD, reply("local")])
    res = client.complete("eval_generate", prompt="hi")
    assert res.provider == "ollama" and net.hosts == ["generativelanguage.googleapis.com"] * 2 + ["ollama.test"]


def test_all_keys_invalid_alone_is_unavailable_not_rate_limit(monkeypatch, env):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini")
    use(monkeypatch, [KEY_BAD, KEY_BAD])
    with pytest.raises(LLMUnavailableError) as ei:
        client.complete("eval_generate", prompt="hi")
    assert not isinstance(ei.value, RateLimitExhaustedError)
    assert ei.value.reasons == [("gemini", "invalid_key")]
    assert [kw.get("error_kind") for _, kw in env["log"] if kw.get("status") == "error" or True][-1] == "invalid_key"


def test_other_400_still_fails_fast_without_rotating(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini")
    net = use(monkeypatch, [(400, {"error": {"message": "Unsupported parameter: foo"}}), reply("never")])
    with pytest.raises(LLMUnavailableError) as ei:
        client.complete("eval_generate", prompt="hi")
    assert len(net.calls) == 1 and ei.value.reasons == [("gemini", "http_400")]


def test_plain_401_without_key_message_is_auth_failure(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini")
    net = use(monkeypatch, [(401, {"error": {"message": "unauthorized"}}), reply("never")])
    with pytest.raises(LLMUnavailableError) as ei:
        client.complete("eval_generate", prompt="hi")
    assert len(net.calls) == 1 and ei.value.reasons == [("gemini", "auth")]


def test_all_gemini_keys_429_raises_rate_limit_exhausted(monkeypatch):
    monkeypatch.setenv("LLM_ROUTE_EVAL_GENERATE", "gemini")
    net = use(monkeypatch, [(429, ""), (429, "")])
    with pytest.raises(RateLimitExhaustedError):
        client.complete("eval_generate", prompt="hi")
    assert len(net.calls) == 2  # both keys tried


def test_eval_tasks_blocked_outside_eval_mode_still(monkeypatch):
    monkeypatch.delenv("LLM_EVAL_MODE", raising=False)
    for task in [t for t in routing.TASKS if t.startswith("eval_")]:
        with pytest.raises(PermissionError):
            client.complete(task, prompt="x")


# ---- service-level fallbacks ----------------------------------------------------------------------------------

def make_pdf(lines):
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=11)
        y += 16
    data = doc.tobytes()
    doc.close()
    return data


SYNTH_LINES = ["Jordan Sample", "jordan.sample@example.com  555-010-0199", "https://example.com/in/jordan-sample",
               "SUMMARY", "Backend engineer who builds data services.", "SKILLS", "Python, SQL, Docker, PostgreSQL",
               "EXPERIENCE", "Software Engineer, Acme Test Co    Jan 2021 - Dec 2023",
               "- Built Python services backed by PostgreSQL", "EDUCATION", "B.S. Computer Science, Example University"]


class FakeProvider:
    model_name = "fake-embed"
    max_tokens = 512
    def count_tokens(self, text, as_query=False): return len(text.split())
    def embed_query(self, text): return [0.0] * 8


@pytest.fixture
def svc(monkeypatch):
    from app.services import resume_service
    monkeypatch.setattr(resume_service, "get_provider", lambda: FakeProvider())
    monkeypatch.setattr(resume_service.resume_store, "upsert_resume", lambda *a, **kw: "00000000-0000-0000-0000-000000000001")
    return resume_service


def test_ollama_down_gives_rules_profile(monkeypatch, svc):
    monkeypatch.setattr(client, "_http_post", Net([requests.ConnectionError()] * 4))
    out = svc.process_resume(make_pdf(SYNTH_LINES))
    assert out["stats"]["profile_source"] == "rules"
    assert out["stats"]["llm_error"] == "LLMUnavailableError"
    assert "Python" in out["profile"]["skills"] and out["resume_id"]


def test_ollama_down_gives_deterministic_skill_gap(monkeypatch, svc):
    monkeypatch.setattr(client, "_http_post", Net([requests.ConnectionError()] * 4))
    profile = {"skills": ["Python", "SQL"], "summary": "", "experience_years": 2}
    jobs = [{"id": "j1", "position": "Engineer", "company": "X", "skills": ["Python", "Kubernetes", "SQL"],
             "description": "text"}]
    gap = svc.analyze_skill_gap_combined(profile, jobs, resume_text="Python SQL")["j1"]
    assert set(gap["matching_skills"]) == {"Python", "SQL"} or len(gap["matching_skills"]) == 2
    assert len(gap["missing_skills"]) == 1 and "recommendations" in gap


def test_schema_invalid_llm_output_falls_back(monkeypatch, svc):
    # valid JSON, wrong shape, twice (one retry), local chain only -> deterministic fallback, no exception
    monkeypatch.setattr(client, "_http_post", Net([reply('{"analyses": "garbage"}')] * 6))
    profile = {"skills": ["Python"], "summary": "", "experience_years": 1}
    jobs = [{"id": "j1", "position": "Engineer", "company": "X", "skills": ["Python", "Go"], "description": "t"}]
    gap = svc.analyze_skill_gap_combined(profile, jobs, resume_text="Python")["j1"]
    assert gap["missing_skills"] == ["Go"] and gap["matching_skills"] == ["Python"]


def test_rate_limit_exhausted_propagates_from_skill_gap(monkeypatch, svc):
    def boom(*a, **kw):
        raise RateLimitExhaustedError("skill_gap", [("gemini", "rate_limit")])
    monkeypatch.setattr(svc.llm, "complete", boom)
    with pytest.raises(RateLimitExhaustedError):
        svc.analyze_skill_gap_combined({"skills": []}, [{"id": "j", "skills": []}])


def test_db_down_during_persistence_still_succeeds(monkeypatch, svc):
    import psycopg2
    def down(*a, **kw):
        raise psycopg2.OperationalError("connection refused")
    monkeypatch.setattr(svc.resume_store, "upsert_resume", down)
    monkeypatch.setattr(client, "_http_post", Net([requests.ConnectionError()] * 4))
    out = svc.process_resume(make_pdf(SYNTH_LINES))
    assert out["resume_id"] is None and out["profile"]["skills"]


def test_corrupt_pdf_raises_invalid_resume_error(svc):
    with pytest.raises(svc.InvalidResumeError):
        svc.process_resume(b"%PDF-1.4 this is not really a pdf")
    with pytest.raises(svc.InvalidResumeError):
        svc.process_resume(make_pdf(["x"]))  # no meaningful text


# ---- HTTP level -------------------------------------------------------------------------------------------------

@pytest.fixture
def http(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from services.observability import trace
    written = []
    monkeypatch.setattr(trace, "write", lambda t, status, ms: written.append((t, status, ms)) or True)
    return TestClient(app), written


def test_corrupt_upload_is_clean_400_with_request_id(http):
    c, written = http
    for body in (b"%PDF-1.4 garbage", b""):
        r = c.post("/api/resume/match", files={"file": ("resume.pdf", body, "application/pdf")})
        assert r.status_code == 400, r.text
        assert r.headers["x-request-id"]
    r = c.post("/api/resume/analyze", files={"file": ("resume.pdf", b"not a pdf at all", "application/pdf")})
    assert r.status_code == 400
    r = c.post("/api/resume/match", files={"file": ("resume.txt", b"x", "text/plain")})
    assert r.status_code == 400
    assert [w[1] for w in written] == [400, 400, 400, 400]
    assert all(w[0].endpoint == "POST /api/resume/match" or w[0].endpoint == "POST /api/resume/analyze" for w in written)


def test_trace_write_failure_never_breaks_the_request(monkeypatch, caplog):
    from fastapi.testclient import TestClient
    from app.main import app
    import services.db.postgres as pg
    import psycopg2
    def down():
        raise psycopg2.OperationalError("db down")
    monkeypatch.setattr(pg, "get_connection", down)
    c = TestClient(app)
    with caplog.at_level(logging.WARNING):
        r = c.post("/api/resume/match", files={"file": ("resume.pdf", b"junk", "application/pdf")})
    assert r.status_code == 400 and r.headers["x-request-id"]
    msgs = [m.getMessage() for m in caplog.records if "request trace" in m.getMessage()]
    assert msgs and "OperationalError" in msgs[0] and "db down" not in msgs[0]


def test_match_records_stage_timings_and_cloud_flag(monkeypatch, http):
    c, written = http
    from app.routes import resume as route
    from services.resume.parser import parse_resume
    doc = parse_resume("\n".join(SYNTH_LINES))
    fake = {"timings_ms": {"extract": 12.2, "parse": 3.0, "profile": 5.0, "embed": 7.4}, "doc": doc, "text": "t",
            "profile": {"skills": ["Python"], "experience_years": 1.0, "summary": "s", "key_strengths": []},
            "embedding": [0.0], "resume_id": None,
            "stats": {"sections_detected": [], "skill_count": 1, "skills_source": "lexicon",
                      "profile_source": "rules", "share_embedded": 1.0, "cloud_opt_in": True}}
    monkeypatch.setattr(route, "process_resume", lambda b, use_cloud=False: fake)
    monkeypatch.setattr(route.pipeline, "retrieve", lambda *a, **kw: [])
    monkeypatch.setattr(route.resume_store, "insert_trace", lambda **kw: "t1")
    r = c.post("/api/resume/match?use_cloud=true", files={"file": ("r.pdf", make_pdf(SYNTH_LINES), "application/pdf")})
    assert r.status_code == 200, r.text
    t, status, ms = written[-1]
    assert status == 200 and t.cloud_opt_in is True and t.request_id == r.headers["x-request-id"]
    assert set(t.stages) == {"extract", "parse", "profile", "embed", "search", "skill_gap"}
    assert t.stages["extract"] == 12
    assert r.json()["request_id"] == r.headers["x-request-id"]  # Phase 5: the UI sends it back with feedback


def test_untraced_paths_get_no_request_id(http):
    c, written = http
    r = c.get("/")
    assert r.status_code == 200 and "x-request-id" not in r.headers and written == []


def test_health_reports_db_and_llm_booleans(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    import services.db.postgres as pg
    class Conn:
        def cursor(self):
            class Cur:
                def __enter__(s): return s
                def __exit__(s, *a): return False
                def execute(s, q): pass
            return Cur()
        def close(self): pass
    monkeypatch.setattr(pg, "get_connection", lambda: Conn())
    r = TestClient(app).get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "db": True, "llm_skill_gap_configured": True}
    def down():
        raise RuntimeError("x")
    monkeypatch.setattr(pg, "get_connection", down)
    r = TestClient(app).get("/health")
    assert r.status_code == 503 and r.json()["db"] is False
