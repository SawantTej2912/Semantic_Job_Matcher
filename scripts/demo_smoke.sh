#!/usr/bin/env bash
# End-to-end smoke test against a running backend, using the SYNTHETIC demo resume (docs/demo/sample_resume.pdf).
# Prints counts and timings only (never resume text), then deletes the uploaded resume.
#
#   BACKEND_URL=http://localhost:8010 scripts/demo_smoke.sh      # default: http://localhost:8000
#   PDF=path/to/other_synthetic.pdf scripts/demo_smoke.sh
# Local mode (no cloud). Needs Ollama running on the host, so allow 1-3 minutes. Requires curl and python3.
set -euo pipefail

BACKEND_URL="${BACKEND_URL:-http://localhost:8000}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PDF="${PDF:-$ROOT/docs/demo/sample_resume.pdf}"
[ -f "$PDF" ] || { echo "missing $PDF (python scripts/make_demo_resume.py)"; exit 1; }

echo "backend: $BACKEND_URL"
echo "== health"
curl -fsS --max-time 10 "$BACKEND_URL/health"; echo

BODY="$(mktemp)"; HDRS="$(mktemp)"
trap 'rm -f "$BODY" "$HDRS"' EXIT

echo "== POST /api/resume/match (local mode, limit=10, skill gap on; slow while Ollama runs)"
START=$(date +%s)
curl -fsS --max-time 600 -D "$HDRS" -o "$BODY" -X POST \
  -F "file=@${PDF};type=application/pdf" \
  "$BACKEND_URL/api/resume/match?limit=10&include_skill_gap=true&use_cloud=false"
END=$(date +%s)
echo "wall time: $((END - START)) s"

# Prints only counts and timings; no profile, job text or resume text.
RESUME_ID="$(python3 - "$BODY" "$HDRS" <<'PY'
import json, sys
from collections import Counter
d = json.load(open(sys.argv[1]))
hdr = {l.split(':', 1)[0].strip().lower(): l.split(':', 1)[1].strip() for l in open(sys.argv[2]) if ':' in l}
m = d.get("matches", [])
by_company = Counter(x.get("company", "") for x in m)
ps = d.get("parse_stats") or {}
gaps = [x for x in m if x.get("skill_gap")]
out = {
    "x_request_id_present": bool(hdr.get("x-request-id")),
    "matches": len(m),
    "distinct_companies": len(by_company),
    "max_per_company": max(by_company.values()) if by_company else 0,
    "matches_with_skill_gap": len(gaps),
    "missing_skills_total": sum(len(x["skill_gap"].get("missing_skills", [])) for x in gaps),
    "processing_time_ms": d.get("processing_time_ms"),
    "profile_source": ps.get("profile_source"),
    "skills_source": ps.get("skills_source"),
    "skill_count": ps.get("skill_count"),
    "share_embedded": ps.get("share_embedded"),
    "sections_detected": len(ps.get("sections_detected", [])),
    "cloud_opt_in": ps.get("cloud_opt_in"),
    "llm_provider": ps.get("llm_provider"),
    "gap_provider": ps.get("gap_provider"),
    "redaction_counts": ps.get("redaction"),
    "injection_lines_removed": ps.get("injection_lines_removed"),
}
print(json.dumps(out, indent=2), file=sys.stderr)
print(d.get("resume_id") or "")
PY
)"

if [ -n "$RESUME_ID" ]; then
  echo "== DELETE /api/resume/{id}"
  curl -fsS --max-time 30 -X DELETE "$BACKEND_URL/api/resume/$RESUME_ID"; echo
else
  echo "no resume_id returned (nothing persisted, nothing to delete)"
fi
echo "OK"
