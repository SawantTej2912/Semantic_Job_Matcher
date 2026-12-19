"""
Measure per-stage latency of POST /api/resume/match on a SYNTHETIC resume (fake contact data, generated here) and write
config/latency_budget.json: budget = ceil(measured p90 x 1.25) per stage, for local mode and cloud mode (use_cloud=true).

Run against a live backend with Ollama up (and Gemini keys for cloud mode); needs Postgres reachable to read the
traces back (stage timings come from request_traces via the X-Request-ID response header):
  POSTGRES_HOST=localhost python backend/scripts/measure_stage_latency.py --url http://localhost:8010 --n 5
One warm-up request per mode is discarded. The synthetic resume row is deleted afterwards.
"""
import argparse
import datetime
import json
import math
import os
import sys

import requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, ROOT)

LINES = [
    "Jordan Sample", "jordan.sample@example.com | 555-010-0199 | 1 Example Street, Testville",
    "https://example.com/in/jordan-sample", "SUMMARY",
    "Backend and data engineer with several years of experience building Python services, data pipelines and APIs.",
    "SKILLS", "Python, SQL, PostgreSQL, Docker, Kubernetes, Airflow, Spark, AWS, FastAPI, Kafka, Redis, Git",
    "EXPERIENCE", "Senior Data Engineer, Acme Test Co    Jan 2021 - Present",
    "- Built Airflow pipelines moving 2 TB per day into a PostgreSQL warehouse",
    "- Designed FastAPI services deployed on Kubernetes with Docker images",
    "- Mentored four engineers and led the migration from batch to Kafka streaming",
    "Software Engineer, Example Systems Inc    Jun 2018 - Dec 2020",
    "- Developed Python and SQL reporting tools used by 200 analysts",
    "- Reduced Spark job runtime by 40 percent through partition tuning",
    "PROJECTS", "Job Alert Bot - Python, Redis, AWS Lambda",
    "- Sends daily digests of new postings by email",
    "EDUCATION", "B.S. Computer Science, Example University, 2018",
]


def make_pdf() -> bytes:
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in LINES:
        page.insert_text((72, y), line, fontsize=10)
        y += 15
    data = doc.tobytes()
    doc.close()
    return data


def pct(values, q):
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def run_mode(url, pdf, use_cloud, n):
    from services.db.postgres import connection
    ids, resume_id = [], None
    for i in range(n + 1):  # first request is the warm-up
        r = requests.post(f"{url}/api/resume/match", params={"use_cloud": str(use_cloud).lower(), "limit": 5},
                          files={"file": ("synthetic.pdf", pdf, "application/pdf")}, timeout=600)
        r.raise_for_status()
        resume_id = r.json().get("resume_id") or resume_id
        print(f"  {'cloud' if use_cloud else 'local'} run {i}: {r.json()['processing_time_ms'] / 1000:.1f} s"
              + (" (warm-up, discarded)" if i == 0 else ""), flush=True)
        if i:
            ids.append(r.headers["X-Request-ID"])
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT stages, total_ms FROM request_traces WHERE request_id = ANY(%s::uuid[])", (ids,))
        rows = cur.fetchall()
    samples = {}
    for stages, total in rows:
        for k, v in stages.items():
            samples.setdefault(k, []).append(v)
        samples.setdefault("total", []).append(total)
    return {k: {"n": len(v), "p50_ms": round(pct(v, 0.5)), "p90_ms": round(pct(v, 0.9))} for k, v in samples.items()}, resume_id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8010")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--out", default=os.path.join(ROOT, "config", "latency_budget.json"))
    args = ap.parse_args()
    pdf = make_pdf()
    result, resume_ids = {}, set()
    for mode, cloud in (("local", False), ("cloud", True)):
        print(f"mode {mode}", flush=True)
        result[mode], rid = run_mode(args.url, pdf, cloud, args.n)
        if rid:
            resume_ids.add(rid)
    for rid in resume_ids:  # the synthetic resume (same PDF -> same row)
        requests.delete(f"{args.url}/api/resume/{rid}", timeout=30)
    cfg = {
        "_note": "Budget per stage = ceil(measured p90 x 1.25). Measured by backend/scripts/measure_stage_latency.py "
                 "on a synthetic resume against the Docker backend; re-measure after changing models or hardware. "
                 "The ops summary and dashboard flag stages whose p90 over the window exceeds the budget.",
        "endpoint": "POST /api/resume/match",
        "measured": {"date": datetime.date.today().isoformat(), "n_per_mode": args.n, "warmup_discarded": 1,
                     "method": "synthetic resume, limit=5, include_skill_gap=true, Docker backend, Ollama llama3.1:8b "
                               "on host (local), gemini-3.1-flash-lite skill gap with use_cloud=true (cloud); "
                               "percentiles = linear interpolation over n samples",
                     "samples": result},
        "budgets_ms": {mode: {k: math.ceil(v["p90_ms"] * 1.25) for k, v in stats.items()} for mode, stats in result.items()},
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
    print(json.dumps(cfg["budgets_ms"], indent=2))


if __name__ == "__main__":
    main()
