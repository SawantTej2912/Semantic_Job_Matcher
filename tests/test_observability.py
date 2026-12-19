"""Pricing, per-request accounting, request_traces / llm_calls rows and the ops summary (Postgres tests are skipped
when the database is not available)."""
import json
import uuid

import pytest

from services.observability import ops, pricing, trace


def test_pricing_null_means_no_cost_and_ollama_is_free():
    assert pricing.estimate_cost("ollama", "llama3.1:8b", 1000, 500) == 0
    assert pricing.estimate_cost("gemini", "gemini-3.1-flash-lite", 1000, 500) is None
    assert pricing.estimate_cost("groq", "anything", 1, 1) is None
    assert pricing.estimate_cost("unknown", "m", 1, 1) is None


def test_pricing_computed_only_when_prices_are_set(tmp_path, monkeypatch):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"prices": {"gemini": {"*": {"input_per_1m": 0.5, "output_per_1m": 2.0},
                                                    "m2": {"input_per_1m": None, "output_per_1m": None}}}}))
    monkeypatch.setenv("LLM_PRICING_FILE", str(f))
    assert pricing.estimate_cost("gemini", "any", 1_000_000, 500_000) == pytest.approx(1.5)
    assert pricing.estimate_cost("gemini", "m2", 10, 10) is None  # exact entry with null price wins over "*"


def test_trace_accounting_cost_known_unknown_and_cache():
    t = trace.start("POST /x")
    trace.note_llm_call("ollama", "llama3.1:8b", "ok", False, 100, 50)
    trace.note_llm_call("gemini", None, "skipped", False, None, None)       # not a call
    trace.note_llm_call("ollama", "llama3.1:8b", "ok", True, 999, 999)      # cache hit: counted, no tokens
    assert (t.llm_calls, t.prompt_tokens, t.completion_tokens, t.cost_known, t.cost_usd) == (2, 100, 50, True, 0)
    trace.note_llm_call("gemini", "gemini-3.1-flash-lite", "ok", False, 10, 5)
    assert t.cost_known is False and t.prompt_tokens == 110  # tokens always counted, cost becomes unknown
    trace.clear()
    trace.note_llm_call("ollama", "m", "ok", False, 1, 1)  # outside a request: no-op, no error
    assert trace.current_request_id() is None


def test_record_stages_excludes_total_and_rounds():
    t = trace.start()
    trace.record_stages({"extract": 12.6, "total": 999.0, "search": None})
    assert t.stages == {"extract": 13}
    trace.clear()


def test_over_budget_flags():
    assert ops.over_budget(120, 100) is True and ops.over_budget(80, 100) is False
    assert ops.over_budget(None, 100) is None and ops.over_budget(80, None) is None




@pytest.fixture(scope="module")
def db():
    try:
        from services.db.migrate import apply_migrations
        from services.db.postgres import get_connection
        get_connection().close()
        apply_migrations()
    except Exception as e:
        pytest.skip(f"Postgres not available: {e}")
    from services.db.postgres import connection
    return connection


@pytest.mark.integration
def test_llm_call_log_carries_request_id_and_trace_row_roundtrip(db):
    from services.llm import store
    task = "test_" + uuid.uuid4().hex[:8]
    t = trace.start("POST /test/" + task)
    try:
        store.log_call(task, "ollama", "m", "ok", latency_ms=5, prompt_tokens=3, completion_tokens=4)
        store.log_call(task, "gemini", "gm", "ok", latency_ms=5, prompt_tokens=3, completion_tokens=4)
        t.stages = {"extract": 10, "embed": 20}
        assert trace.write(t, 200, 123.4) is True
        with db() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM llm_calls WHERE task=%s AND request_id=%s", (task, t.request_id))
            assert cur.fetchone()[0] == 2
            cur.execute("SELECT endpoint, status, http_status, total_ms, stages, llm_calls, prompt_tokens, "
                        "completion_tokens, est_cost_usd, cloud_opt_in, error_kind FROM request_traces "
                        "WHERE request_id=%s", (t.request_id,))
            row = cur.fetchone()
        assert row[:4] == ("POST /test/" + task, "ok", 200, 123)
        assert row[4] == {"extract": 10, "embed": 20} and row[5:8] == (2, 6, 8)
        assert row[8] is None  # gemini has no price set -> cost unknown, not guessed
        assert row[9] is False and row[10] is None
    finally:
        trace.clear()
        with db() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM llm_calls WHERE task=%s", (task,))
            cur.execute("DELETE FROM request_traces WHERE request_id=%s", (t.request_id,))


