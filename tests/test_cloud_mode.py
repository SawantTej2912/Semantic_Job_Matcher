"""Per-upload opt-in cloud mode: guard, chains, wiring. Fake HTTP, synthetic data, no network."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from services.llm import client, routing
from services.resume import extract, skill_gap
from tests.test_llm import GOOD, Out, reply, use  # noqa: F401  (use/env fixtures: autouse env is re-declared below)
from tests.test_llm import env  # noqa: F401


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("LLM_ROUTE_SKILL_GAP_CLOUD", "LLM_ROUTE_RESUME_PROFILE_CLOUD", "LLM_EVAL_MODE", "LLM_ROUTE_EVAL_RESUME_PROFILE"):
        monkeypatch.delenv(k, raising=False)


def test_global_flag_stays_false_by_default():
    assert routing.cloud_resume_data_allowed() is False


def test_cloud_blocked_without_per_call_override(monkeypatch):
    net = use(monkeypatch, [reply(GOOD)])
    res = client.complete("skill_gap", prompt="redacted text")
    assert res.provider == "ollama" and net.hosts == ["ollama.test"]
    # a route override alone does not open the guard either
    monkeypatch.setenv("LLM_ROUTE_SKILL_GAP", "gemini,ollama")
    net = use(monkeypatch, [reply(GOOD)])
    assert client.complete("skill_gap", prompt="x").provider == "ollama" and net.hosts == ["ollama.test"]


def test_cloud_allowed_with_per_call_override(monkeypatch):
    net = use(monkeypatch, [reply(GOOD)])
    res = client.complete("skill_gap", prompt="redacted text", allow_cloud_resume_data=True)
    assert res.provider == "gemini" and net.hosts == ["generativelanguage.googleapis.com"]
    assert routing.cloud_resume_data_allowed() is False  # env untouched
    # profile extraction did not qualify in the eval: no cloud chain, so the override changes nothing for it
    net = use(monkeypatch, [reply(GOOD)])
    assert client.complete("resume_profile", prompt="x", allow_cloud_resume_data=True).provider == "ollama"
    assert net.hosts == ["ollama.test"]


def test_cloud_chain_falls_back_to_ollama(monkeypatch):
    net = use(monkeypatch, [(503, {}), reply(GOOD)])
    res = client.complete("skill_gap", prompt="x", allow_cloud_resume_data=True)
    assert res.provider == "ollama" and net.hosts == ["generativelanguage.googleapis.com", "ollama.test"]


def test_override_does_not_cache_resume_tasks(monkeypatch, env):
    use(monkeypatch, [reply(GOOD)])
    client.complete("skill_gap", prompt="x", allow_cloud_resume_data=True)
    assert env["cache"] == {}


def test_override_does_not_unlock_groq_via_non_cloud_route_env(monkeypatch):
    # the plain route env only applies to calls without the opt-in; the opt-in uses cloud_chain (or *_CLOUD env)
    monkeypatch.setenv("LLM_ROUTE_SKILL_GAP", "groq")
    usable, skipped = routing.resolve_chain("skill_gap", allow_cloud_resume_data=True)
    assert usable == ["gemini", "ollama"] and skipped == []
    usable, skipped = routing.resolve_chain("skill_gap")
    assert usable == [] and skipped == [("groq", "pii_guard")]


def test_eval_only_tasks_still_blocked_outside_eval_mode_even_with_override():
    for task in [t for t in routing.TASKS if t.startswith("eval_")]:
        with pytest.raises(PermissionError):
            routing.resolve_chain(task, allow_cloud_resume_data=True)
    assert "eval_resume_profile" in routing.TASKS and routing.TASKS["eval_resume_profile"]["contains_resume_data"] is False


def test_is_available_respects_override(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert client.is_available("skill_gap") is True          # ollama needs no key
    assert client.is_available("skill_gap", allow_cloud_resume_data=True) is True


def test_gap_runner_passes_override_only_when_opted_in():
    seen = []

    def complete(task, messages=None, max_tokens=0, temperature=0, **kw):
        seen.append(kw)
        return SimpleNamespace(data={"analyses": []}, provider="gemini", model="m", latency_ms=1,
                               prompt_tokens=1, completion_tokens=1)
    job = {"id": "j1", "position": "Dev", "company": "X", "skills": ["Python"], "description": "Python"}
    profile = {"skills": ["Python"], "summary": "s"}
    skill_gap.run_v1(profile, "Python", [job], None, complete)
    skill_gap.run_v1(profile, "Python", [job], None, complete, allow_cloud=True)
    skill_gap.run_v2("Python dev", [job], complete, allow_cloud=True)
    assert seen == [{}, {"allow_cloud_resume_data": True}, {"allow_cloud_resume_data": True}]
    assert skill_gap.cloud_prompt_version() == "v1"


def test_enrich_passes_override_and_sends_placeholders_not_contact_values():
    from tests.test_resume_v2 import make_doc, RESUME
    sent = []

    def complete(task, messages=None, schema=None, max_tokens=0, **kw):
        sent.append((messages, kw))
        return SimpleNamespace(data=schema.model_validate({"skills": ["Python"]}).model_dump(), provider="gemini", latency_ms=5)
    doc = make_doc()
    extract.enrich(doc, RESUME, complete, allow_cloud=True)
    extract.enrich(doc, RESUME, complete)
    assert sent[0][1] == {"allow_cloud_resume_data": True} and sent[1][1] == {}
    text = json.dumps(sent[0][0])
    assert "jordan@example.com" not in text and "555-010-0199" not in text and "linkedin.com/in/jordansample" not in text
    assert "[EMAIL]" in text


def test_route_wiring_use_cloud():
    """fastapi is not installed in the host test venv, so check the route source (ast); the live wiring is exercised
    end to end against the backend container (update.md)."""
    import ast
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "backend", "app", "routes", "resume.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    fns = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for name in ("match_resume_to_jobs", "analyze_resume", "get_skill_gap"):
        fn = fns[name]
        # blocking work (parse, embed, LLM): must be a sync route so FastAPI runs it off the event loop
        assert isinstance(fn, ast.FunctionDef), f"{name} must be `def`, not `async def`"
        args = {a.arg: d for a, d in zip(fn.args.args[-len(fn.args.defaults):], fn.args.defaults)}
        assert isinstance(args["use_cloud"], ast.Constant) and args["use_cloud"].value is False, name
        calls = [c for c in ast.walk(fn) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "process_resume"]
        assert calls and all(any(k.arg == "use_cloud" and getattr(k.value, "id", "") == "use_cloud" for k in c.keywords)
                             for c in calls), name
    gap_calls = [c for c in ast.walk(fns["match_resume_to_jobs"]) if isinstance(c, ast.Call)
                 and getattr(c.func, "id", "") == "analyze_skill_gap_combined"]
    assert gap_calls and any(k.arg == "use_cloud" for k in gap_calls[0].keywords)
    gap1 = [c for c in ast.walk(fns["get_skill_gap"]) if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "analyze_skill_gap"]
    assert gap1 and any(k.arg == "use_cloud" for k in gap1[0].keywords)


def test_schema_drops_blank_list_items_but_not_wrong_types():
    """Groq gpt-oss in JSON mode emitted {"analyses": [{...}, "", {...}]}: blanks are dropped, other strings stay invalid."""
    from services.llm.schemas import SkillGapOut, SkillGapV2Out
    out = SkillGapV2Out.model_validate({"analyses": [{"job_id": "a"}, "", None, {"job_id": "b"}]})
    assert [a.job_id for a in out.analyses] == ["a", "b"]
    assert len(SkillGapOut.model_validate({"analyses": [{"job_id": "a"}, "  "]}).analyses) == 1
    with pytest.raises(Exception):
        SkillGapV2Out.model_validate({"analyses": [{"job_id": "a"}, "not an object"]})
