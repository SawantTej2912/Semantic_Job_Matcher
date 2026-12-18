"""
Freeze the live corpus into an immutable evaluation snapshot schema (e.g. eval_v1).

  python -m services.db.snapshot create v1 [--cap-per-company 250] [--seed 13]
  python -m services.db.snapshot list

The snapshot holds active postings (canonical + their duplicates, so relevance labels can
apply per duplicate group) and their embeddings, plus a manifest. Retrieval code reads it
through the same SQL as the live corpus by passing schema='eval_v1'. Postings themselves
stay out of git; only the manifest is written to backend/data/snapshots/.
"""
import argparse
import json
import os
import re
from datetime import datetime, timezone

from services.db.postgres import connection
from services.ingestion.models import NORMALIZATION_VERSION

MANIFEST_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'backend', 'data', 'snapshots'))


def create_snapshot(version: str, cap_per_company: int, seed: int) -> dict:
    if not re.fullmatch(r'v[0-9]+[a-z0-9_]*', version):
        raise ValueError("version must look like v1, v2, v2_small ...")
    schema = f"eval_{version}"
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM information_schema.schemata WHERE schema_name = %s", (schema,))
        if cur.fetchone():
            raise RuntimeError(f"{schema} already exists; snapshots are immutable. Create a new version.")
        cur.execute(f"CREATE SCHEMA {schema}")
        # Deterministic per-company sample of canonical postings (hash order with a seed),
        # then pull in their active duplicates.
        cur.execute(f"""
            CREATE TABLE {schema}.jobs AS
            WITH canonical AS (
                SELECT job_uid, company_key,
                       ROW_NUMBER() OVER (PARTITION BY company_key ORDER BY md5(job_uid || %s)) AS rn
                FROM jobs
                WHERE is_active AND (dup_group_id IS NULL OR dup_group_id = job_uid)
            ), chosen AS (
                SELECT job_uid FROM canonical WHERE rn <= %s
            )
            SELECT j.* FROM jobs j
            WHERE j.is_active AND COALESCE(j.dup_group_id, j.job_uid) IN (SELECT job_uid FROM chosen)
        """, (str(seed), cap_per_company))
        cur.execute(f"ALTER TABLE {schema}.jobs ADD PRIMARY KEY (job_uid)")
        cur.execute(f"""
            CREATE TABLE {schema}.job_embeddings AS
            SELECT e.* FROM job_embeddings e JOIN {schema}.jobs j USING (job_uid)
        """)
        cur.execute(f"ALTER TABLE {schema}.job_embeddings ADD PRIMARY KEY (job_uid, model_id)")
        cur.execute(f"CREATE INDEX idx_jobs_fts ON {schema}.jobs USING GIN (fts)")  # fts is copied from jobs (migration 005)
        cur.execute(f"""
            CREATE VIEW {schema}.searchable_jobs AS
            SELECT * FROM {schema}.jobs WHERE dup_group_id IS NULL OR dup_group_id = job_uid
        """)

        cur.execute(f"SELECT COUNT(*), COUNT(*) FILTER (WHERE dup_group_id IS NULL OR dup_group_id = job_uid), "
                    f"COUNT(DISTINCT company_key) FROM {schema}.jobs")
        total, searchable, companies = cur.fetchone()
        cur.execute(f"SELECT source, COUNT(*) FROM {schema}.searchable_jobs GROUP BY 1 ORDER BY 2 DESC")
        by_source = dict(cur.fetchall())
        cur.execute(f"SELECT seniority, COUNT(*) FROM {schema}.searchable_jobs GROUP BY 1 ORDER BY 2 DESC")
        by_seniority = dict(cur.fetchall())
        cur.execute(f"SELECT model_id, COUNT(*) FROM {schema}.job_embeddings GROUP BY 1")
        embeddings = dict(cur.fetchall())
        cur.execute(f"SELECT MIN(last_seen_at), MAX(last_seen_at) FROM {schema}.jobs")
        seen_min, seen_max = cur.fetchone()
        cur.execute(f"SELECT DISTINCT normalization_version FROM {schema}.jobs")
        norm_versions = sorted(r[0] for r in cur.fetchall())

        manifest = {
            'schema': schema,
            'created_at': datetime.now(timezone.utc).isoformat(),
            'cap_per_company': cap_per_company,
            'sample_seed': seed,
            'postings_total': total,
            'postings_searchable': searchable,
            'companies': companies,
            'searchable_by_source': by_source,
            'searchable_by_seniority': by_seniority,
            'embeddings_by_model': embeddings,
            'normalization_versions': norm_versions,
            'current_normalization_version': NORMALIZATION_VERSION,
            'corpus_last_seen_range': [seen_min.isoformat() if seen_min else None,
                                       seen_max.isoformat() if seen_max else None],
        }
        cur.execute(f"CREATE TABLE {schema}.manifest (manifest JSONB NOT NULL)")
        cur.execute(f"INSERT INTO {schema}.manifest VALUES (%s)", (json.dumps(manifest),))

    os.makedirs(MANIFEST_DIR, exist_ok=True)
    with open(os.path.join(MANIFEST_DIR, f"{schema}.manifest.json"), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2)
    return manifest


def list_snapshots() -> list:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'eval\\_%' ORDER BY 1")
        schemas = [r[0] for r in cur.fetchall()]
        out = []
        for schema in schemas:
            cur.execute(f"SELECT manifest FROM {schema}.manifest")
            out.append(cur.fetchone()[0])
    return out


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='cmd', required=True)
    create = sub.add_parser('create')
    create.add_argument('version')
    create.add_argument('--cap-per-company', type=int, default=250)
    create.add_argument('--seed', type=int, default=13)
    sub.add_parser('list')
    args = parser.parse_args()
    if args.cmd == 'create':
        print(json.dumps(create_snapshot(args.version, args.cap_per_company, args.seed), indent=2))
    else:
        for manifest in list_snapshots():
            print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
