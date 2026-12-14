# Retrieval Evaluation

## Setup: bring everything up (run commands in order)

1. From the repository root:
```bash
cd Semantic_Job_Matcher
```

2. Start the full stack (backend, frontend, postgres, kafka, redis, etc.):
```bash
docker compose up -d --build
```

3. Confirm containers are running:
```bash
docker compose ps
```

4. (Optional) Watch backend logs until it’s stable:
```bash
docker compose logs -f backend
```

5. Run the retrieval evaluation (this produces `Precision@3`):
```bash
docker compose exec -T backend python scripts/evaluate_retrieval.py --sample-size 10 --sleep-between-jobs 2
```

6. See the saved metrics (includes `precision_at_3`):
```bash
docker compose exec -T backend python -c "import json;print(json.load(open('backend/data/evaluation_latest.json'))['metrics'])"
```

## Precision@3 output location

- It prints in the terminal table when the script finishes.
- It’s also saved here inside the backend container:
```bash
/app/backend/data/evaluation_latest.json
```
and the field is `metrics.precision_at_3`.

## One-time env requirement check

Make sure `.env` (copied from `.env.example`) sets `GEMINI_API_KEYS` (or `GEMINI_API_KEY`) and the Postgres settings.
Never commit `.env` or paste keys into docs.

If you run `docker compose up -d --build` and then the evaluation, you should be able to read `Precision@3` immediately from the script output.