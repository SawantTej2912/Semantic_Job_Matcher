"""
Embed active jobs that have no vector for the current model, or whose text changed.

  python -m services.embeddings.embed_jobs            # one pass, then exit
  python -m services.embeddings.embed_jobs --loop 60  # keep polling (docker 'embedder' service)

Runs on CPU in Docker, or natively on the host with EMBEDDING_DEVICE=mps for large backfills.
"""
import argparse
import time

from services.db.postgres import connection
from services.embeddings.provider import get_provider, job_document_text, text_hash, to_pgvector

BATCH_SIZE = 64


def pending_jobs(model_id: str, limit: int):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT j.job_uid, j.title, j.company, j.department, j.description_text, e.text_hash
               FROM jobs j LEFT JOIN job_embeddings e ON e.job_uid = j.job_uid AND e.model_id = %s
               WHERE j.is_active AND (e.job_uid IS NULL OR e.created_at < j.last_seen_at)
               ORDER BY j.first_seen_at, j.job_uid
               LIMIT %s""",
            (model_id, limit),
        )
        return cur.fetchall()


def embed_pending(max_jobs: int = 0) -> int:
    """Embed up to max_jobs pending jobs (0 = all). Returns the number of vectors written."""
    provider = get_provider()
    written = 0
    t0 = time.time()
    seen_uids = set()
    while True:
        rows = [r for r in pending_jobs(provider.model_id, BATCH_SIZE * 4) if r[0] not in seen_uids]
        if not rows:
            break
        todo, skip = [], []
        for uid, title, company, department, description, old_hash in rows:
            seen_uids.add(uid)
            doc = job_document_text(title, company, description, department)
            h = text_hash(doc)
            (skip if h == old_hash else todo).append((uid, doc, h))
        with connection() as conn, conn.cursor() as cur:
            if skip:
                # Text unchanged since last embedding: just mark as current.
                cur.execute("UPDATE job_embeddings SET created_at = NOW() WHERE model_id = %s AND job_uid = ANY(%s)",
                            (provider.model_id, [uid for uid, _, _ in skip]))
            for start in range(0, len(todo), BATCH_SIZE):
                batch = todo[start:start + BATCH_SIZE]
                vectors = provider.embed_documents([doc for _, doc, _ in batch])
                for (uid, _, h), vec in zip(batch, vectors):
                    cur.execute(
                        """INSERT INTO job_embeddings (job_uid, model_id, dim, embedding, text_hash, created_at)
                           VALUES (%s, %s, %s, %s::vector, %s, NOW())
                           ON CONFLICT (job_uid, model_id) DO UPDATE SET
                               dim = EXCLUDED.dim, embedding = EXCLUDED.embedding,
                               text_hash = EXCLUDED.text_hash, created_at = NOW()""",
                        (uid, provider.model_id, provider.dim, to_pgvector(vec), h),
                    )
                written += len(batch)
        rate = written / max(time.time() - t0, 1e-6)
        print(f"embedded {written} jobs ({rate:.1f}/s) with {provider.model_id} on {provider.device}", flush=True)
        if max_jobs and written >= max_jobs:
            break
    return written


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--loop', type=float, default=0, help='Poll interval in seconds (0 = single pass)')
    parser.add_argument('--max-jobs', type=int, default=0)
    args = parser.parse_args()

    from services.db.migrate import apply_migrations, wait_for_postgres
    wait_for_postgres()
    apply_migrations()
    while True:
        embed_pending(args.max_jobs)
        if not args.loop:
            break
        time.sleep(args.loop)


if __name__ == '__main__':
    main()