@pytest.mark.integration
def test_error_trace_gets_default_kind(db):
    t = trace.RequestTrace(endpoint="POST /test/err-" + uuid.uuid4().hex[:6])
    try:
        assert trace.write(t, 429, 10)
        with db() as conn, conn.cursor() as cur:
            cur.execute("SELECT status, error_kind, est_cost_usd FROM request_traces WHERE request_id=%s", (t.request_id,))
            assert cur.fetchone() == ("error", "rate_limit", 0)
    finally:
        with db() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM request_traces WHERE request_id=%s", (t.request_id,))


@pytest.mark.integration
def test_ops_summary_percentiles_budget_flags_and_cost(db, tmp_path, monkeypatch):
    ep = "POST /test/ops-" + uuid.uuid4().hex[:6]
    task = "test_" + uuid.uuid4().hex[:8]
    ids = []
    budget = tmp_path / "b.json"
    budget.write_text(json.dumps({"endpoint": ep, "budgets_ms": {"local": {"total": 250, "embed": 100, "search": 500}}}))
    monkeypatch.setenv("LATENCY_BUDGET_FILE", str(budget))
    try:
        with db() as conn, conn.cursor() as cur:
            for i, total in enumerate((100, 200, 300, 400, 500)):
                t = trace.RequestTrace(endpoint=ep, stages={"embed": total // 2, "search": 10})
                ids.append(t.request_id)
                cur.execute("""INSERT INTO request_traces (request_id, endpoint, status, http_status, total_ms, stages,
                               llm_calls, est_cost_usd) VALUES (%s,%s,%s,%s,%s,%s,0,0)""",
                            (t.request_id, ep, "error" if i == 4 else "ok", 500 if i == 4 else 200, total,
                             json.dumps(t.stages)))
            cur.execute("""INSERT INTO llm_calls (task, provider, model, status, error_kind, latency_ms, prompt_tokens,
                           completion_tokens, cache_hit) VALUES
                           (%s,'ollama','m','ok',NULL,100,10,5,false), (%s,'ollama','m','ok',NULL,300,20,5,false),
                           (%s,'ollama','m','ok',NULL,1,0,0,true), (%s,'gemini',NULL,'skipped','pii_guard',NULL,NULL,NULL,false),
                           (%s,'gemini','gm','ok',NULL,50,7,3,false), (%s,'ollama','m','error','timeout',900,NULL,NULL,false)""",
                        (task,) * 6)
        s = ops.summary(1)
        e = next(x for x in s["endpoints"] if x["endpoint"] == ep)
        assert (e["requests"], e["errors"], e["error_rate"], e["mode"]) == (5, 1, 0.2, "local")
        assert e["total_p50_ms"] == 300 and e["total_p90_ms"] == 460
        assert e["total_budget_ms"] == 250 and e["total_over_budget"] is True
        assert e["stages"]["embed"]["p90_ms"] == 230 and e["stages"]["embed"]["over_budget"] is True
        assert e["stages"]["search"]["over_budget"] is False
        rows = {r["provider"]: r for r in s["llm"] if r["task"] == task}
        o, g = rows["ollama"], rows["gemini"]
        assert o["calls"] == 4 and o["errors"] == 1 and o["error_kinds"] == {"timeout": 1}
        assert o["cache_hits"] == 1 and o["cache_hit_rate"] == 0.25 and (o["prompt_tokens"], o["completion_tokens"]) == (30, 10)
        assert o["p50_ms"] == 300 and o["est_cost_usd"] == 0
        assert g["calls"] == 1 and g["skipped_pii_guard"] == 1 and g["est_cost_usd"] is None  # no price set
        assert s["cost"]["est_cost_usd"] is None and s["cost"]["note"]
    finally:
        with db() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM llm_calls WHERE task=%s", (task,))
            cur.execute("DELETE FROM request_traces WHERE endpoint=%s", (ep,))
