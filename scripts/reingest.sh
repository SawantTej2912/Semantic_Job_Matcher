#!/usr/bin/env bash
# Scheduled re-ingestion without new services: fetch -> write to Postgres -> embed new/changed postings -> drift report.
#
#   scripts/reingest.sh                       # all boards in config/sources.yaml (about 5 min fetch + embedding of new jobs)
#   scripts/reingest.sh --source lever        # extra arguments go to services.ingestion.pipeline (limited run)
#
# Environment: PYTHON (default ~/.venvs/semantic-job-matcher/bin/python), REINGEST_POSTGRES_HOST (default localhost; Postgres must be up),
# REINGEST_LOG_DIR (default logs/reingest, git-ignored by the repo's .gitignore if present; the log has no secrets or resume data).
# Ingestion writes straight to Postgres (--direct, no Kafka). No LLM is called. Exits non-zero if any step fails.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-$HOME/.venvs/semantic-job-matcher/bin/python}"
# Host-side run: Postgres is published on localhost (an interactive shell may export POSTGRES_HOST=postgres, which only resolves inside Docker).
export POSTGRES_HOST="${REINGEST_POSTGRES_HOST:-localhost}"
export PYTHONPATH="$ROOT:$ROOT/backend${PYTHONPATH:+:$PYTHONPATH}"
LOG_DIR="${REINGEST_LOG_DIR:-$ROOT/logs/reingest}"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/$(date +%Y%m%d-%H%M%S).log"

# One run at a time (a cron/launchd tick must not overlap a slow run).
LOCK="${TMPDIR:-/tmp}/semantic-job-matcher-reingest.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "another re-ingestion is running (lock $LOCK); exiting" | tee -a "$LOG"
  exit 0
fi
trap 'rmdir "$LOCK"' EXIT

{
  echo "== $(date -u +%FT%TZ) ingestion"
  "$PYTHON" -m services.ingestion.pipeline --direct "$@"
  echo "== $(date -u +%FT%TZ) embedding new/changed postings"
  "$PYTHON" -m services.embeddings.embed_jobs
  echo "== $(date -u +%FT%TZ) drift report"
  "$PYTHON" backend/scripts/check_drift.py
  echo "== $(date -u +%FT%TZ) done"
} 2>&1 | tee -a "$LOG"
