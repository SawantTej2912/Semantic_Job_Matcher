# Working rules for this repo

The plan lives in `update.md` (§7 Roadmap). Work only on the step you were given; don't start the next one.

## Hard rules
- **Secrets:** never print, log, echo or commit values from `.env` / `backend/.env`. To check a key exists, print
  only `bool(...)` or a count. Never create files containing keys. Never `git add -A` / `git add .`; add explicit paths.
- **Personal data:** never commit a real resume or text from one. Test fixtures are synthetic. When inspecting a real
  resume, print statistics only (counts, section names, skill names), never contact details or raw text.
- **Git:** work on the branch you were given. Commit as `git -c user.name=SawantTej2912 -c user.email=tejas29122001@gmail.com commit ...`.
  Never merge to `main`, force-push, or rewrite history. Push only the feature branch.
- **Eval-first:** don't change retrieval/ranking behaviour (embedding input, search SQL, scoring) unless the step says
  so. Don't write performance numbers anywhere unless you measured them; say how they were measured.
- **Retrieval changes:** run `POSTGRES_HOST=localhost ~/.venvs/semantic-job-matcher/bin/python backend/scripts/eval_gate.py` before merging
  anything that touches embedding input, search SQL, scoring or diversity (local only, needs `eval_v1`; rule in `docs/guides/evaluation.md`).
- **Proportionate:** no new services, databases or heavy dependencies unless the step asks. Postgres (with JSONB and
  pgvector) is the only datastore. Match the surrounding code style.
- **LLMs:** all calls go through `services/llm` (see `docs/guides/llm-providers.md`). No LLM calls on the ingest path.
  Resume data must not reach a cloud LLM: never set `LLM_ALLOW_CLOUD_RESUME_DATA=true` or add groq/gemini to a
  resume task route unless the user decides so. Redaction (`services/resume/redact.py`) is applied to all resume text
  sent to any LLM; see `docs/guides/resume-pipeline.md`.

## Environment gotchas (macOS, iCloud Desktop, 16 GB RAM)
- The repo is in iCloud-synced `~/Desktop`; evicted files make reads, git, imports and Docker bind mounts hang or fail
  with `OSError: [Errno 35] Resource deadlock avoided`. Before running anything, materialize files:
  `find services backend frontend migrations config tests .git -flags +dataless -type f -print0 | xargs -0 -n 4 -P 16 cat >/dev/null`
  and `cat .env backend/.env >/dev/null`.
- Never run `grep -r`/`rg` without explicit paths: scanning `.venv` stalls for many minutes. Search `services backend frontend tests migrations config`.
- Host Python: `~/.venvs/semantic-job-matcher/bin/python` (do not use `.venv`). The shell exports
  `POSTGRES_HOST=postgres`; host-side commands need `POSTGRES_HOST=localhost`.
- Tests: `POSTGRES_HOST=localhost ~/.venvs/semantic-job-matcher/bin/python -m pytest -q` (Postgres container must be up).
- Ports 8000 and 6379 are used by other apps on this Mac. Run backend/frontend on 8010/8511 without Redis:
  `docker compose -f docker-compose.yml -f <override> up -d --no-deps --force-recreate backend frontend`
  where `<override>` remaps ports with `ports: !override ["8010:8000"]` / `["8511:8501"]` (keep it outside the repo).
- Ollama runs natively on the host (`ollama serve`, model `llama3.1:8b`), never in Docker. The first call after a
  model load takes ~90 s.
- Don't run commands that can exceed ~9 minutes in the foreground; run long jobs in the background and check on them.

## Layout
- `services/` shared Python package (ingestion, db, embeddings, kafka). `backend/app/` FastAPI. `frontend/` Streamlit.
- Schema changes: new numbered file in `migrations/`, applied by `services/db/migrate.py` at backend start.
- Embeddings: `services/embeddings/provider.py` (`get_provider()`), model `BAAI/bge-base-en-v1.5`, 512-token limit.
