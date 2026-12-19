"""Ops summary over `request_traces` and `llm_calls`: counts, error rates, p50/p90 latencies, tokens, cost, budgets.
Aggregates only; no text of any kind is stored in these tables."""
import json
import logging
import os
from typing import Dict, Optional

from psycopg2.extras import RealDictCursor

from services.db.postgres import connection
from services.observability import pricing

logger = logging.getLogger(__name__)

_BUDGET_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'config', 'latency_budget.json'))


def load_budget() -> dict:
    try:
        with open(os.getenv("LATENCY_BUDGET_FILE", _BUDGET_PATH), encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning("could not load latency budget: %s", type(e).__name__)
        return {}


def _num(v) -> Optional[float]:
    return None if v is None else round(float(v), 1)


def _rate(n, d) -> Optional[float]:
    return round(n / d, 4) if d else None


def over_budget(p90: Optional[float], budget: Optional[float]) -> Optional[bool]:
    if p90 is None or budget is None:
        return None
    return p90 > budget


def summary(days: int = 7) -> dict:
    days = max(1, min(int(days), 365))
    budget_cfg = load_budget()
    budget_endpoint = budget_cfg.get("endpoint")
    budgets = budget_cfg.get("budgets_ms", {})
    out: dict = {"days": days, "budget_source": budget_cfg.get("measured"), "endpoints": [], "llm": []}
    with connection() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT endpoint, cloud_opt_in, COUNT(*) AS requests,
                   COUNT(*) FILTER (WHERE status = 'error') AS errors,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY total_ms) AS p50,
                   percentile_cont(0.9) WITHIN GROUP (ORDER BY total_ms) AS p90,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   COUNT(*) FILTER (WHERE est_cost_usd IS NULL) AS cost_unknown,
                   SUM(est_cost_usd) AS cost
            FROM request_traces WHERE created_at > NOW() - make_interval(days => %s)
            GROUP BY endpoint, cloud_opt_in ORDER BY endpoint, cloud_opt_in
        """, (days,))
        eps = cur.fetchall()
        cur.execute("""
            SELECT endpoint, cloud_opt_in, s.key AS stage, COUNT(*) AS n,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY s.value::float) AS p50,
                   percentile_cont(0.9) WITHIN GROUP (ORDER BY s.value::float) AS p90
            FROM request_traces, jsonb_each_text(stages) AS s
            WHERE created_at > NOW() - make_interval(days => %s)
            GROUP BY endpoint, cloud_opt_in, s.key
        """, (days,))
        stage_rows = cur.fetchall()
        cur.execute("""
            SELECT error_kind, COUNT(*) AS n FROM request_traces
            WHERE created_at > NOW() - make_interval(days => %s) AND status = 'error' GROUP BY error_kind
        """, (days,))
        out["request_error_kinds"] = {r["error_kind"] or "unknown": r["n"] for r in cur.fetchall()}

        cur.execute("""
            SELECT task, provider,
                   COUNT(*) FILTER (WHERE status <> 'skipped') AS calls,
                   COUNT(*) FILTER (WHERE status = 'error') AS errors,
                   COUNT(*) FILTER (WHERE cache_hit) AS cache_hits,
                   COUNT(*) FILTER (WHERE status = 'skipped' AND error_kind = 'pii_guard') AS skipped_pii_guard,
                   COUNT(*) FILTER (WHERE status = 'skipped' AND error_kind IS DISTINCT FROM 'pii_guard') AS skipped_other,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms)
                       FILTER (WHERE status <> 'skipped' AND NOT cache_hit) AS p50,
                   percentile_cont(0.9) WITHIN GROUP (ORDER BY latency_ms)
                       FILTER (WHERE status <> 'skipped' AND NOT cache_hit) AS p90,
                   COALESCE(SUM(prompt_tokens) FILTER (WHERE NOT cache_hit), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens) FILTER (WHERE NOT cache_hit), 0) AS completion_tokens
            FROM llm_calls WHERE created_at > NOW() - make_interval(days => %s)
            GROUP BY task, provider ORDER BY task, provider
        """, (days,))
        llm_rows = cur.fetchall()
        cur.execute("""
            SELECT task, provider, error_kind, COUNT(*) AS n FROM llm_calls
            WHERE created_at > NOW() - make_interval(days => %s) AND status = 'error' GROUP BY task, provider, error_kind
        """, (days,))
        kinds: Dict[tuple, Dict[str, int]] = {}
        for r in cur.fetchall():
            kinds.setdefault((r["task"], r["provider"]), {})[r["error_kind"] or "unknown"] = r["n"]
        cur.execute("""
            SELECT task, provider, model, COALESCE(SUM(prompt_tokens), 0) AS pt, COALESCE(SUM(completion_tokens), 0) AS ct
            FROM llm_calls WHERE created_at > NOW() - make_interval(days => %s) AND status = 'ok' AND NOT cache_hit
            GROUP BY task, provider, model
        """, (days,))
        cost_rows = cur.fetchall()

    stages_by_key: Dict[tuple, Dict[str, dict]] = {}
    for r in stage_rows:
        stages_by_key.setdefault((r["endpoint"], r["cloud_opt_in"]), {})[r["stage"]] = r
    total_cost, cost_complete, total_pt, total_ct = 0.0, True, 0, 0
    for r in eps:
        mode = "cloud" if r["cloud_opt_in"] else "local"
        mode_budget = budgets.get(mode, {}) if r["endpoint"] == budget_endpoint else {}
        stages = {}
        for name, s in sorted(stages_by_key.get((r["endpoint"], r["cloud_opt_in"]), {}).items()):
            p90 = _num(s["p90"])
            b = mode_budget.get(name)
            stages[name] = {"n": s["n"], "p50_ms": _num(s["p50"]), "p90_ms": p90, "budget_ms": b,
                            "over_budget": over_budget(p90, b)}
        p90 = _num(r["p90"])
        b = mode_budget.get("total")
        out["endpoints"].append({
            "endpoint": r["endpoint"], "mode": mode, "requests": r["requests"], "errors": r["errors"],
            "error_rate": _rate(r["errors"], r["requests"]), "total_p50_ms": _num(r["p50"]), "total_p90_ms": p90,
            "total_budget_ms": b, "total_over_budget": over_budget(p90, b), "stages": stages,
            "prompt_tokens": int(r["prompt_tokens"]), "completion_tokens": int(r["completion_tokens"]),
            "est_cost_usd": None if r["cost_unknown"] else float(r["cost"] or 0),
        })
    # LLM table (from llm_calls: this is the source of truth for tokens and cache hits)
    cost_by_key: Dict[tuple, Optional[float]] = {}
    for r in cost_rows:
        key = (r["task"], r["provider"])
        c = pricing.estimate_cost(r["provider"], r["model"], int(r["pt"]), int(r["ct"])) if (r["pt"] or r["ct"]) else 0.0
        prev = cost_by_key.get(key, 0.0)
        cost_by_key[key] = None if (c is None or prev is None) else prev + c
    for r in llm_rows:
        key = (r["task"], r["provider"])
        cost = cost_by_key.get(key, 0.0)
        pt, ct = int(r["prompt_tokens"]), int(r["completion_tokens"])
        total_pt += pt
        total_ct += ct
        if cost is None:
            cost_complete = False
        else:
            total_cost += cost
        out["llm"].append({
            "task": r["task"], "provider": r["provider"], "calls": r["calls"], "errors": r["errors"],
            "error_kinds": kinds.get(key, {}), "p50_ms": _num(r["p50"]), "p90_ms": _num(r["p90"]),
            "prompt_tokens": pt, "completion_tokens": ct, "cache_hits": r["cache_hits"],
            "cache_hit_rate": _rate(r["cache_hits"], r["calls"]), "skipped_pii_guard": r["skipped_pii_guard"],
            "skipped_other": r["skipped_other"],
            "est_cost_usd": None if cost is None else round(cost, 6),
        })
    out["cost"] = {"prompt_tokens": total_pt, "completion_tokens": total_ct,
                   "est_cost_usd": round(total_cost, 6) if cost_complete else None,
                   "note": None if cost_complete else "n/a (no price set): fill config/llm_pricing.json; "
                                                      "free tier = $0 actual"}
    return out
